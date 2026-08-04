import sqlite3

import onigiri


def test_package_imports() -> None:
    assert onigiri.__version__ == "0.1.0"


def test_sqlite_is_new_enough() -> None:
    parts = tuple(int(p) for p in sqlite3.sqlite_version.split("."))
    assert parts >= (3, 37), f"STRICT tables need SQLite 3.37+, got {sqlite3.sqlite_version}"


def test_fts5_is_available() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE VIRTUAL TABLE t USING fts5(a)")
    conn.close()
