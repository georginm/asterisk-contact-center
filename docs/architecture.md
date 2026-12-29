# System Architecture

## 1. Overview

This project is a Dockerized VoIP support-queue platform built around Asterisk Realtime.

The current infrastructure provides:

- Asterisk 22 with PJSIP
- MariaDB-backed Asterisk Realtime configuration
- ODBC connectivity between Asterisk and MariaDB
- Two test SIP extensions:
  - `1001`: support agent
  - `2001`: queue caller
- One support queue:
  - Queue name: `support`
  - Dial number: `700`
- Temporary agent login and logout dial codes:
  - `*45`: join the queue
  - `*46`: leave the queue
- Asterisk Manager Interface (AMI) configuration
- Docker Compose orchestration
- Official Asterisk database migrations through Alembic

The [Python CLI](../apps/telephony-service/telephony/client.py) queries the live queue from the Linux host. Sections 3 and 19 describe the running client. Sections 20–22 describe the proposed evolution. The [infrastructure guide](../infra/README.md) covers startup and diagnostics.

---

## 2. Goals

The project demonstrates an end-to-end VoIP queue workflow:

1. SIP extensions are stored in MariaDB.
2. Asterisk loads their configuration through Realtime and ODBC.
3. Softphones register with Asterisk using PJSIP.
4. An employee logs extension `1001` into the support queue.
5. Extension `2001` calls queue number `700`.
6. Asterisk places the caller in the `support` queue.
7. Asterisk rings the available agent.
8. The agent answers the queued call.
The planned service will let the agent join, pause, resume and leave through HTTP. The dial codes remain available for comparison during local testing.

This project is intended as a technical demonstration. It is not yet a production-ready contact-center platform.

---

## 3. High-level architecture

### Current call and query paths

```mermaid
flowchart LR
    Agent["Agent 1001"] <-->|SIP and RTP| PBX["Asterisk 22"]
    Caller["Caller 2001"] <-->|SIP and RTP| PBX
    Python["Python CLI on Linux"] -->|AMI over TCP 5038| PBX
    PBX -->|Realtime via ODBC| DB[("MariaDB")]
    Seed["One-shot migration"] --> DB
```

Asterisk owns call distribution. The CLI observes one queue per session and is outside the media path. Calls can continue when the CLI exits.

### Target design (planned)

```mermaid
flowchart TD
    Phones["SIP phones"] <-->|REGISTER and SIP| K["Kamailio"]
    K <-->|SIP| A["Asterisk A"]
    K <-->|SIP| B["Asterisk B"]
    A <-->|Request and reservation| D["Python ACD"]
    B <-->|Request and reservation| D
    D --> R[("MariaDB reservations")]
    A -->|AMI| C["Python collectors"]
    B -->|AMI| C
    C --> Cache[("Redis queue views")]
    API["Node.js API"] --> Cache
    API --> Config[("MariaDB Realtime")]
    A -->|ODBC| Config
    B -->|ODBC| Config
    API -->|WebSocket or SSE| UI["React dashboard"]
```

The two database roles may use one MariaDB instance with separate tables. The diagram shows control and monitoring paths. RTP routing depends on the negotiated media addresses.

---

## 4. Current repository structure

```text
.
├── apps/
│   └── telephony-service/
│       ├── pyproject.toml
│       ├── telephony/  (protocol.py, transport.py, client.py)
│       └── tests/
├── .env.example
├── compose.yaml
├── README.md
├── docs/
│   └── architecture.md
└── infra/
    ├── README.md
    ├── asterisk/
    │   ├── Dockerfile
    │   ├── config/
    │   │   ├── extensions.conf
    │   │   ├── extconfig.conf
    │   │   ├── logger.conf
    │   │   ├── manager.conf.template
    │   │   ├── modules.conf
    │   │   ├── odbc.ini.template
    │   │   ├── pjsip.conf
    │   │   ├── queues.conf
    │   │   ├── res_odbc.conf.template
    │   │   ├── rtp.conf
    │   │   └── sorcery.conf
    │   └── scripts/
    │       ├── docker-entrypoint.sh
    │       └── migrate.sh
    └── database/
        └── seed.sql
```

The planned monorepo structure will add independently deployable application components:

```text
apps/
├── provisioning-service/
└── web/

.github/
└── workflows/
```

---

## 5. Docker Compose services

The root [`compose.yaml`](../compose.yaml) defines three services:

