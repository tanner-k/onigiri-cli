"""SQLite connection and schema management.

The database is the single source of truth. Every derived artifact —
markdown export, .ics, the FTS index — must be rebuildable from it.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

SCHEMA_PATH: Path = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 4

MIN_SQLITE = (3, 37)  # STRICT tables


def _check_sqlite_version() -> None:
    parts = tuple(int(p) for p in sqlite3.sqlite_version.split("."))
    if parts < MIN_SQLITE:
        raise RuntimeError(
            f"onigiri needs SQLite >= {'.'.join(map(str, MIN_SQLITE))} for STRICT tables; "
            f"this Python is linked against {sqlite3.sqlite_version}"
        )


def connect(
    path: Path | str, *, read_only: bool = False, check_same_thread: bool = True,
) -> sqlite3.Connection:
    """Open the database with the pragmas Onigiri depends on.

    Args:
        path: Database file path.
        read_only: Open read-only. Used for anything executing user-authored SQL.
        check_same_thread: Disable only when a request's sequential work can move
            between worker threads. The connection must not be shared by requests.

    Returns:
        A connection with ``row_factory`` set to :class:`sqlite3.Row`.
    """
    _check_sqlite_version()
    path = Path(path)
    if read_only:
        conn = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True,
                               check_same_thread=check_same_thread)
    else:
        conn = sqlite3.connect(path, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    # foreign_keys defaults OFF and is per-connection; the cascade guarantee
    # silently does not exist without this.
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if not read_only:
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _has_schema(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        " LIMIT 1"
    ).fetchone() is not None


def validate_schema_version(conn: sqlite3.Connection) -> None:
    """Reject a store that a read-only caller cannot safely interpret."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"database schema version {version} is newer than supported version "
                f"{SCHEMA_VERSION}"
            )
        raise RuntimeError(
            f"database schema version {version} needs migration to {SCHEMA_VERSION}"
        )


def _backup_snapshot(conn: sqlite3.Connection) -> dict[str, list[Any]]:
    """The authoritative rows whose committed identity proves a restore."""
    item_columns = {row[1] for row in conn.execute("PRAGMA table_info(item)")}
    return {
        "keys": [row[0] for row in conn.execute("SELECT key FROM item ORDER BY key")],
        "links": [tuple(row) for row in conn.execute(
            "SELECT src_type,src_id,dst_type,dst_id,predicate FROM link ORDER BY id"
        )],
        "evidence": [tuple(row) for row in conn.execute(
            "SELECT key,last_check FROM item WHERE last_check IS NOT NULL ORDER BY key"
        )] if "last_check" in item_columns else [],
        "events": [tuple(row) for row in conn.execute("SELECT * FROM event ORDER BY id")],
    }


def backup(source: Path | str, destination: Path | str) -> dict[str, object]:
    """Copy ``source`` with SQLite's backup API and validate the new restore.

    The source is opened read-only and never initialized or migrated, so this
    also works for a supported pre-upgrade store.  ``destination`` must not
    exist: a backup never replaces a store selected by the caller.
    """
    source_path = Path(source)
    destination_path = Path(destination)
    if not source_path.is_file():
        raise ValueError(f"source database does not exist: {source_path}")
    try:
        with destination_path.open("xb"):
            pass
    except FileExistsError as exc:
        raise ValueError(f"backup destination already exists: {destination_path}") from exc
    except OSError as exc:
        raise ValueError(f"cannot create backup destination {destination_path}: {exc}") from exc

    source_conn: sqlite3.Connection | None = None
    destination_conn: sqlite3.Connection | None = None
    try:
        source_conn = connect(source_path, read_only=True)
        source_conn.execute("BEGIN")
        snapshot = _backup_snapshot(source_conn)
        destination_conn = sqlite3.connect(destination_path)
        source_conn.backup(destination_conn)
        destination_conn.close()
        destination_conn = None

        restored = connect(destination_path, read_only=True)
        try:
            integrity = [row[0] for row in restored.execute("PRAGMA integrity_check")]
            if integrity != ["ok"]:
                raise ValueError("backup validation failed: integrity_check did not return ok")
            if _backup_snapshot(restored) != snapshot:
                raise ValueError("backup validation failed: restored rows differ from source snapshot")
        finally:
            restored.close()
    except sqlite3.Error as exc:
        raise ValueError(f"backup failed: {exc}") from exc
    finally:
        if destination_conn is not None:
            destination_conn.close()
        if source_conn is not None:
            source_conn.close()

    return {
        "source": str(source_path),
        "destination": str(destination_path),
        **{name: len(rows) for name, rows in snapshot.items()},
    }


