"""SQLite connection and schema management.

The database is the single source of truth. Every derived artifact —
markdown export, .ics, the FTS index — must be rebuildable from it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

SCHEMA_PATH: Path = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 3

MIN_SQLITE = (3, 37)  # STRICT tables


def _check_sqlite_version() -> None:
    parts = tuple(int(p) for p in sqlite3.sqlite_version.split("."))
    if parts < MIN_SQLITE:
        raise RuntimeError(
            f"onigiri needs SQLite >= {'.'.join(map(str, MIN_SQLITE))} for STRICT tables; "
            f"this Python is linked against {sqlite3.sqlite_version}"
        )


def connect(path: Path | str, *, read_only: bool = False) -> sqlite3.Connection:
    """Open the database with the pragmas Onigiri depends on.

    Args:
        path: Database file path.
        read_only: Open read-only. Used for anything executing user-authored SQL.

    Returns:
        A connection with ``row_factory`` set to :class:`sqlite3.Row`.
    """
    _check_sqlite_version()
    path = Path(path)
    if read_only:
        conn = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(path)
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


def _begin_at(conn: sqlite3.Connection, expected: int) -> bool:
    """Take the write lock, then confirm nobody migrated while we waited.

    Returns False (lock released) when another opener already moved the store
    past ``expected``; the caller must then re-read the version, not migrate.
    """
    conn.execute("BEGIN IMMEDIATE")
    if _user_version(conn) != expected:
        conn.rollback()
        return False
    return True


def _migrate_v0_to_v1(conn: sqlite3.Connection) -> None:
    if not _begin_at(conn, 0):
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
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _migrate_v1_to_v2(conn: sqlite3.Connection) -> None:
    """Add optimistic revision and private claim generation fields."""
    if not _begin_at(conn, 1):
        return
    try:
        conn.execute("ALTER TABLE item ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
        conn.execute("ALTER TABLE item ADD COLUMN claim_owner TEXT")
        conn.execute("ALTER TABLE item ADD COLUMN claim_session TEXT")
        conn.execute("ALTER TABLE item ADD COLUMN claim_token TEXT")
        conn.execute("ALTER TABLE item ADD COLUMN claim_expires_at TEXT")
        conn.execute("PRAGMA user_version = 2")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _migrate_v2_to_v3(conn: sqlite3.Connection) -> None:
    """Add nullable structured check evidence without rewriting history."""
    if not _begin_at(conn, 2):
        return
    try:
        conn.execute("ALTER TABLE item ADD COLUMN last_check TEXT")
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_schema(conn: sqlite3.Connection) -> None:
    """Initialize or migrate the database to the current schema version."""
    version = _user_version(conn)
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema version {version} is newer than supported version "
            f"{SCHEMA_VERSION}"
        )
    if version == 0 and _has_schema(conn):
        _migrate_v0_to_v1(conn)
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
        _migrate_v1_to_v2(conn)
        version = _user_version(conn)
    if version == 2:
        _migrate_v2_to_v3(conn)
        version = _user_version(conn)
        if version == SCHEMA_VERSION:
            return
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()