| Service | Responsibility | Lifecycle |
|---|---|---|
| `db` | Runs MariaDB and stores Asterisk Realtime configuration | Long-running |
| `migrate` | Creates the Asterisk schema and inserts development data | One-shot |
| `asterisk` | Runs SIP, RTP, queues, dialplan, ODBC and AMI | Long-running |

### 5.1 Database service

The `db` service uses MariaDB 11.4.

```yaml
db:
  image: mariadb:11.4
```

It creates the database and application user from environment variables:

```text
MARIADB_ROOT_PASSWORD
MARIADB_DATABASE
MARIADB_USER
MARIADB_PASSWORD
```

Database files are stored in the `mariadb-data` named volume:

```yaml
volumes:
  - mariadb-data:/var/lib/mysql
```

The data therefore survives:

```bash
docker compose down
```

It is deleted by:

```bash
docker compose down -v
```

MariaDB listens on port `3306` inside its container. It is published only on the host loopback interface:

```yaml
ports:
  - "127.0.0.1:3307:3306"
```

This mapping allows the host-networked Asterisk container to access MariaDB through:

```text
127.0.0.1:3307
```

It does not expose MariaDB to other devices on the LAN.

### 5.2 Migration service

The `migrate` service uses the Asterisk image but replaces its normal entrypoint:

```yaml
entrypoint: ["/opt/asterisk/bin/migrate.sh"]
```

Its responsibilities are:

1. Wait for MariaDB to become healthy.
2. Run the official Asterisk Alembic migrations.
3. Create tables such as:
   - `ps_endpoints`
   - `ps_auths`
   - `ps_aors`
   - `queues`
   - `queue_members`
4. Execute [`infra/database/seed.sql`](../infra/database/seed.sql).
5. Exit with status code `0`.

A successful migration container is expected to stop:

```text
migrate  Exited (0)
```

This is normal because it is a one-shot initialization task.

Inside the default Compose network, the migration service reaches MariaDB through:

```text
db:3306
```

### 5.3 Asterisk service

The `asterisk` service uses host networking:

```yaml
network_mode: host
```

This allows Asterisk to bind directly to the host network interfaces. For example, if the host address is `10.0.0.180`, the SIP server is available at:

```text
10.0.0.180:5060/UDP
```

Host networking reduces SIP and RTP problems caused by an extra Docker NAT layer.

Because Asterisk uses the host network, it accesses MariaDB through the published host port:

```text
127.0.0.1:3307
```

The distinction is:

| Process | Database address |
|---|---|
| Migration container | `db:3306` |
| Asterisk with host networking | `127.0.0.1:3307` |

Asterisk starts only after:

1. MariaDB is healthy.
2. The migration service has completed successfully.

---

## 6. Startup sequence

```mermaid
sequenceDiagram
    participant Docker as Docker Compose
    participant DB as MariaDB
    participant Migration as Migration Container
    participant Asterisk as Asterisk

    Docker->>DB: Start database
    DB-->>Docker: Health check succeeds

    Docker->>Migration: Start one-shot migration
    Migration->>DB: Run Alembic upgrade
    Migration->>DB: Execute seed.sql
    Migration-->>Docker: Exit code 0

    Docker->>Asterisk: Start Asterisk
    Asterisk->>DB: Open ODBC connection
    DB-->>Asterisk: Connection available
    Asterisk->>Asterisk: Load PJSIP, queue and dialplan modules
```

---

## 7. Asterisk image

[`infra/asterisk/Dockerfile`](../infra/asterisk/Dockerfile) builds Asterisk from source on Debian Bookworm.

### 7.1 Main build components

The image includes:

- Asterisk 22
- Bundled PJProject
- MariaDB client
- MariaDB ODBC driver
- UnixODBC
- Alembic
- SQLAlchemy
- PyMySQL
- Compilation dependencies

The Dockerfile enables the modules required by the project:

```text
app_queue
chan_pjsip
res_odbc
res_config_odbc
```

### 7.2 Module responsibilities

| Module | Responsibility |
|---|---|
| `chan_pjsip` | SIP endpoint registration and call handling |
| `app_queue` | Queue applications and agent distribution |
| `res_odbc` | ODBC connection management |
| `res_config_odbc` | Realtime configuration retrieval through ODBC |

### 7.3 Entrypoint

The default image entrypoint is:

```text
/opt/asterisk/bin/docker-entrypoint.sh
```

The migration service overrides it with:

```text
/opt/asterisk/bin/migrate.sh
```

---

## 8. Database migration and seed process

### 8.1 Official Asterisk schema

