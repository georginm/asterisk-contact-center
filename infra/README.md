# Infrastructure guide

Use the [root quick start](../README.md#start-locally) for installation and the [architecture guide](../docs/architecture.md) for routing and distribution decisions. Run Compose commands from the repository root.

## Current runtime

| Process | Execution environment | Connection and lifetime |
|---|---|---|
| `db` | Compose bridge | MariaDB listens on 3306. The host reaches it on 127.0.0.1:3307. Data lives in the mariadb-data volume. |
| `migrate` | Compose bridge | Waits for database health, runs Alembic and [seed.sql](database/seed.sql) via db:3306, then exits. |
| `asterisk` | Linux host network | Starts after a successful migration. ODBC reaches 127.0.0.1:3307. AMI listens on 127.0.0.1:5038. |
| Python CLI | Linux host, outside Compose | Opens a single AMI session, queries support and logs off. |

The [Dockerfile](asterisk/Dockerfile) is shared by the migration and PBX services. [migrate.sh](asterisk/scripts/migrate.sh) initializes the database. [docker-entrypoint.sh](asterisk/scripts/docker-entrypoint.sh) renders templates at startup. Keep secrets out of source control.

## Asterisk configuration map

| File | Responsibility |
|---|---|
| `pjsip.conf` | UDP SIP transport |
| `extensions.conf` | Dialplan and queue test routes |
| `extconfig.conf` | Realtime table mappings |
| `sorcery.conf` | PJSIP Realtime object mappings |
| `res_odbc.conf.template` | Asterisk ODBC connection |
| `odbc.ini.template` | MariaDB ODBC DSN |
| `manager.conf.template` | AMI configuration |
| `rtp.conf` | RTP media range |
| `queues.conf` | Global settings for dynamic membership |

## Troubleshooting in dependency order

```bash
docker compose ps -a
docker compose logs --tail=60 db migrate
docker compose exec asterisk asterisk -rx "odbc show"
docker compose exec asterisk asterisk -rx "realtime load queues name support"
docker compose exec asterisk asterisk -rx "pjsip show contacts"
docker compose exec asterisk asterisk -rx "queue show support"
docker compose exec asterisk asterisk -rx "manager show settings"
```

| Symptom | First check |
|---|---|
| Migration stopped | Exit 0 is expected. For a nonzero exit, check database health, schema migration and seed logs before restarting Asterisk. |
| ODBC reports a previous failure | Run the Realtime lookup and check current connections. A historical failure timestamp alone does not establish an outage. |
| Endpoint exists but does not ring | Check the active contact, SIP credentials, host address and UDP 5060. Dial `*45` from 1001 and check queue membership separately. |
| One-way audio | Compare negotiated SDP addresses with reachable interfaces and the UDP range in [rtp.conf](asterisk/config/rtp.conf). |
| AMI refuses a connection | Check listener, source ACL and the host process environment. Use AMI credentials, not SIP passwords. |
| Wrong Docker daemon | Check `docker context show` and `docker compose ps` in the same terminal. |

Dynamic membership is local to the PBX. AstDB persistence across a process restart does not guarantee persistence after container replacement. Verify volume mounts before relying on it.

## Kubernetes migration plan

No Kubernetes manifests are shipped yet. Preserve the loopback-only Compose defaults.

1. Create a local kind cluster and a dedicated namespace. Build and load the PBX and Python images. Use a Secret for credentials and ConfigMaps for non-sensitive files.
2. Start MariaDB with a PVC and an internal `db:3306` Service. Run migrations and seed as a Job. Check completion explicitly before starting the PBX.
3. Deploy one Asterisk Pod. Provide a cluster-specific AMI template. Both its listener and its source ACL currently restrict connections to loopback. Allow the intended client network only, restrict permissions and enforce access with a NetworkPolicy on a compatible CNI.
4. Use a ClusterIP Service named `asterisk-ami` on TCP 5038. Make the Python host and port configurable while keeping the current host default. Run Python as a Job in a **separate Pod** with credentials injected, without interactive prompts.
5. Require a Pong, QueueParams for support and a matching QueueStatusComplete. Make missing queue data fail the Job. Test rejection of invalid credentials and a disconnected PBX.

Keep AMI and MariaDB private. In a later stage, verify external SIP registration, negotiated RTP addresses, two-way audio and DTMF on a restricted network. Use stable per-PBX addresses for AMI when scaling beyond one instance. A single load-balanced endpoint cannot guarantee one session per PBX.