def _user_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _database_path(conn: sqlite3.Connection) -> Path | None:
    """Return the main on-disk store, or None for an in-memory database."""
    filename = next(
        row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main"
    )
    return Path(filename).resolve() if filename else None


@contextmanager
def _migration_lock(path: Path):
    """Serialize migration in a separate SQLite file, leaving the store readable."""
    lock_path = path.with_name(path.name + ".migration.lock")
    lock = sqlite3.connect(lock_path, timeout=30)
    try:
        lock.execute("BEGIN IMMEDIATE")
        yield
    finally:
        lock.rollback()
        lock.close()


def _backup_before_migration(path: Path, version: int) -> None:
    destination = path.with_name(
        f"{path.name}.pre-migration-v{version}-{uuid4().hex}.bak"
    )
    try:
        backup(path, destination)
        restored = connect(destination, read_only=True)
        try:
            if _user_version(restored) != version:
                raise RuntimeError(
                    "backup validation failed: schema version changed during backup"
                )
        finally:
            restored.close()
    except Exception:
        # A failed backup must never be mistaken for a restorable one.
        destination.unlink(missing_ok=True)
        raise


def _begin_at(conn: sqlite3.Connection, expected: int, *, locked: bool = False) -> bool:
    """Take or reuse the write lock, then confirm the expected version.

    Returns False when another opener already moved the store past ``expected``.
    A lock acquired here is released; a caller-owned lock remains held.
    """
    if not locked:
        conn.execute("BEGIN IMMEDIATE")
    if _user_version(conn) != expected:
        if not locked:
            conn.rollback()
        return False
    return True


