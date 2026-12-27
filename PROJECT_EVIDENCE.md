# Project evidence

Each claim in the README, and where to check it. "Lab" means measured locally on the
author's laptop; nothing here has served real users or real traffic.

| Claim | Evidence | Type |
|---|---|---|
| Order + event written atomically | [`test_atomic_rollback_when_outbox_insert_fails`](tests/test_service.py) | automated test |
| Idempotent `POST /orders`; 409 on conflicting reuse | [`test_order_idempotency_and_conflict`](tests/test_service.py), [`test_http_primary_flow`](tests/test_api.py) | automated test |
| Retry with backoff, then dead letter after 3 attempts | [`test_retry_backoff_and_success`, `test_dead_letter_after_bounded_retries`](tests/test_service.py) | automated test |
| Crash after delivery → lease recovery → no duplicate effect | [`test_crash_after_delivery_and_idempotent_recovery`](tests/test_service.py), [`test_killed_worker_process_is_recovered_without_duplicate_effect`](tests/test_process_kill.py) (real `os._exit`) | automated test |
| Lease-fencing bug found and fixed | fix commit [`73f820e`](https://github.com/Ahmad-Joker/outbox-reliability-lab/commit/73f820e), regression tests `test_stale_worker_*` in [tests/test_service.py](tests/test_service.py) | code review + test |
| v1 databases migrate in place | [`test_v1_database_is_migrated_in_place`](tests/test_service.py) | automated test |
| Health check reports storage failure | [`test_health_reports_storage_failure`](tests/test_api.py) | automated test |
| Docker Compose stack works end to end | [`scripts/compose_smoke.sh`](scripts/compose_smoke.sh), `compose` job in [CI](https://github.com/Ahmad-Joker/outbox-reliability-lab/actions/workflows/ci.yml); passed locally 2026-12-27 | CI + local run |
| 8.5× worker throughput after the connection fix | perf commit [`14e9a40`](https://github.com/Ahmad-Joker/outbox-reliability-lab/commit/14e9a40), [docs/BENCHMARKS.md](docs/BENCHMARKS.md), raw JSON in [docs/benchmarks/](docs/benchmarks/) | lab measurement |
| Lint, dependency audit, secret scan | [.github/workflows/ci.yml](.github/workflows/ci.yml) | CI |
| Fault-injection walkthrough output | [docs/FAULT_INJECTION.md](docs/FAULT_INJECTION.md) | manual run, 2026-12-27 |

**Pull requests**
- [#1](https://github.com/Ahmad-Joker/outbox-reliability-lab/pull/1): MVP (outbox, worker, retries, dead letter, recovery, 16 tests).
- [#2](https://github.com/Ahmad-Joker/outbox-reliability-lab/pull/2): review fixes, hardening, benchmarks and documentation (this evidence file).

**History:** [build and verification log](docs/VERIFICATION.md) ·
[explanatory PDF from the original build](docs/Outbox_Reliability_Lab_Explanation_2026-11-01.pdf)

**Not demonstrated:** a deployed public instance, multi-node operation, a real broker or
receiver, authentication, or any usage by real users.
