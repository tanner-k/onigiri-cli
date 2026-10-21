"""Reproducible two-process claim race used by the ONI-32 acceptance pilot."""

from __future__ import annotations

import json
import multiprocessing
import sys
from pathlib import Path

from onigiri import db, items


def compete(path: str, key: str, owner: str, barrier: object, queue: object) -> None:
    conn = db.connect(path)
    try:
        revision = items.require_item(conn, key).revision
        barrier.wait()
        result = items.claim(conn, key, owner=owner, session=owner,
                             expected_revision=revision)
        queue.put({"owner": owner, "outcome": "won", "revision": result.item.revision})
    except (items.ClaimError, items.RevisionConflict) as exc:
        queue.put({"owner": owner, "outcome": "rejected", "error": str(exc)})
    finally:
        conn.close()


def main(path: Path) -> int:
    setup = db.connect(path)
    try:
        db.init_schema(setup)
        key = items.create_item(setup, kind="project", title="ONI-32 process race",
                                project_slug="RACE", actor="agent:oni32-pilot").key
    finally:
        setup.close()
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    queue = ctx.Queue()
    workers = [ctx.Process(target=compete, args=(str(path), key, owner, barrier, queue))
               for owner in ("agent:race-a", "agent:race-b")]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    outcomes = sorted((queue.get() for _ in workers), key=lambda row: row["owner"])
    payload = {"processes": [worker.exitcode for worker in workers], "outcomes": outcomes}
    print(json.dumps(payload, sort_keys=True))
    return 0 if payload["processes"] == [0, 0] and sum(
        row["outcome"] == "won" for row in outcomes
    ) == 1 else 1


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