[`infra/asterisk/scripts/migrate.sh`](../infra/asterisk/scripts/migrate.sh) uses the migration files included in the Asterisk source tree:

```text
/usr/src/asterisk/contrib/ast-db-manage
```

Alembic upgrades the database to the latest schema revision:

```bash
alembic -c /tmp/asterisk-config.ini upgrade head
```

The migration image must include the `alembic` command-line package in addition to the Python libraries.

### 8.2 Development seed

After the schema is created, the script runs:

```text
infra/database/seed.sql
```

The seed creates or updates:

- AOR `1001`
- Authentication object `1001`
- Endpoint `1001`
- AOR `2001`
- Authentication object `2001`
- Endpoint `2001`
- Queue `support`

The statements use `ON DUPLICATE KEY UPDATE`, allowing the seed to be executed more than once without creating duplicate objects.

### 8.3 Credentials

The seed provisions test accounts 1001 and 2001. Configure local credentials before starting the lab and keep private values out of source control.

---

## 9. Asterisk Realtime model

Asterisk Realtime allows configuration objects to be loaded from an external data source instead of being declared entirely in static configuration files.

In this project:

- Static files define global infrastructure.
- MariaDB stores extension and queue objects.
- ODBC connects Asterisk to MariaDB.
- Realtime maps Asterisk configuration families to database tables.
- Sorcery tells PJSIP to load endpoint objects from those Realtime families.

### 9.1 Static configuration

The following remain file-based:

- PJSIP UDP transport
- Dialplan routes
- ODBC connection definition
- Realtime table mappings
- AMI user
- RTP port range
- Module loading
- Logging

### 9.2 Database-backed configuration

The following are loaded from MariaDB:

- PJSIP endpoints
- PJSIP authentication objects
- PJSIP AORs
- Queue definitions
- Persistent Realtime queue-member records

### 9.3 Runtime state

Asterisk Realtime configuration must not be confused with current operational state.

The database defines configuration, while Asterisk maintains live state such as:

- Registered SIP contacts
- Active channels
- Current calls
- Waiting callers
- Agent status
- Dynamic queue memberships
- Queue statistics

Python queries Asterisk for live membership. Provisioning will leave dynamic logins out of the `queue_members` table. The initial workflow uses dynamic members only.

---

## 10. ODBC configuration chain

The ODBC connection has several layers:

```mermaid
flowchart TD
    PJSIP["PJSIP / Queue Module"]
    Sorcery["sorcery.conf"]
    Realtime["Realtime Family"]
    ExtConfig["extconfig.conf"]
    ResODBC["res_odbc.conf"]
    DSN["odbc.ini DSN"]
    Driver["MariaDB ODBC Driver"]
    DB[("MariaDB")]

    PJSIP --> Sorcery
    Sorcery --> Realtime
    Realtime --> ExtConfig
    ExtConfig --> ResODBC
    ResODBC --> DSN
    DSN --> Driver
    Driver --> DB
```

### 10.1 `odbc.ini.template`

[`infra/asterisk/config/odbc.ini.template`](../infra/asterisk/config/odbc.ini.template) defines the UnixODBC Data Source Name:

```ini
[asterisk]
Driver = MariaDB Unicode
Server = ${DB_HOST}
Port = ${DB_PORT}
Database = ${MARIADB_DATABASE}
User = ${MARIADB_USER}
Password = ${MARIADB_PASSWORD}
```

The DSN is named `asterisk`.

### 10.2 `res_odbc.conf.template`

[`infra/asterisk/config/res_odbc.conf.template`](../infra/asterisk/config/res_odbc.conf.template) creates an Asterisk ODBC connection class:

```ini
[asterisk]
enabled => yes
dsn => asterisk
pre-connect => yes
sanitysql => select 1
max_connections => 5
```

`pre-connect => yes` establishes the connection during startup.

`sanitysql => select 1` provides a simple connection check.

### 10.3 `extconfig.conf`

[`infra/asterisk/config/extconfig.conf`](../infra/asterisk/config/extconfig.conf) maps Asterisk Realtime families to MariaDB tables:

```ini
ps_endpoints => odbc,asterisk,ps_endpoints
ps_auths => odbc,asterisk,ps_auths
ps_aors => odbc,asterisk,ps_aors
queues => odbc,asterisk,queues
queue_members => odbc,asterisk,queue_members
```

The format is:

```text
family => driver,connection,table
```

For example:

```text
ps_endpoints
→ ODBC driver
→ Asterisk ODBC connection "asterisk"
→ MariaDB table "ps_endpoints"
```

