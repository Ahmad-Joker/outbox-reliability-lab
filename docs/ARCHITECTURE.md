# Architecture and design decisions

```
                HTTP (idempotency key)
                        |
                    FastAPI
                        |
             BEGIN IMMEDIATE + COMMIT
                        |
                SQLite database
                /             \
          orders            outbox (queued)
                                |
                         polling worker
                       claim + lease/attempt
                                |
                     simulated inbox INSERT
                        UNIQUE(event_id)
                                |
                  ack / retry / dead letter
                (fenced: status='processing'
                 AND lease_token = claim's)
                                |
                     audit + dashboard
```

**Atomicity:** order and outbox insertion are in one database transaction. An injected SQL trigger failure rolls back both.

**Delivery:** worker claim is serialized with `BEGIN IMMEDIATE`. The inbox is separately committed. A simulated crash after inbox commit leaves outbox `processing`; recovery after 30-second lease changes it to `retry`. Redelivery sees existing `event_id` and performs no second simulated effect.

**Fencing (added after review):** every claim writes a random `lease_token`. The ack and the failure update both include `WHERE status='processing' AND lease_token=?`. If the worker's lease expired and the event was recovered or re-claimed in the meantime, the update matches no row; the late result is written to the audit log as `stale_ack_ignored` and otherwise discarded. Without this, a slow worker could release an event that another worker was processing, letting a third worker claim it concurrently. The inbox would still have prevented a duplicate *effect*, but the outbox state would be wrong and attempts would be double-counted. The inbox deduplication and the fencing protect different things: the inbox protects the receiver, and the fence protects the outbox's own state machine.

**Connections:** each worker thread reuses one SQLite connection (`check_same_thread=False`, never shared mid-transaction). A connection that raises `DatabaseError` is discarded and reopened on next use. Reusing connections removed ~13 ms of setup per operation; see [BENCHMARKS.md](BENCHMARKS.md).

**Schema migrations:** `PRAGMA user_version` tracks the schema version. `initialize()` applies forward-only steps (v1 → v2 adds `lease_token`), so a database created by the first MVP keeps working.

**At-least-once:** retries may repeat attempts. Idempotency is provided by the simulated receiver, not a promise of exactly-once delivery to arbitrary external services. A real remote receiver must persist its own idempotency keys.

**Retry:** 1, 2, 4... seconds, capped at 60 seconds. Max attempts 3; after that dead-letter state. An expired lease at max attempts also becomes dead. For a real system, retries should classify transient vs permanent errors and support manual re-drive.

**Security:** No remote side effects, no SQL value interpolation (only bound parameters), no secrets or PII fixtures. The API has no authentication and must not be publicly exposed as-is; Compose binds it to 127.0.0.1. The container runs as a non-root user. CI runs ruff's bandit rules, pip-audit and gitleaks. Docker Compose was verified end to end on 2026-12-27 (`scripts/compose_smoke.sh`).

**Operations:** `/health` reads from the database and returns 503 if that fails, so the container healthcheck catches a broken volume, not just a live process. The worker logs one JSON object per line (`worker_started`, `event_processed`, `leases_recovered`, `worker_error`) and keeps polling after transient `OperationalError`s such as lock timeouts.

**Data flow:** `OrderRequest` (amount_cents integer) + `Idempotency-Key` -> `orders` + `outbox` -> `deliveries` -> `audit` and `/stats`. Money is integer cents; no floats for money. Timestamps stored as UTC epoch seconds, converted to ISO UTC in order/audit responses.
