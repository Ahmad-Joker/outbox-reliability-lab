# Outbox Reliability Lab

[![Python CI](https://github.com/Ahmad-Joker/outbox-reliability-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/Ahmad-Joker/outbox-reliability-lab/actions/workflows/ci.yml)

**Problem.** A service that saves a record and then notifies another system can lose the
notification if it crashes between the two steps, and it can send the notification twice
if it crashes after sending but before recording that it did. **Solution.** This lab
implements the *transactional outbox* and *idempotent consumer* patterns in about 400 lines
of Python and SQLite, then lets you break it on purpose: inject delivery failures,
kill a worker mid-delivery, let leases expire. The test suite checks that every event is
either delivered with exactly one downstream effect or parked in a dead-letter state with
its error recorded.

> **Scope.** Local, educational and fully simulated. There are no real payments, external
> services or message brokers. The "downstream system" is a table in the same SQLite file.
> See [delivery guarantees](#delivery-guarantees) for what that does and does not prove.

![Dashboard showing delivered, retrying, dead-lettered and queued events](docs/images/dashboard.png)

## Quick start (about 2 minutes, no accounts or API keys)

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python -m pytest -q                # 21 tests
outbox-lab --db demo.sqlite demo   # deterministic failure -> retry -> crash -> recovery run
```

The `demo` command prints a JSON record of each step. Expected end state:
`{"orders": 2, "deliveries": 2, "events": {"delivered": 2}, "audit_records": 10}`. Two
orders, two downstream effects, even though one event was retried and the other was
re-delivered after a simulated crash.

**With Docker** (API + separate worker container sharing one volume):

```bash
bash scripts/compose_smoke.sh      # builds, creates an order over HTTP, waits for the worker, tears down
# or interactively:
docker compose up --build          # http://127.0.0.1:8000/dashboard and /docs
```

## Fault-injection walkthrough

Every failure mode the project claims to handle can be reproduced from the CLI. Full
walkthrough with real output: [docs/FAULT_INJECTION.md](docs/FAULT_INJECTION.md).

| Scenario | How to trigger it | What should happen | Proved by |
|---|---|---|---|
| Delivery fails | `worker --failure before` | `retry` with backoff 1 s, 2 s, 4 s … (cap 60 s), then delivered | `test_retry_backoff_and_success` |
| Delivery keeps failing | 3 × `worker --failure before` | `dead` (dead-letter), no downstream effect | `test_dead_letter_after_bounded_retries` |
| Worker dies after the side effect, before the ack | `worker --failure after`, or a real `os._exit` in a child process | lease expires → `recover` → redelivery is **suppressed** by the inbox | `test_crash_after_delivery_…`, `test_killed_worker_process_…` |
| A slow worker reports after its lease expired | (test only) | late result is ignored and audited as `stale_ack_ignored` | `test_stale_worker_*` |
| Six workers race for one event | (test only) | exactly one claims it | `test_concurrent_workers_claim_one_event` |
| Outbox insert fails | SQL trigger in test | order rolls back too; no orphaned order | `test_atomic_rollback_when_outbox_insert_fails` |
| Client retries `POST /orders` | same `Idempotency-Key` | same order returned; different amount → `409` | `test_order_idempotency_and_conflict`, `test_http_primary_flow` |

## Architecture

```mermaid
flowchart LR
  C[Client] -- "POST /orders<br/>Idempotency-Key" --> API[FastAPI]
  API -- "one transaction" --> DB[(SQLite · WAL<br/>orders + outbox)]
  W[Worker loop] -- "1 · claim: BEGIN IMMEDIATE<br/>lease_until + lease_token" --> DB
  W -- "2 · deliver" --> IN[(Simulated inbox<br/>PRIMARY KEY event_id)]
  W -- "3 · ack / retry / dead<br/>fenced on lease_token" --> DB
  R[recover_stale] -- "expired lease → retry or dead" --> DB
  DB --> AUD[(audit log)] --> D[/dashboard · /stats/]
```

1. **Transactional outbox.** `POST /orders` writes the order and its `OrderCreated` event in
   one transaction, so an event exists if and only if the order does.
2. **Leased claim.** A worker claims the oldest due event under `BEGIN IMMEDIATE`, setting
   `status='processing'`, a lease deadline and a random **lease token**.
3. **Idempotent inbox.** Delivery inserts into a table keyed by `event_id`;
   `INSERT OR IGNORE` turns a redelivery into a no-op and reports it as a duplicate.
4. **Fenced acknowledgement.** The ack (or failure) only applies if the row is still
   `processing` *with the same token*. A worker that lost its lease cannot overwrite the
   newer owner's state.
5. **Recovery.** `recover_stale` returns expired `processing` events to `retry`, or to
   `dead` once `max_attempts` (default 3) is used up.

More detail and the trade-offs: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

**Stack:** Python 3.11–3.13, FastAPI, SQLite (WAL), pytest, ruff, Docker Compose, GitHub
Actions.

## Delivery guarantees

| Property | Status |
|---|---|
| Event is recorded iff the order is | **Yes.** Same SQLite transaction (tested with an injected insert failure) |
| Event is processed at least once (or dead-lettered) | **Yes.** Leases + recovery + bounded retries |
| At most one *downstream effect* per event | **Yes, for the simulated inbox only**, because it deduplicates on `event_id` |
| Exactly-once delivery to an arbitrary external service | **No, not claimed.** A real receiver must persist its own idempotency keys |
| Multi-node / distributed coordination | **No.** One SQLite file; workers are threads or processes on one host |

## Measured results

All numbers come from commands in this repository; raw JSON is in
[docs/benchmarks/](docs/benchmarks/).

| Check | Result |
|---|---|
| `python -m pytest -q` | **21 passed** (Windows 11 / Python 3.13 locally; CI runs 3.11, 3.12, 3.13 on Ubuntu) |
| `ruff check .` (incl. bandit security rules) | clean |
| `bash scripts/compose_smoke.sh` | **PASS**: API healthy, idempotent repeat returned the same order, worker container delivered it, 1 order / 1 delivery |
| `pip-audit` (project dependencies) | no known vulnerabilities |
| `python scripts/bench.py --events 1000 --workers 1` | **185.6 events/s**, p50 5.1 ms per event (was 21.7 events/s, p50 41.0 ms before the connection-reuse fix). 1000/1000 delivered once |

The benchmark is a **single-machine lab measurement**, not a capacity claim. Adding workers
does not raise throughput, because SQLite allows one writer at a time. Under 4-thread
contention one run sent an event through the retry path after a lock timeout, and it was
still delivered once. See [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

## Engineering decisions and what I changed after review

The MVP ([PR #1](https://github.com/Ahmad-Joker/outbox-reliability-lab/pull/1)) passed its
16 tests. A review of the code then found and fixed three problems:

1. **A worker that lost its lease could still overwrite state** (correctness). Worker A
   claims, stalls past its lease; the event is recovered and claimed by B; A's late failure
   then moved B's event back to `retry`, so a third worker could claim it concurrently.
   Fixed with a per-claim fencing token and a forward-only schema migration
   (`PRAGMA user_version`); covered by regression tests that failed before the fix.
2. **Connections were never closed** (resource leak). `with sqlite3.connect(...)` only
   commits; it does not close. On Windows this also kept the database file locked.
3. **Opening a connection per operation dominated latency** (performance). Profiling showed
   ~13 ms per connection versus ~1.5 ms per committed write on a reused one. Each worker
   thread now reuses one connection: **8.5× throughput** for one worker, with
   `synchronous=FULL` kept so durability does not change.

Plus operational basics: `/health` performs a real storage read and returns `503` on
failure; the worker logs one JSON object per line and survives transient lock errors;
the container runs as non-root with a healthcheck; CI adds lint, a Python version
matrix, a dependency audit, a Compose end-to-end job and a secret scan.

## Project layout

```
src/outbox_lab/db.py        schema, WAL, migrations
src/outbox_lab/service.py   outbox writes, leased claims, fenced acks, retry, recovery, audit
src/outbox_lab/api.py       HTTP API, health check, read-only dashboard
src/outbox_lab/cli.py       worker loop (JSON logs), fault injection, deterministic demo
tests/                      21 tests: idempotency, rollback, retry, dead letter, crash, races, migration
scripts/                    compose_smoke.sh, bench.py
docs/                       architecture, fault-injection walkthrough, benchmarks, verification log
```

## Known limitations and what production would need

- **No authentication or tenancy.** The API must not be exposed publicly as-is. Compose
  binds it to `127.0.0.1`.
- **One SQLite file** stands in for both the producer database and the downstream service.
  Production would put the outbox in the service's own database (e.g. PostgreSQL with
  `FOR UPDATE SKIP LOCKED` for parallel claims) and publish to a broker (Kafka, SQS, …) or
  call real receivers that enforce idempotency themselves.
- **Retries do not classify errors.** Every failure is treated as transient. Production
  would separate permanent errors, add jitter, and provide an operator re-drive for
  dead-lettered events.
- **Polling, not change-data-capture.** Fine at this scale; at higher volume CDC
  (e.g. Debezium) avoids polling cost and latency.
- **Metrics are a dashboard snapshot**, not Prometheus/OpenTelemetry.

## Evidence

[PROJECT_EVIDENCE.md](PROJECT_EVIDENCE.md) links each claim above to its test, commit, CI
run or benchmark file. The original build log is in
[docs/VERIFICATION.md](docs/VERIFICATION.md) and the
[explanatory PDF](docs/Outbox_Reliability_Lab_Explanation_2026-11-01.pdf).