### 10.4 `sorcery.conf`

[`infra/asterisk/config/sorcery.conf`](../infra/asterisk/config/sorcery.conf) tells PJSIP to use the mapped Realtime families:

```ini
[res_pjsip]
endpoint=realtime,ps_endpoints
auth=realtime,ps_auths
aor=realtime,ps_aors
```

The complete endpoint lookup path is:

```text
PJSIP
→ Sorcery endpoint object
→ Realtime family ps_endpoints
→ ODBC mapping
→ MariaDB ps_endpoints table
```

---

## 11. PJSIP architecture

### 11.1 Static transport

[`infra/asterisk/config/pjsip.conf`](../infra/asterisk/config/pjsip.conf) defines only global behavior and the UDP transport:

```ini
[transport-udp]
type=transport
protocol=udp
bind=0.0.0.0:5060
```

The SIP extensions are not declared in this file. They are loaded from MariaDB.

### 11.2 Endpoint object

A PJSIP endpoint defines call behavior.

Relevant fields include:

| Field | Purpose |
|---|---|
| `id` | Endpoint identifier |
| `transport` | SIP transport |
| `aors` | Associated AOR |
| `auth` | Associated authentication object |
| `context` | Dialplan context for originated calls |
| `allow` | Allowed codecs |
| `direct_media` | Whether media may bypass Asterisk |
| `dtmf_mode` | DTMF transport method |
| `force_rport` | NAT compatibility |
| `rewrite_contact` | NAT contact rewriting |
| `rtp_symmetric` | Symmetric RTP handling |
| `callerid` | Displayed caller identity |

Both test endpoints use:

```text
context = internal
direct_media = no
dtmf_mode = rfc4733
allow = ulaw,alaw
```

`direct_media = no` keeps Asterisk in the audio path, which is useful for queues, recording, monitoring and NAT handling.

### 11.3 Authentication object

The `ps_auths` table stores SIP authentication data.

For extension `1001`:

```text
auth_type = userpass
username = 1001
password = <local-sip-password>
```

### 11.4 AOR object

AOR means Address of Record.

The `ps_aors` record controls registration contacts.

Current settings include:

```text
max_contacts = 1
remove_existing = yes
qualify_frequency = 30
```

This means:

- One active softphone contact is allowed per extension.
- A new registration replaces the previous contact.
- Asterisk periodically checks whether the contact is reachable.

---

## 12. SIP registration flow

```mermaid
sequenceDiagram
    participant Zoiper
    participant Asterisk
    participant Realtime as Realtime/ODBC
    participant DB as MariaDB

    Zoiper->>Asterisk: SIP REGISTER for 1001
    Asterisk->>Realtime: Load endpoint 1001
    Realtime->>DB: Query ps_endpoints
    DB-->>Realtime: Endpoint configuration

    Asterisk->>Realtime: Load auth 1001
    Realtime->>DB: Query ps_auths
    DB-->>Realtime: Authentication data

    Asterisk->>Realtime: Load AOR 1001
    Realtime->>DB: Query ps_aors
    DB-->>Realtime: AOR configuration

    Asterisk->>Zoiper: Authentication challenge
    Zoiper->>Asterisk: Authenticated REGISTER
    Asterisk-->>Zoiper: 200 OK
```

The current working registrations can be inspected with:

```bash
docker compose exec asterisk \
  asterisk -rx "pjsip show contacts"
```

---

## 13. Dialplan

[`infra/asterisk/config/extensions.conf`](../infra/asterisk/config/extensions.conf) defines the `internal` dialplan context.

Both Realtime endpoints are assigned to this context.

### 13.1 Direct extension calls

```ini
exten => _XXXX,1,NoOp(Calling Realtime PJSIP extension ${EXTEN})
 same => n,Dial(PJSIP/${EXTEN},30)
 same => n,Hangup()
```

`_XXXX` matches any four-digit number.

For example, when `1001` calls `2001`:

```text
Dial(PJSIP/2001,30)
```

Asterisk loads endpoint `2001`, locates its current registered contact and rings it for up to 30 seconds.

### 13.2 Queue entry point

```ini
exten => 700,1,NoOp(Entering support queue)
 same => n,Answer()
 same => n,Queue(support,r,,,60)
 same => n,Hangup()
```

When extension `2001` calls `700`:

1. Asterisk answers.
2. The caller enters queue `support`.
3. The `r` option provides ringback.
4. The queue application runs for up to 60 seconds.
5. Asterisk hangs up after the queue application ends.

