"""SQLite connection and schema management.

The database is the single source of truth. Every derived artifact —
markdown export, .ics, the FTS index — must be rebuildable from it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_PATH: Path = Path(__file__).with_name("schema.sql")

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
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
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


def init_schema(conn: sqlite3.Connection) -> None:
    """Apply the schema. Idempotent — every statement is CREATE ... IF NOT EXISTS."""
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()
