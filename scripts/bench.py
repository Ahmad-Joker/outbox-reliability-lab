"""Single-machine throughput/latency measurement for the SQLite outbox worker.

This is a lab measurement of this implementation on the machine that runs it,
not a capacity claim. Every event pays two short SQLite write transactions plus
one for the simulated inbox, with WAL enabled and a fresh connection per step.

    python scripts/bench.py --events 1000 --workers 1
    python scripts/bench.py --events 1000 --workers 4
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import platform
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from outbox_lab.service import OutboxService


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=int, default=1000)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        svc = OutboxService(Path(tmp) / "bench.sqlite")
        t0 = time.perf_counter()
        for i in range(args.events):
            svc.create_order(100 + i, f"bench-{i}")
        enqueue_s = time.perf_counter() - t0

        latencies: list[float] = []
        lock_timeouts = 0
        outcomes: collections.Counter[str] = collections.Counter()

        def drain() -> int:
            nonlocal lock_timeouts
            done = 0
            while True:
                start = time.perf_counter()
                try:
                    result = svc.process_one()
                except sqlite3.OperationalError:
                    # Writer contention beyond busy_timeout; the CLI worker loop logs and retries the same way.
                    lock_timeouts += 1
                    continue
                if result is None:
                    return done
                outcomes[result["outcome"]] += 1
                latencies.append(time.perf_counter() - start)
                done += 1

        t1 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            processed = sum(pool.map(lambda _: drain(), range(args.workers)))
        drain_s = time.perf_counter() - t1
        stats = svc.stats()
        svc.close()

    latencies.sort()
    q = statistics.quantiles(latencies, n=100)
    print(json.dumps({
        "events": args.events,
        "workers": args.workers,
        "process_one_calls_with_work": processed,
        "outcomes": dict(outcomes),
        "downstream_effects": stats["deliveries"],
        "all_events_delivered_once": stats["deliveries"] == args.events and stats["events"] == {"delivered": args.events},
        "lock_timeouts_retried": lock_timeouts,
        "enqueue_orders_per_s": round(args.events / enqueue_s, 1),
        "drain_events_per_s": round(processed / drain_s, 1),
        "process_one_ms": {"p50": round(q[49] * 1000, 2), "p95": round(q[94] * 1000, 2), "p99": round(q[98] * 1000, 2)},
        "python": platform.python_version(),
        "platform": platform.platform(terse=True),
    }, indent=2))


if __name__ == "__main__":
    main()