### 13.3 Temporary agent login

```ini
exten => *45,1,NoOp(Queue login for ${CALLERID(num)})
 same => n,AddQueueMember(
   support,
   PJSIP/${CALLERID(num)},
   0,
   ,
   PJSIP/${CALLERID(num)}
 )
 same => n,Hangup()
```

When extension `1001` dials `*45`, Asterisk adds:

```text
PJSIP/1001
```

as a dynamic member of queue `support`.

The state interface is also `PJSIP/1001`, allowing the queue to track whether the endpoint is available or in use.

### 13.4 Temporary agent logout

```ini
exten => *46,1,NoOp(Queue logout for ${CALLERID(num)})
 same => n,RemoveQueueMember(
   support,
   PJSIP/${CALLERID(num)}
 )
 same => n,Hangup()
```

These dial codes are intended only for infrastructure validation.

The planned queue-command flow will replace them with commands executed by the Python telephony service:

- `QueueAdd`
- `QueueRemove`
- `QueuePause`

---

## 14. Queue configuration

The `support` queue is stored in the `queues` Realtime table.

### 14.1 Current queue behavior

| Field | Value | Meaning |
|---|---:|---|
| `name` | `support` | Queue identifier |
| `strategy` | `ringall` | Ring all available agents |
| `timeout` | `15` | Ring each attempt for 15 seconds |
| `retry` | `3` | Wait 3 seconds before retrying |
| `wrapuptime` | `5` | Wait 5 seconds after an agent call |
| `ringinuse` | `no` | Do not call an agent already in use |
| `autofill` | `yes` | Distribute multiple waiting calls efficiently |
| `maxlen` | `0` | No configured queue-length limit |
| `servicelevel` | `60` | Service-level target of 60 seconds |
| `joinempty` | `yes` | Allow callers to enter without agents |
| `leavewhenempty` | `no` | Keep callers waiting if no agents are available |
| `reportholdtime` | `yes` | Report hold time |
| `timeoutrestart` | `yes` | Restart timeout when member state changes |

### 14.2 Global queue configuration

[`infra/asterisk/config/queues.conf`](../infra/asterisk/config/queues.conf) contains:

```ini
[general]
persistentmembers=yes
autofill=yes
shared_lastcall=no
```

`persistentmembers=yes` allows dynamic queue memberships to survive an Asterisk restart through Asterisk's internal database.

This is distinct from the MariaDB `queue_members` Realtime table.

The current `*45` flow creates a dynamic runtime member. It does not directly insert a row into `queue_members`.

---

## 15. Queue-call flow

```mermaid
sequenceDiagram
    participant Agent as Zoiper 1001
    participant Caller as Zoiper 2001
    participant Asterisk
    participant DB as MariaDB Realtime

    Agent->>Asterisk: Dial *45
    Asterisk->>Asterisk: Add PJSIP/1001 to support

    Caller->>Asterisk: Dial 700
    Asterisk->>DB: Load queue support
    DB-->>Asterisk: Queue configuration

    Asterisk->>Asterisk: Add caller to waiting queue
    Asterisk->>Agent: Ring PJSIP/1001
    Agent->>Asterisk: Answer
    Asterisk->>Caller: Bridge audio
    Asterisk->>Agent: Bridge audio
```

The current validated scenario is:

```text
1001 joins support
→ 2001 calls 700
→ 2001 waits in support
→ Asterisk rings 1001
→ 1001 answers
```

---

## 16. RTP and media

[`infra/asterisk/config/rtp.conf`](../infra/asterisk/config/rtp.conf) defines:

```ini
rtpstart=10000
rtpend=10100
strictrtp=yes
icesupport=no
```

SIP signaling uses:

```text
UDP 5060
```

Voice media uses:

```text
UDP 10000-10100
```

`strictrtp=yes` helps Asterisk learn and validate the media source.

ICE is disabled because the current environment uses standard SIP softphones on the local network rather than browser-based WebRTC.

---

## 17. Module loading

[`infra/asterisk/config/modules.conf`](../infra/asterisk/config/modules.conf) uses automatic module loading:

```ini
autoload=yes
```

The ODBC modules are preloaded:

```ini
preload => res_odbc.so
preload => res_config_odbc.so
```

This ensures database connectivity and Realtime mapping are available before dependent modules request database-backed objects.

---

## 18. Logging

[`infra/asterisk/config/logger.conf`](../infra/asterisk/config/logger.conf) defines:

- Console logs
- Debug logs
- General message logs

The console includes:

```text
notice
warning
error
verbose
```

Asterisk runs in the foreground with verbose output:

```bash
asterisk -f -vvv
```

Docker therefore captures the Asterisk console output.

Useful commands include:

```bash
docker compose logs -f asterisk
```

and:

```bash
docker compose exec asterisk asterisk -rvvv
```

---

## 19. Asterisk Manager Interface

[`infra/asterisk/config/manager.conf.template`](../infra/asterisk/config/manager.conf.template) configures AMI.

AMI is the primary control and event interface between Asterisk and the Python client.

### 19.1 Current AMI listener

```ini
enabled=yes
port=5038
bindaddr=127.0.0.1
```

AMI is bound only to loopback and is not publicly exposed.

Access is restricted to:

```text
127.0.0.1
```

### 19.2 Credentials

AMI credentials come from environment variables:

```text
AMI_USERNAME
AMI_SECRET
```

The Docker entrypoint renders the final `manager.conf` with `envsubst`.

### 19.3 Implemented Python CLI

Follow the [CLI quick start](../README.md#python-ami-client). The current implementation handles one action at a time.

| Module | Contract |
|---|---|
| [protocol.py](../apps/telephony-service/telephony/protocol.py) | Parse fields at the first colon and serialize CRLF-delimited frames. A dictionary retains only the last value for duplicate keys. |
| [transport.py](../apps/telephony-service/telephony/transport.py) | Read the greeting through one CRLF and messages through two. Retain unread bytes. The default buffer limit is 64 KiB including the delimiter. |
| [client.py](../apps/telephony-service/telephony/client.py) | Validate the greeting, log in with Events off, check Pong and collect QueueStatus events for support through QueueStatusComplete. Log off on normal exit and close the socket on errors. |

Each action gets a fresh ActionID for correlation. It provides no protection against repeated writes. An incomplete response, a missing queue and a complete snapshot with zero callers are three different outcomes. The CLI reports a missing QueueParams event but does not currently fail the process for that condition.

Verify the results against `docker compose exec asterisk asterisk -rx "queue show support"`. Join from extension 1001 with `*45`, repeat the query, then leave with `*46` and confirm the member disappears.

### 19.4 Planned queue operations

| FastAPI route | AMI action |
|---|---|
| GET /queues | QueueStatus |
| GET /queues/{queue}/agents | QueueStatus filtered by queue |
| POST /queues/{queue}/agents | QueueAdd |
| DELETE /queues/{queue}/agents/{id} | QueueRemove |
| PATCH /queues/{queue}/agents/{id}/pause | QueuePause with the requested boolean state |

Test with PJSIP/1001 in the support queue. Verify each change with a fresh status query. If a write times out, check membership and pause state before retrying. Keep credentials out of logs. Use simulated responses for parser tests and run a local call from 2001 to 700 for integration testing.

### 19.5 Future event monitoring

A persistent session will consume agent and caller events, including QueueMemberPause, QueueCallerJoin and AgentConnect. After reconnecting, rebuild the queue view with QueueStatus. Publish normalized events for the dashboard.

---

## 20. Proposed call distribution

### 20.1 Kamailio and Asterisk

Start with one logical queue, `support`, and two test extensions. Register phones at Kamailio. The registrar tracks contacts. Route new inbound calls to healthy PBXs and preserve in-dialog routing. Calls from a PBX to a registered phone must use contact lookup rather than loop back through inbound dispatch.

First keep one active owner of the queue. Drain it before maintenance, fence the old owner on failover and explicitly restore agent logins. Shared Realtime definitions do not migrate live channels, device state or queue positions. A second PBX can accept new calls without recovering existing media sessions.

### 20.2 One reservation per voice agent

For active-active operation, introduce a Python automatic call distributor (ACD) as a module before extracting another service. The originating PBX keeps the caller while requesting an assignment. Integrate the dialplan with a synchronous allocation path before dialing. Keep the current native Queue() flow as a separate baseline. Never let two independent schedulers offer the same agent.

1. Assign a stable call identity scoped to the originating PBX and an attempt ID for retries. Start with FIFO and the longest-idle eligible agent.
2. Within one short MariaDB transaction, claim the waiting call and conditionally reserve an available agent. Enforce one live assignment per call and one voice slot per agent. Persist the attempt and reservation IDs together. A competing request must choose another agent or wait.
3. Return the stored decision on a repeated attempt. The originating PBX must also guard against duplicate dialing. Release database locks before ringing.
4. Track reserved, ringing, busy and wrap-up states. Release on confirmed rejection or abandonment only if the reservation still matches. Reconcile uncertain outcomes before reuse. A delayed release must never clear a newer reservation.

**Acceptance test** — Inject two simultaneous calls through different PBXs targeting agent 1001. Verify exactly one offer. Repeat with a lost response, duplicate event, stale release and a terminated ACD replica. If allocation cannot be confirmed, do not dial.

## 21. Proposed event and dashboard architecture

A continuous worker needs unsolicited AMI events enabled and a reader that separates events from action responses. Use one session per stable PBX identity. A balanced IP alone can connect both workers to the same PBX.

- **Initial read** — Buffer concurrent changes while collecting QueueStatus. Publish a complete per-PBX snapshot only after the matching completion event. Resolve overlaps by identity and re-query ambiguous changes.
- **Live processing** — Apply joins, departures and pauses idempotently. Persist a timestamped, versioned Redis view before notifying subscribers. Reconnect with bounded backoff and jitter, then reconcile periodically.
- **Presentation** — Node.js serves snapshots and pushes changes to React over WebSocket or SSE. Sum distinct waiting entries, deduplicate agents by business ID and keep queue positions local. Flag stale data and show a partial total if a PBX disconnects.
- **Provisioning** — Node.js and TypeScript manage persistent Realtime configuration. Python handles live PBX commands. Redis is a derived view and cannot authorize a second offer.

## 22. Networking and deployment

### 22.1 Local infrastructure ports

| Port | Protocol | Component | Purpose |
|---:|---|---|---|
| `5060` | UDP | Asterisk | SIP signaling |
| `10000-10100` | UDP | Asterisk | RTP audio |
| `5038` | TCP | Asterisk | AMI, loopback only |
| `3307` | TCP | MariaDB mapping | Host-only database access |
| `3306` | TCP | MariaDB container | Internal database port |

For local testing, the phone and computer must be on the same local network.

### 22.2 Local Kubernetes target

Use separate Pods for the PBX and a one-shot Python Job. Set up MariaDB storage, migrations, DNS, AMI access and readiness in [dependency order](../infra/README.md#kubernetes-migration-plan). Keep the existing Compose network unchanged. Test external SIP and RTP separately before adding a second PBX.

### 22.3 Optional cloud deployment

EC2, RDS, API Gateway, Lambda, EventBridge, SQS, DynamoDB and CloudFront remain deployment options. No AWS account is required. If selected, map each service to an existing responsibility and define a single owner for each projection.

---

## 23. Environment rendering

The entrypoint script copies static configuration files into `/etc/asterisk`.

It renders templates using `envsubst`:

```text
manager.conf.template
odbc.ini.template
res_odbc.conf.template
```

This keeps environment-specific credentials out of the committed final configuration files.

The real `.env` file must not be committed.

Only `.env.example` should be public.

---

## 24. Architectural decisions

### 24.1 Monorepo

The repository keeps the Python client, telephony configuration and database initialization together so that interface changes can be reviewed alongside the call flow.

Benefits include:

- One repository for recruiters and contributors
- Shared domain contracts
- Coordinated infrastructure changes
- Simpler CI/CD
- Easier end-to-end testing
- Independent deployment of each service

### 24.2 Asterisk host networking

Host networking was selected because SIP and RTP are sensitive to NAT and port rewriting.

Benefits:

- Direct binding to host port `5060`
- Simpler RTP range handling
- Easier local softphone registration
- Fewer Docker NAT issues

Trade-off:

- Reduced network isolation
- Linux-specific behavior
- Potential host-port conflicts

### 24.3 MariaDB in a bridge network

MariaDB remains isolated in the Compose network and is published only on loopback.

Benefits:

- Database is not exposed to the LAN
- Persistent Docker volume
- Easy access for host-networked Asterisk
- Easy access for the migration service

### 24.4 Realtime configuration with static routing

PJSIP endpoints and the queue are database-backed, while the dialplan remains static.

This balances:

- Dynamic provisioning
- Simpler routing
- Lower implementation risk
- Faster demonstration delivery

A fully database-backed dialplan is not required for the current use case.

### 24.5 AMI for application control

AMI supplies live queue snapshots today. Future commands and event collection must preserve the distinction between desired state, confirmed PBX state and a cached view. Use explicit pause state rather than a toggle. After a timeout, reconcile before retrying and discard stale requests.

### 24.6 Separate routing from allocation

Kamailio locates a phone, the ACD authorizes an offer and Asterisk handles channels. A Redis update after an AMI event is too late to prevent competing offers. Keep the reservation decision on the synchronous path.

## 25. Current limitations

- One Linux host and one PBX. The CLI connects to loopback and exits after one query.
- No Kubernetes deployment, SIP proxy, shared ACD, Redis worker, HTTP service, dashboard or automated deployment pipeline yet.
- No application authorization, historical reporting, SIP TLS or SRTP in the demo.
- Demo SIP passwords in the seed. Restrict the lab network and scope AMI permissions before wider use.
- The four-digit dialplan and queue login codes are intended for trusted lab users.
- No measured capacity target has been met yet.

---

## 26. Production evolution

### Capacity and resilience experiments

Use synthetic traffic in an isolated environment. Start at 10, 50, 100 and 200 simulated agents, then increase only when observed limits allow. Measure concurrent calls separately from arrivals per second. Record hardware, codec, transcoding, recording, duration and ramp profile.

| Experiment | Evidence to collect |
|---|---|
| Allocation under contention | p95 reservation latency, duplicate offers, lock waits and rejection rate |
| End-to-end SIP and RTP | Setup delay, concurrent established calls, audio loss, jitter, CPU and memory |
| Drain and abrupt failure | New call success, interrupted calls, recovery time and agent state after recovery |
| Dashboard disconnect | Snapshot age, partial results and time to convergence |

Before any production use, plan TLS and SRTP, restricted access, credential rotation, authorization, auditing, backups, observability and redundancy for the proxy, database and distributor. A single-node kind cluster cannot demonstrate host-level availability.

---

## 27. Operational commands

### Start the environment

```bash
docker compose up -d --build
```

### View service status

```bash
docker compose ps -a
```

### Follow Asterisk logs

```bash
docker compose logs -f asterisk
```

### Open the Asterisk CLI

```bash
docker compose exec asterisk asterisk -rvvv
```

### Check ODBC

```bash
docker compose exec asterisk \
  asterisk -rx "odbc show"
```

### Check PJSIP endpoints

```bash
docker compose exec asterisk \
  asterisk -rx "pjsip show endpoints"
```

### Check registered contacts

```bash
docker compose exec asterisk \
  asterisk -rx "pjsip show contacts"
```

### Check the queue

```bash
docker compose exec asterisk \
  asterisk -rx "queue show support"
```

### Check active channels

```bash
docker compose exec asterisk \
  asterisk -rx "core show channels verbose"
```

### Stop the environment

```bash
docker compose down
```

### Delete all local database data

```bash
docker compose down -v
```

The last command is destructive and requires the migration and seed process to run again on the next startup.

---

## 28. Validated behavior

The following behavior has been manually validated:

- Docker Compose starts MariaDB, migration and Asterisk services.
- The official Asterisk schema migrations complete successfully.
- Asterisk connects to MariaDB through ODBC.
- Realtime PJSIP endpoints `1001` and `2001` are loaded.
- Zoiper registers both extensions.
- A direct call between `1001` and `2001` works.
- Extension `1001` can join queue `support` by dialing `*45`.
- Extension `2001` can call queue number `700`.
- Asterisk rings extension `1001`.
- The agent can answer the queued call.
- Extension `1001` can leave the queue by dialing `*46`.

---

The [Python tests](../apps/telephony-service/tests/) exercise framing, validation, error handling and a simulated AMI server over TCP. Run the live check in section 19 separately.

## 29. Roadmap

| Stage | Scope | Exit criteria |
|---|---|---|
| Implemented | Compose, Realtime, PJSIP, native queue and Python AMI client | Call 700 and compare the CLI snapshot with Asterisk |
| 1 · Next | Local Kubernetes with separate Asterisk and Python Pods | The Python Job authenticates through internal DNS and reads the support queue |
| 2 · Planned | External SIP and RTP in a controlled test network | Both phones register and a queued call has two-way audio and DTMF |
| 3 · Planned | Kamailio registrar and two Asterisk instances | New calls avoid a drained PBX and reach the registered phone via the proxy |
| 3B · Planned | Custom automatic call distributor (ACD) | Two concurrent calls competing for one agent produce one offer |
| 4 · Planned | AMI event collectors, Redis, Node.js/TypeScript and React | The dashboard recovers from a lost AMI session without double counting |
| 5 · Planned | CI, fault injection and load testing | Publish measured results, test conditions and failure limits |