def _migrate_v0_to_v1(conn: sqlite3.Connection, *, locked: bool = False) -> None:
    if not _begin_at(conn, 0, locked=locked):
        return
    try:
        from onigiri import keys

        conn.execute(
            """INSERT INTO event (ts, item_key, note_slug, field, old, new, actor)
            SELECT ?, key, NULL, 'deleted', NULL, 'parentless task removed',
                   'agent:onigiri-migration'
            FROM item
            WHERE kind = 'task' AND parent_id IS NULL""",
            (keys.now(),),
        )
        conn.execute("DELETE FROM item WHERE kind = 'task' AND parent_id IS NULL")
        conn.execute("ALTER TABLE note DROP COLUMN triaged_at")
        conn.execute("ALTER TABLE goal DROP COLUMN triaged_at")
        conn.execute("ALTER TABLE goal ADD COLUMN accountability TEXT")
        conn.execute("ALTER TABLE goal ADD COLUMN checkin_cadence TEXT")
        conn.execute("DROP INDEX IF EXISTS event_ts")
        conn.execute("DROP INDEX IF EXISTS event_item")
        conn.execute("ALTER TABLE event RENAME TO event_v0")
        conn.execute(
            """CREATE TABLE event (
              id        INTEGER PRIMARY KEY,
              ts        TEXT NOT NULL,
              item_key  TEXT,
              note_slug TEXT,
              goal_slug TEXT,
              field     TEXT NOT NULL,
              old       TEXT,
              new       TEXT,
              actor     TEXT NOT NULL,
              CHECK (
                   (item_key IS NOT NULL AND note_slug IS NULL     AND goal_slug IS NULL)
                OR (item_key IS NULL     AND note_slug IS NOT NULL AND goal_slug IS NULL)
                OR (item_key IS NULL     AND note_slug IS NULL     AND goal_slug IS NOT NULL)
              )
            ) STRICT"""
        )
        conn.execute(
            """WITH classified AS (
              SELECT e.*,
                     e.note_slug IS NOT NULL
                     AND EXISTS (SELECT 1 FROM goal g WHERE g.slug = e.note_slug)
                     AND (
                       NOT EXISTS (SELECT 1 FROM note n WHERE n.slug = e.note_slug)
                       OR (e.field = 'created' AND e.new = 'goal')
                       OR e.field IN (
                         'measure', 'target', 'status', 'accountability', 'checkin_cadence'
                       )
                     ) AS is_goal
              FROM event_v0 e
            )
            INSERT INTO event
              (id, ts, item_key, note_slug, goal_slug, field, old, new, actor)
            SELECT id, ts, item_key,
                   CASE WHEN is_goal THEN NULL ELSE note_slug END,
                   CASE WHEN is_goal THEN note_slug ELSE NULL END,
                   field, old, new, actor
            FROM classified"""
        )
        conn.execute("DROP TABLE event_v0")
        conn.execute("CREATE INDEX event_ts ON event(ts)")
        conn.execute("CREATE INDEX event_item ON event(item_key, ts)")
        conn.execute("CREATE INDEX event_note ON event(note_slug, ts)")
        conn.execute("CREATE INDEX event_goal ON event(goal_slug, ts)")
        conn.execute("DROP TRIGGER item_hierarchy_ins")
        conn.execute("DROP TRIGGER item_hierarchy_upd")
        conn.execute(
            """CREATE TRIGGER item_hierarchy_ins BEFORE INSERT ON item
            BEGIN
              SELECT RAISE(ABORT, 'invalid parent for kind')
              WHERE NOT COALESCE((
                   (NEW.kind = 'project' AND NEW.parent_id IS NULL)
                OR (NEW.kind = 'epic' AND
                    (SELECT kind FROM item WHERE id = NEW.parent_id) = 'project')
                OR (NEW.kind = 'story' AND
                    (SELECT kind FROM item WHERE id = NEW.parent_id) = 'epic')
                OR (NEW.kind = 'task' AND
                    (SELECT kind FROM item WHERE id = NEW.parent_id) = 'story')
              ), 0);
            END"""
        )
        conn.execute(
            """CREATE TRIGGER item_hierarchy_upd
            BEFORE UPDATE OF parent_id, kind ON item
            BEGIN
              SELECT RAISE(ABORT, 'invalid parent for kind')
              WHERE NOT COALESCE((
                   (NEW.kind = 'project' AND NEW.parent_id IS NULL)
                OR (NEW.kind = 'epic' AND
                    (SELECT kind FROM item WHERE id = NEW.parent_id) = 'project')
                OR (NEW.kind = 'story' AND
                    (SELECT kind FROM item WHERE id = NEW.parent_id) = 'epic')
                OR (NEW.kind = 'task' AND
                    (SELECT kind FROM item WHERE id = NEW.parent_id) = 'story')
              ), 0);
            END"""
        )
        conn.execute("PRAGMA user_version = 1")
        if not locked:
            conn.commit()
    except Exception:
        if not locked:
            conn.rollback()
        raise


def _migrate_v1_to_v2(conn: sqlite3.Connection, *, locked: bool = False) -> None:
    """Add optimistic revision and private claim generation fields."""
    if not _begin_at(conn, 1, locked=locked):
        return
    try:
        conn.execute("ALTER TABLE item ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
        conn.execute("ALTER TABLE item ADD COLUMN claim_owner TEXT")
        conn.execute("ALTER TABLE item ADD COLUMN claim_session TEXT")
        conn.execute("ALTER TABLE item ADD COLUMN claim_token TEXT")
        conn.execute("ALTER TABLE item ADD COLUMN claim_expires_at TEXT")
        conn.execute("PRAGMA user_version = 2")
        if not locked:
            conn.commit()
    except Exception:
        if not locked:
            conn.rollback()
        raise


def _migrate_v2_to_v3(conn: sqlite3.Connection, *, locked: bool = False) -> None:
    """Add nullable structured check evidence without rewriting history."""
    if not _begin_at(conn, 2, locked=locked):
        return
    try:
        conn.execute("ALTER TABLE item ADD COLUMN last_check TEXT")
        conn.execute("PRAGMA user_version = 3")
        if not locked:
            conn.commit()
    except Exception:
        if not locked:
            conn.rollback()
        raise


def _migrate_v3_to_v4(conn: sqlite3.Connection, *, locked: bool = False) -> None:
    """Allow shell terminals while retaining agent IDs and launch ordering."""
    if not _begin_at(conn, 3, locked=locked):
        return
    try:
        has_sessions = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_session'"
        ).fetchone() is not None
        if has_sessions:
            conn.execute("ALTER TABLE agent_session RENAME TO agent_session_v3")
            conn.execute("DROP INDEX IF EXISTS agent_session_scope")
        _schema_in_transaction(conn)
        if has_sessions:
            columns = "id,item_key,provider,cwd,native_id,status,task_key,tasks,created_at,updated_at,exit_code,error"
            conn.execute(
                f"INSERT INTO agent_session (rowid,{columns}) "
                f"SELECT rowid,{columns} FROM agent_session_v3"
            )
            conn.execute("DROP TABLE agent_session_v3")
        conn.execute("PRAGMA user_version = 4")
        if not locked:
            conn.commit()
    except Exception:
        if not locked:
            conn.rollback()
        raise


