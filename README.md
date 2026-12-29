# Asterisk Realtime Queue Platform

Run a support queue with two SIP phones, inspect it from Python and trace a call from registration to pickup. This lab uses Asterisk 22, PJSIP, MariaDB, ODBC and Docker Compose.

**Current implementation** — Dial `*45` from agent `1001`, call `700` from `2001`, then query `support` through the Asterisk Manager Interface (AMI). Asterisk's native `Queue()` selects the agent. The Python CLI reads a snapshot and exits.

```mermaid
flowchart LR
    Agent["Agent 1001"] <-->|SIP and RTP| PBX["Asterisk 22"]
    Caller["Caller 2001"] <-->|SIP and RTP| PBX
    Python["Python CLI on Linux"] -->|AMI over TCP 5038| PBX
    PBX -->|Realtime via ODBC| DB[("MariaDB")]
    Seed["One-shot migration"] --> DB
```

## Where to start

| Goal | Guide |
|---|---|
| Run the three Compose services | [Start locally](#start-locally) |
| Inspect a live queue or run tests | [Python AMI client](#python-ami-client) |
| Trace a call | [Test the call flow](#test-the-call-flow) |
| Diagnose registration, audio or database issues | [Infrastructure guide](infra/README.md) |
| Review design decisions and failure modes | [System architecture](docs/architecture.md) |

## Repository structure

- [compose.yaml](compose.yaml) defines MariaDB, the migration job and Asterisk.
- [infra/](infra/) contains the image build, configuration templates and seed data.
- [apps/telephony-service/](apps/telephony-service/) contains the Python protocol, TCP transport, AMI client and tests.
- [docs/architecture.md](docs/architecture.md) separates the running system from the target design.

## Requirements

- Linux or Ubuntu
- Docker Engine
- Docker Compose v2
- Two SIP softphones for voice tests
- Python 3.12+ with venv for the CLI and pip 25.1+ for development dependency groups

The current Asterisk container uses Docker host networking and is therefore optimized for Linux.

## Start locally

Create the environment file:

```bash
cp .env.example .env
```

Replace the development passwords and secrets in `.env`, then run:

```bash
docker compose up -d --build
```

Check the services:

```bash
docker compose ps -a
```

Expected state:

```text
db          running (healthy)
migrate     exited (0)
asterisk    running
```

The migration container is a one-shot service. `Exited (0)` means the schema and seed completed successfully.

## Validate Realtime and ODBC

```bash
docker compose exec asterisk \
  asterisk -rx "odbc show"

docker compose exec asterisk \
  asterisk -rx "pjsip show endpoints"

docker compose exec asterisk \
  asterisk -rx "pjsip show contacts"

docker compose exec asterisk \
  asterisk -rx "queue show support"
```

## Python AMI client

From the repository root on the Linux host, with Asterisk running and AMI credentials matching your local `.env`, run the following. The CLI uses the standard library and prompts for missing credentials. Compose does not export its environment to your shell.

```bash
cd apps/telephony-service
python3 -m venv .venv
source .venv/bin/activate
python -m telephony.client
```

A successful run prints `Ping: Pong`, a `Queue: support` line with the current waiting count and the number of members. Try it before and after agent login. Missing queue data is different from a queue with zero callers.

Run the tests from the same service directory. They use mocks and a local TCP server, so a running PBX is optional for this step.

```bash
python -m pip install --group dev
python -m pytest -q tests
python -m ruff check .
python -m ruff format --check .
cd ../..
```

The remaining Compose commands assume the repository root.

## Softphone accounts

Use the Docker host LAN IP as the SIP server.

```text
Port: 5060
Transport: UDP
```

| Role | Extension |
|---|---:|
| Support agent | `1001` |
| Queue caller | `2001` |

Configure unique local SIP passwords in the development seed before initialization. Keep local values out of commits. Check the active database for an existing installation.

## Test the call flow

### Direct call

1. Register extension `1001`.
2. Register extension `2001`.
3. Call `2001` from `1001`, or call `1001` from `2001`.

### Queue call

1. From extension `1001`, dial `*45` to join the `support` queue.
2. From extension `2001`, dial `700`.
3. Asterisk places `2001` in the queue.
4. Extension `1001` rings.
5. Answer the call on extension `1001`.
6. Dial `*46` from `1001` to leave the queue.

Membership changes currently use the dialplan. Python sends `QueueStatus` with unsolicited events disabled. Queue writes and continuous monitoring are future work.

## Useful commands

Follow Asterisk logs:

```bash
docker compose logs -f asterisk
```

Open the Asterisk CLI:

```bash
docker compose exec asterisk asterisk -rvvv
```

Inspect registered contacts:

```bash
docker compose exec asterisk \
  asterisk -rx "pjsip show contacts"
```

Inspect queue state:

```bash
docker compose exec asterisk \
  asterisk -rx "queue show support"
```

Inspect active channels:

```bash
docker compose exec asterisk \
  asterisk -rx "core show channels verbose"
```

## Networking

Asterisk uses Docker host networking to reduce SIP and RTP issues caused by an additional Docker NAT layer.

MariaDB remains in the Compose bridge network and is published only on:

```text
127.0.0.1:3307
```

Current ports:

| Port | Protocol | Purpose |
|---:|---|---|
| `5060` | UDP | SIP signaling |
| `10000-10100` | UDP | RTP audio |
| `5038` | TCP | AMI, loopback only |
| `3307` | TCP | MariaDB host mapping, loopback only |

Do not expose AMI or MariaDB directly to the internet.

## Documentation

- [Complete system architecture](docs/architecture.md)
- [Infrastructure setup and troubleshooting](infra/README.md)

## Proposed architecture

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

Kamailio will locate phones. The ACD will reserve an agent before the originating PBX dials. Redis will supply the dashboard with a recoverable view of each queue. The two MariaDB boxes represent separate data responsibilities and can share one database instance. The diagram omits RTP paths.

## Roadmap

| Stage | Scope | Exit criteria |
|---|---|---|
| Implemented | Compose, Realtime, PJSIP, native queue and Python AMI client | Call 700 and compare the CLI snapshot with Asterisk |
| 1 · Next | Local Kubernetes with separate Asterisk and Python Pods | The Python Job authenticates through internal DNS and reads the support queue |
| 2 · Planned | External SIP and RTP in a controlled test network | Both phones register and a queued call has two-way audio and DTMF |
| 3 · Planned | Kamailio registrar and two Asterisk instances | New calls avoid a drained PBX and reach the registered phone via the proxy |
| 3B · Planned | Custom automatic call distributor (ACD) | Two concurrent calls competing for one agent produce one offer |
| 4 · Planned | AMI event collectors, Redis, Node.js/TypeScript and React | The dashboard recovers from a lost AMI session without double counting |
| 5 · Planned | CI, fault injection and load testing | Publish measured results, test conditions and failure limits |

One queue and two extensions keep the example reproducible. Hundreds of concurrent agents and calls are a load-test target. No capacity benchmark or failover guarantee is claimed.

## Security notice

This repository currently contains local development credentials and configuration intended for demonstration.

Before deploying:

- Replace all SIP, database and AMI credentials.
- Keep `.env` out of version control.
- Restrict SIP and RTP access.
- Keep AMI and MariaDB private.
- Use HTTPS for public web traffic.
- Store production secrets in an appropriate secrets-management service.

## Project scope

This project is currently a technical demonstration and learning environment. It is not yet a production-ready contact-center platform.
