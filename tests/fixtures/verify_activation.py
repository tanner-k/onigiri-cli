"""Run the documented activation sequence on a NEW synthetic schema-1 store.

Usage: python tests/fixtures/verify_activation.py [--oni PATH] [--keep]

Never touches the live/default store: every command gets an explicit new
ONIGIRI_HOME under a fresh temp directory. The ``activation`` block is
extracted verbatim from docs/routines.md and executed, so the docs are what is
verified. Exits non-zero on any mismatch.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs" / "routines.md"


def activation_block() -> str:
    match = re.search(r"```bash activation\n(.*?)```", DOCS.read_text(encoding="utf-8"), re.S)
    if not match:
        raise SystemExit("no ```bash activation block in docs/routines.md")
    return match.group(1)


def oni(exe: str, home: Path, *args: str) -> object:
    done = subprocess.run(
        [exe, *args, "--json"], env={**os.environ, "ONIGIRI_HOME": str(home)},
        cwd=home, text=True, capture_output=True, check=True,
    )
    return json.loads(done.stdout) if done.stdout.strip() else None


def downgrade_to_v1(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        for column in ("last_check", "claim_expires_at", "claim_token",
                       "claim_session", "claim_owner", "revision"):
            conn.execute(f"ALTER TABLE item DROP COLUMN {column}")
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    finally:
        conn.close()


def snapshot(db_path: Path) -> tuple[int, list[tuple], list[tuple]]:
    conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        items = conn.execute("SELECT key, kind, path, title, status FROM item ORDER BY key").fetchall()
        events = conn.execute(
            "SELECT id, ts, item_key, field, old, new, actor FROM event ORDER BY id").fetchall()
        return version, items, events
    finally:
        conn.close()


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"FAIL: {message}")
    print(f"ok: {message}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--oni", default=str(ROOT / ".venv" / "bin" / "oni"),
                    help="reviewed executable (default: this checkout's venv)")
    ap.add_argument("--keep", action="store_true", help="keep the temp directory")
    args = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="onigiri-activation-"))
    home, archive = work / "home", work / "archive" / "pre-activation.db"
    home.mkdir()
    archive.parent.mkdir()
    print(f"disposable fixture: {work}")
    try:
        actor = ("--actor", "agent:claude")
        oni(args.oni, home, "add", "--kind", "project", "--title", "Seed", "--slug", "SEED", *actor)
        oni(args.oni, home, "add", "--kind", "epic", "--title", "Rel", "--parent", "SEED", *actor)
        oni(args.oni, home, "add", "--kind", "story", "--title", "Feat", "--parent", "SEED-1", *actor)
        oni(args.oni, home, "add", "--kind", "task", "--title", "Work", "--parent", "SEED-2", *actor)
        oni(args.oni, home, "note", "new", "--title", "history", "--body", "kept", *actor)
        db_path = home / "onigiri.db"
        downgrade_to_v1(db_path)
        before = snapshot(db_path)
        check(before[0] == 1 and len(before[1]) == 4 and len(before[2]) >= 5,
              f"seeded schema-1 store ({len(before[1])} items, {len(before[2])} events)")

        env = {**os.environ, "ONI": args.oni, "ONIGIRI_HOME": str(home), "ARCHIVE": str(archive)}
        run = subprocess.run(["bash", "-c", activation_block()], env=env, text=True,
                             capture_output=True, cwd=work)
        sys.stdout.write(run.stdout)
        sys.stderr.write(run.stderr)
        check(run.returncode == 0, "documented activation block exits 0")

        after = snapshot(db_path)
        backup = snapshot(archive)
        check(after[0] == 4, "store is schema 4 after activation")
        check(backup[0] == 1, "backup remains schema 1")
        check(backup[1] == before[1] and backup[2] == before[2], "backup matches pre-upgrade data")
        check(after[1] == before[1], "seeded items survive migration unchanged")
        check(after[2][:len(before[2])] == before[2], "seeded event history survives in order")

        # Failure paths must be clear, not silent.
        again = subprocess.run(["bash", "-c", activation_block()],
                               env={**env, "ARCHIVE": str(work / "archive" / "second.db")},
                               text=True, capture_output=True, cwd=work)
        check(again.returncode != 0 and "expected schema 1, found 4" in again.stderr,
              "re-running on an upgraded store aborts with a clear schema message")
        clash = subprocess.run(["bash", "-c", activation_block()],
                               env={**env, "ONIGIRI_HOME": str(work / "empty")},
                               text=True, capture_output=True, cwd=work)
        check(clash.returncode != 0, "a missing/wrong store aborts the sequence")

        # Store selection must not fall back to the default home: run the block
        # with shell-LOCAL assignments (nothing inherited) and a recorder as ONI.
        recorder = work / "fake-oni"
        calls = work / "calls.log"
        recorder.write_text(f'#!/bin/bash\necho "${{ONIGIRI_HOME-UNSET}}" >> {calls}\n'
                            'echo \'{"store":{"schema_version":4}}\'\n')
        recorder.chmod(0o755)
        scrubbed = {k: v for k, v in os.environ.items()
                    if k not in ("ONI", "ONIGIRI_HOME", "ARCHIVE")}
        local = (f'ONI={recorder}; ONIGIRI_HOME={work / "local-home"}; '
                 f'ARCHIVE={work / "archive" / "x.db"}; ')
        run = subprocess.run(["bash", "-c", local + activation_block()], env=scrubbed,
                             text=True, capture_output=True, cwd=work)
        seen = set(calls.read_text().split()) if calls.exists() else set()
        check(seen == {str(work / "local-home")},
              f"shell-local ONIGIRI_HOME reaches every oni call (saw {sorted(seen)})")
        for missing in ("ONI", "ONIGIRI_HOME", "ARCHIVE"):
            calls.unlink(missing_ok=True)
            partial = local.replace(f"{missing}=", f"X{missing}=")
            miss = subprocess.run(["bash", "-c", partial + activation_block()], env=scrubbed,
                                  text=True, capture_output=True, cwd=work)
            check(miss.returncode != 0 and f"{missing} must be set" in miss.stderr
                  and not calls.exists(), f"missing {missing} aborts before any oni call")

        port = 18000 + os.getpid() % 1000
        server = subprocess.Popen(
            [args.oni, "serve", "--port", str(port)], env={**os.environ, "ONIGIRI_HOME": str(home)},
            cwd=work, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            body = ""
            for _ in range(50):
                try:
                    body = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1).read().decode()
                    break
                except OSError:
                    time.sleep(0.2)
            check("SEED" in body or "Seed" in body, "serve renders the migrated store")
        finally:
            server.terminate()
            server.wait(timeout=10)
        print("ALL CHECKS PASSED")
        return 0
    finally:
        if args.keep:
            print(f"kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
