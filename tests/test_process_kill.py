"""Kill a real worker process between the downstream write and the acknowledgement.

`--failure after` in the CLI simulates this inside one process; this test uses a separate
OS process that exits abruptly via os._exit (no cleanup handlers, no commit of the ack),
then verifies recovery from the parent process.
"""
import subprocess
import sys
import textwrap

from outbox_lab.service import OutboxService

CHILD = textwrap.dedent(
    """
    import os, sys
    from outbox_lab.service import OutboxService
    svc = OutboxService(sys.argv[1], lease_seconds=30)
    row = svc.claim(now=100)
    svc._deliver(row, 100)   # downstream side effect committed
    os._exit(137)            # process dies before _finish() acknowledges the event
    """
)


def test_killed_worker_process_is_recovered_without_duplicate_effect(tmp_path):
    db = tmp_path / "kill.sqlite"
    svc = OutboxService(db, lease_seconds=30)
    created = svc.create_order(100, "kill", now=100)

    proc = subprocess.run([sys.executable, "-c", CHILD, str(db)], capture_output=True, timeout=60)
    assert proc.returncode == 137, proc.stderr.decode()

    assert svc.list_events()[0]["status"] == "processing"  # orphaned by the dead process
    assert svc.stats()["deliveries"] == 1
    assert svc.recover_stale(now=129) == 0  # lease still valid
    assert svc.recover_stale(now=130) == 1
    replay = svc.process_one(now=130)
    assert replay["outcome"] == "delivered" and replay["new_delivery"] is False
    assert svc.stats()["deliveries"] == 1
    assert svc.get_order(created["order_id"])["attempts"] == 2