def _schema_in_transaction(conn: sqlite3.Connection) -> None:
    """Run the idempotent schema DDL without executescript's implicit commit."""
    statement = ""
    for line in SCHEMA_PATH.read_text(encoding="utf-8").splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            sql = statement.strip()
            # connect() already set WAL; journal_mode cannot change in a transaction.
            if not sql.upper().startswith("PRAGMA JOURNAL_MODE"):
                conn.execute(sql)
            statement = ""
    if statement.strip():
        raise ValueError("incomplete schema statement")


def init_schema(conn: sqlite3.Connection) -> None:
    """Initialize or migrate the database to the current schema version."""
    version = _user_version(conn)
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema version {version} is newer than supported version "
            f"{SCHEMA_VERSION}"
        )
    if version < SCHEMA_VERSION and (version != 0 or _has_schema(conn)):
        path = _database_path(conn)
        if path is not None:
            with _migration_lock(path):
                # This reserves the source for the entire backup and migration,
                # while backup() reads its last committed state on another handle.
                conn.execute("BEGIN IMMEDIATE")
                try:
                    version = _user_version(conn)
                    if version > SCHEMA_VERSION:
                        raise RuntimeError(
                            f"database schema version {version} is newer than supported version "
                            f"{SCHEMA_VERSION}"
                        )
                    if version < SCHEMA_VERSION and (version != 0 or _has_schema(conn)):
                        _backup_before_migration(path, version)
                    _finish_schema(conn, version, locked=True)
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
            return
    _finish_schema(conn, version)


def _finish_schema(conn: sqlite3.Connection, version: int, *, locked: bool = False) -> None:
    """Run the existing transactional migration sequence."""
    if version == 0 and _has_schema(conn):
        _migrate_v0_to_v1(conn, locked=locked)
        version = _user_version(conn)
    if version == 0:
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        try:
            conn.executescript(
                f"BEGIN IMMEDIATE;\n{schema}\n"
                f"PRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;"
            )
        except Exception:
            conn.rollback()
            raise
        return
    if version == 1:
        _migrate_v1_to_v2(conn, locked=locked)
        version = _user_version(conn)
    if version == 2:
        _migrate_v2_to_v3(conn, locked=locked)
        version = _user_version(conn)
    if version == 3:
        _migrate_v3_to_v4(conn, locked=locked)
    if locked:
        _schema_in_transaction(conn)
    else:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.commit()
    ensure_recall_trigger(conn, locked=locked)


#: Added to ``recall_log`` after slice 1 shipped; must match schema.sql.
RECALL_TRIGGER_COLUMN = "trigger TEXT CHECK (trigger IN ('session-start','first-prompt'))"


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column for row in conn.execute(f"PRAGMA table_info({table})"))


def ensure_recall_trigger(conn: sqlite3.Connection, *, locked: bool = False) -> None:
    """Give a store created before it the nullable ``recall_log.trigger`` column.

    Additive and transactional, so no version bump and no pre-migration backup:
    an older binary still inserts with its explicit column list. The check runs
    again under the write lock, so concurrent openers add it exactly once.

    Args:
        locked: The caller already holds the write transaction.
    """
    if _has_column(conn, "recall_log", "trigger"):
        return
    if not locked:
        conn.execute("BEGIN IMMEDIATE")
    try:
        if not _has_column(conn, "recall_log", "trigger"):
            conn.execute(f"ALTER TABLE recall_log ADD COLUMN {RECALL_TRIGGER_COLUMN}")
        if not locked:
            conn.commit()
    except Exception:
        if not locked:
            conn.rollback()
        raise
