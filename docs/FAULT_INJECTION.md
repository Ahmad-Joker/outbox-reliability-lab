# Fault-injection walkthrough

Every command below was run on 2026-12-27 (Windows 11, Python 3.13) and the output is
pasted as printed, with JSON reformatted to one line. IDs will differ on your machine.
Use a fresh database file per scenario so the oldest-due event is the one you just created.

## 1. Transient failure → retry with backoff → delivered

```console
$ outbox-lab --db r.sqlite submit --amount 1200 --key failure-case
{"created":true,"event_id":"c1d0fe9c-…","order_id":"e4b4f1f1-…"}

$ outbox-lab --db r.sqlite worker --failure before      # fail before touching the inbox
{"attempt":1,"event_id":"c1d0fe9c-…","new_delivery":false,"outcome":"retry"}

$ outbox-lab --db r.sqlite worker                       # immediately: still backing off (1 s)
{"outcome":"no_due_events"}

$ sleep 1.2; outbox-lab --db r.sqlite worker
{"attempt":2,"event_id":"c1d0fe9c-…","new_delivery":true,"outcome":"delivered"}
```

Backoff is `min(2^(attempt-1), 60)` seconds: 1, 2, 4, … capped at a minute.

## 2. Persistent failure → dead letter

```console
$ outbox-lab --db dl.sqlite submit --amount 900 --key dl
$ outbox-lab --db dl.sqlite worker --failure before
{"attempt":1,…,"outcome":"retry"}
$ sleep 1.1; outbox-lab --db dl.sqlite worker --failure before
{"attempt":2,…,"outcome":"retry"}
$ sleep 2.1; outbox-lab --db dl.sqlite worker --failure before
{"attempt":3,…,"outcome":"dead"}

$ outbox-lab --db dl.sqlite stats
{"audit_records":7,"deliveries":0,"events":{"dead":1},"orders":1}
```

The event stops being claimed and keeps `last_error` for an operator. There is no
automatic re-drive (see limitations in the README).

## 3. Crash after the side effect, before the acknowledgement

This is the case that makes at-least-once delivery produce duplicates without an
idempotent receiver.

```console
$ outbox-lab --db crash.sqlite submit --amount 2200 --key crash-case
$ outbox-lab --db crash.sqlite worker --failure after    # inbox row committed, ack skipped
{"attempt":1,…,"new_delivery":true,"outcome":"simulated_crash_after_delivery"}

$ outbox-lab --db crash.sqlite recover                   # before the 30 s lease expires
{"recovered":0}
$ sleep 30; outbox-lab --db crash.sqlite recover
{"recovered":1}
$ outbox-lab --db crash.sqlite worker
{"attempt":2,…,"new_delivery":false,"outcome":"delivered"}   # duplicate suppressed
$ outbox-lab --db crash.sqlite stats
{"audit_records":5,"deliveries":1,"events":{"delivered":1},"orders":1}
```

`--failure after` simulates the crash inside one process. `tests/test_process_kill.py` does
it for real: a child Python process claims the event, writes the inbox row and calls
`os._exit(137)`, so no cleanup handler or ack runs. The parent then sees the event stuck in
`processing`, recovers it after the lease and confirms the inbox still has one row.

## 4. All of the above in one deterministic run

`demo` drives a simulated clock, so nothing has to wait:

```console
$ outbox-lab --db demo.sqlite demo
injected_failure  {"attempt": 1, "new_delivery": false, "outcome": "retry"}
retried           {"attempt": 2, "new_delivery": true,  "outcome": "delivered"}
simulated_crash   {"attempt": 1, "new_delivery": true,  "outcome": "simulated_crash_after_delivery"}
leases_recovered  1
replayed          {"attempt": 2, "new_delivery": false, "outcome": "delivered"}
stats             {"audit_records": 10, "deliveries": 2, "events": {"delivered": 2}, "orders": 2}
```

CI runs this command on every push.

## 5. Inspecting what happened

```console
$ outbox-lab --db crash.sqlite events                     # status, attempts, last_error per event
$ curl http://127.0.0.1:8000/events/<event_id>/audit      # queued → claimed → recovered → claimed → delivered
```

The audit trail records every transition, including `stale_ack_ignored` when a worker
reports after losing its lease.

## Scenarios covered only by tests

| Scenario | Test |
|---|---|
| Worker A's late *failure* after B re-claimed the event is ignored; B keeps ownership | `test_stale_worker_failure_cannot_release_newer_claim` |
| Worker A's late *success* does not acknowledge B's claim | `test_stale_worker_success_does_not_ack_newer_claim` |
| Six threads race for one event; one wins | `test_concurrent_workers_claim_one_event` |
| Outbox insert fails → order rolled back | `test_atomic_rollback_when_outbox_insert_fails` |
| A crashed event at `max_attempts` goes to `dead`, not `retry` | `test_crashed_max_attempts_becomes_dead` |
| A database created by the v1 schema is migrated on startup | `test_v1_database_is_migrated_in_place` |
| `/health` returns 503 when storage fails | `test_health_reports_storage_failure` |
