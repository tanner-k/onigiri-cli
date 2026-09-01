import sqlite3

import pytest

from onigiri import db

NOW = "2026-08-03T12:00:00"


def _mk(conn: sqlite3.Connection, key: str, kind: str, parent_id: int | None) -> int:
    cur = conn.execute(
        "INSERT INTO item (key, kind, parent_id, path, title, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (key, kind, parent_id, key, key, NOW, NOW),
    )
    return int(cur.lastrowid)


def test_foreign_keys_are_on(conn: sqlite3.Connection) -> None:
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_journal_mode_is_wal(conn: sqlite3.Connection) -> None:
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_init_schema_is_idempotent(conn: sqlite3.Connection) -> None:
    db.init_schema(conn)  # must not raise


def test_strict_rejects_wrong_type(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO item (key, kind, path, title, priority, created_at, updated_at)"
            " VALUES ('A','project','A','A','not-an-int',?,?)",
            (NOW, NOW),
        )


@pytest.mark.parametrize(
    ("kind", "parent_kind"),
    [("epic", None), ("story", "project"), ("task", "epic"), ("epic", "story")],
)
def test_hierarchy_trigger_rejects_bad_parent(
    conn: sqlite3.Connection, kind: str, parent_kind: str | None
) -> None:
    parent_id = None
    if parent_kind is not None:
        chain = ["project", "epic", "story"]
        pid = None
        for i, k in enumerate(chain[: chain.index(parent_kind) + 1]):
            pid = _mk(conn, f"P{i}", k, pid)
        parent_id = pid
    with pytest.raises(sqlite3.IntegrityError):
        _mk(conn, "X", kind, parent_id)


def test_hierarchy_trigger_accepts_valid_chain(conn: sqlite3.Connection) -> None:
    p = _mk(conn, "AUTH", "project", None)
    e = _mk(conn, "AUTH-1", "epic", p)
    s = _mk(conn, "AUTH-2", "story", e)
    _mk(conn, "AUTH-3", "task", s)


def test_hierarchy_trigger_rejects_parentless_task(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        _mk(conn, "AUTH-9", "task", None)


def test_cascade_delete_removes_descendants(conn: sqlite3.Connection) -> None:
    p = _mk(conn, "AUTH", "project", None)
    e = _mk(conn, "AUTH-1", "epic", p)
    s = _mk(conn, "AUTH-2", "story", e)
    _mk(conn, "AUTH-3", "task", s)
    conn.execute("DELETE FROM item WHERE id = ?", (p,))
    assert conn.execute("SELECT count(*) FROM item").fetchone()[0] == 0


def test_link_rejects_unknown_predicate(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO link (src_type,src_id,dst_type,dst_id,predicate,created_at)"
            " VALUES ('item',1,'goal',1,'refs',?)",
            (NOW,),
        )


def test_deleting_item_garbage_collects_links(conn: sqlite3.Connection) -> None:
    a = _mk(conn, "AUTH", "project", None)
    conn.execute(
        "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('ship','Ship',?,?)",
        (NOW, NOW),
    )
    gid = conn.execute("SELECT id FROM goal").fetchone()[0]
    conn.execute(
        "INSERT INTO link (src_type,src_id,dst_type,dst_id,predicate,created_at)"
        " VALUES ('item',?,'goal',?,'advances',?)",
        (a, gid, NOW),
    )
    conn.execute("DELETE FROM item WHERE id = ?", (a,))
    assert conn.execute("SELECT count(*) FROM link").fetchone()[0] == 0


def test_read_only_connection_rejects_writes(tmp_path) -> None:
    path = tmp_path / "ro.db"
    c = db.connect(path)
    db.init_schema(c)
    c.close()
    ro = db.connect(path, read_only=True)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute(
            "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('x','x',?,?)",
            (NOW, NOW),
        )
    ro.close()
