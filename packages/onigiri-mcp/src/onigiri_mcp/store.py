import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from onigiri import db


class StoreUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("The Onigiri store is unavailable or incompatible. Check the service store path and schema.")


@contextmanager
def connection(path: Path, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    conn = None
    try:
        if write:
            # The core's writable connector permits creating a missing database.
            conn = sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
        else:
            conn = db.connect(path, read_only=True)

        try:
            db.validate_schema_version(conn)
        except RuntimeError:
            raise StoreUnavailable() from None
        if write:
            conn.execute("PRAGMA journal_mode = WAL")
        yield conn
    except BaseException:
        if conn is not None and conn.in_transaction:
            conn.rollback()
        raise
    finally:
        if conn is not None:
            conn.close()


def resolve_store(path: Path) -> Path:
    try:
        resolved = path.resolve(strict=True)
        if not resolved.is_file():
            raise StoreUnavailable()
        with connection(resolved):
            pass
    except (OSError, sqlite3.Error):
        raise StoreUnavailable() from None
    return resolved
