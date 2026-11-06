"""``recall_log.trigger``: hook use, kept apart from the actor.

An additive, nullable column with no schema-version bump. New stores create it;
an existing v3 store gains it through a guarded ALTER TABLE.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

import pytest

from onigiri import cli, db, evaluation, items, recall

LEGACY_RECALL_LOG = """CREATE TABLE recall_log (
  id       INTEGER PRIMARY KEY,
  ts       TEXT NOT NULL,
  actor    TEXT NOT NULL,
  mode     TEXT NOT NULL CHECK (mode IN ('recall','expand')),
  project  TEXT,
  anchor   TEXT,
  query    TEXT,
  returned TEXT NOT NULL,
  chars    INTEGER NOT NULL
) STRICT"""

#: How a pre-trigger binary writes its log row: an explicit column list.
OLD_INSERT = (
    "INSERT INTO recall_log (ts, actor, mode, project, anchor, query, returned, chars)"
    " VALUES ('2026-10-01T00:00:00', 'human', 'recall', 'AUTH', NULL, 'old', '[]', 3)"
)


def _columns(conn: sqlite3.Connection) -> list[str]:
    return [row[1] for row in conn.execute("PRAGMA table_info(recall_log)")]


def _legacy_store(path: Path) -> None:
    """A v3 store from before the trigger column, holding one logged call."""
    conn = db.connect(path)
    db.init_schema(conn)
    conn.execute("DROP TABLE recall_log")
    conn.execute(LEGACY_RECALL_LOG)
    conn.execute(OLD_INSERT)
    conn.commit()
    conn.close()


def test_a_new_store_has_the_trigger_column(conn: sqlite3.Connection) -> None:
    assert _columns(conn)[-1] == "trigger"


def test_an_existing_v3_store_gains_trigger_without_a_bump_or_backup(tmp_path: Path) -> None:
    path = tmp_path / "onigiri.db"
    _legacy_store(path)
    conn = db.connect(path)
    try:
        db.init_schema(conn)
        db.init_schema(conn)  # idempotent

        assert _columns(conn).count("trigger") == 1
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        rows = conn.execute("SELECT query, trigger FROM recall_log").fetchall()
        assert [tuple(r) for r in rows] == [("old", None)]
    finally:
        conn.close()
    # Additive and transactional: no pre-migration backup is taken for it.
    assert list(tmp_path.glob("*.bak")) == []


def test_concurrent_openers_add_the_column_exactly_once(tmp_path: Path) -> None:
    path = tmp_path / "onigiri.db"
    _legacy_store(path)
    first = db.connect(path)
    errors: list[BaseException] = []

    def open_second() -> None:
        second = db.connect(path)  # a connection belongs to the thread that made it
        try:
            db.ensure_recall_trigger(second)
        except BaseException as exc:
            errors.append(exc)
        finally:
            second.close()

    try:
        first.execute("BEGIN IMMEDIATE")
        first.execute("ALTER TABLE recall_log ADD COLUMN trigger TEXT")
        racer = threading.Thread(target=open_second)
        racer.start()
        time.sleep(0.2)  # the second opener saw no column and now waits for the lock
        first.commit()
        racer.join(10)
        assert errors == []
        assert _columns(first).count("trigger") == 1
    finally:
        first.close()


def test_the_trigger_column_accepts_only_hook_values(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO recall_log (ts, actor, mode, returned, chars, trigger)"
            " VALUES ('t', 'human', 'recall', '[]', 0, 'agent:claude')"
        )


@pytest.mark.parametrize("trigger", ["session-start", "first-prompt"])
def test_log_call_records_the_trigger_and_keeps_the_actor(
    conn: sqlite3.Connection, trigger: str
) -> None:
    recall.log_call(conn, mode="recall", actor="agent:codex", project="AUTH", anchor=None,
                    query=None, returned=["AUTH-1"], chars=10, trigger=trigger)
    (entry,) = recall.read_log(conn)
    assert (entry.trigger, entry.actor) == (trigger, "agent:codex")


def test_log_call_rejects_an_unknown_trigger(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="trigger must be"):
        recall.log_call(conn, mode="recall", actor="human", project=None, anchor=None,
                        query=None, returned=[], chars=0, trigger="agent:claude")
    assert recall.read_log(conn) == []


def test_a_direct_recall_logs_a_null_trigger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    assert cli.main(["add", "--kind", "project", "--title", "Auth", "--slug", "AUTH"]) == 0
    assert cli.main(["recall", "auth", "--project", "AUTH", "--actor", "agent:x"]) == 0
    conn = db.connect(tmp_path / "onigiri.db")
    try:
        (entry,) = recall.read_log(conn)
    finally:
        conn.close()
    assert (entry.trigger, entry.actor) == (None, "agent:x")


# --- Readers on both sides of the column ------------------------------------


def test_read_log_reads_a_store_from_before_the_column(tmp_path: Path) -> None:
    path = tmp_path / "onigiri.db"
    _legacy_store(path)
    conn = db.connect(path, read_only=True)  # read-only callers never run init_schema
    try:
        (entry,) = recall.read_log(conn)
    finally:
        conn.close()
    assert (entry.query, entry.trigger) == ("old", None)


def test_a_pre_trigger_writer_still_inserts(conn: sqlite3.Connection) -> None:
    conn.execute(OLD_INSERT)
    assert conn.execute("SELECT trigger FROM recall_log").fetchone()[0] is None


def test_eval_candidates_still_read_the_log(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    recall.log_call(conn, mode="recall", actor="agent:claude", project="AUTH", anchor=None,
                    query="sessions", returned=["AUTH-1"], chars=5, trigger="first-prompt")
    (candidate,) = evaluation.candidates(conn)
    assert (candidate.project, candidate.query) == ("AUTH", "sessions")
