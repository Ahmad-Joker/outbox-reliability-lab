# Benchmarks

**What this measures:** how fast one process drains a backlog of 1000 outbox events through
the full claim → inbox write → fenced ack path, on one machine. It is a lab measurement of
this implementation, useful for comparing versions of the code. It is not a capacity or
production performance claim.

## Reproduce

```bash
python scripts/bench.py --events 1000 --workers 1
python scripts/bench.py --events 1000 --workers 4

# Linux, inside the project image:
docker build -t outbox-lab:bench .
docker run --rm -v "$PWD/scripts:/scripts:ro" outbox-lab:bench python /scripts/bench.py --events 1000 --workers 1
```

Workload: 1000 orders enqueued one by one, then N threads call `process_one()` until no
event is due. Each event costs three short write transactions (claim, inbox insert, ack)
with `journal_mode=WAL` and the default `synchronous=FULL`.

## Results (2026-12-27)

Machine: Windows 11 laptop; the Linux rows run in Docker Desktop (WSL2 kernel 6.6) on the
same laptop. "Before" is commit `3eea21c` (connection opened per operation); "after" is
`14e9a40` (one reused connection per worker thread). Raw output:
[benchmarks/](benchmarks/).

| Platform | Workers | Before: events/s | After: events/s | Before p50 / p95 / p99 (ms) | After p50 / p95 / p99 (ms) |
|---|---:|---:|---:|---|---|
| Windows 11, Python 3.13 | 1 | 21.7 | **185.6** | 41.0 / 53.7 / 198.9 | **5.1 / 6.9 / 11.5** |
| Windows 11, Python 3.13 | 4 | 41.3 | **178.0** | 70.7 / 207.2 / 650.7 | **5.2 / 7.8 / 89.9** |
| Linux container, Python 3.12 | 1 | 17.6 | **161.2** | 37.1 / 125.4 / 212.4 | **5.8 / 8.4 / 14.9** |
| Linux container, Python 3.12 | 4 | 51.2 | **158.8** | 18.9 / 147.2 / 1855.9 | **5.8 / 8.9 / 60.0** |

In **every run, all 1000 events ended `delivered` with exactly one inbox row each**
(`all_events_delivered_once: true`).

## Reading the numbers

- **Why it was slow before.** Profiling showed opening a SQLite connection (WAL pragma,
  schema parse, shared-memory map) cost ~13 ms, against ~1.5 ms for a committed write on an
  open connection. Each event opened three, so ~40 ms per event.
- **Why more workers do not help now.** SQLite allows one writer at a time. Before the fix,
  extra threads overlapped their connection setup, which is why 4 workers looked faster
  then. Now the writes themselves are the bottleneck.
- **Contention is visible in the tail.** With 4 threads, p99 rises and occasionally a write
  waits longer than the 5 s busy timeout. In one recorded Linux run
  (`after-linux-w4.json`), one delivery hit `database is locked`, was recorded as `retry`,
  and succeeded on the next attempt. That is the designed failure path, and the event was
  still delivered once.
- **`synchronous=NORMAL`** would remove the fsync per commit and be much faster, but in WAL
  mode it can lose the most recent commits on power loss. It was not enabled, because this
  lab's point is not to lose events.
