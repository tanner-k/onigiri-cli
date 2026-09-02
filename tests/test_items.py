import sqlite3

import pytest

from onigiri import items

NOW = "2026-08-03T12:00:00"


def _project(conn: sqlite3.Connection) -> str:
    return items.create_item(
        conn, kind="project", title="Auth", project_slug="AUTH", at=NOW
    ).key


def test_create_project_uses_the_slug_as_key(conn: sqlite3.Connection) -> None:
    it = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW)
    assert (it.key, it.path, it.parent_id, it.status) == ("AUTH", "AUTH", None, "backlog")


def test_create_project_derives_slug_from_title(conn: sqlite3.Connection) -> None:
    it = items.create_item(conn, kind="project", title="Billing System", at=NOW)
    assert it.key == "BILLING-SYSTEM"


def test_create_child_allocates_numbered_key_and_path(conn: sqlite3.Connection) -> None:
    p = _project(conn)
    e = items.create_item(conn, kind="epic", title="v1.0", parent_key=p, at=NOW)
    assert (e.key, e.path) == ("AUTH-1", "AUTH/AUTH-1")
    s = items.create_item(conn, kind="story", title="Login", parent_key=e.key, at=NOW)
    assert (s.key, s.path) == ("AUTH-2", "AUTH/AUTH-1/AUTH-2")


def test_create_writes_a_created_event(conn: sqlite3.Connection) -> None:
    it = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW)
    row = conn.execute("SELECT * FROM event WHERE item_key = ?", (it.key,)).fetchone()
    assert (row["field"], row["new"], row["actor"]) == ("created", "project", "human")


def test_create_records_the_agent_actor(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH",
                      actor="agent:claude", at=NOW)
    assert conn.execute("SELECT actor FROM event").fetchone()[0] == "agent:claude"


def test_create_rejects_a_task_without_a_story_parent(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="task requires a story parent"):
        items.create_item(conn, kind="task", title="Buy milk", at=NOW)


def test_create_rejects_bad_parent_kind(conn: sqlite3.Connection) -> None:
    p = _project(conn)
    with pytest.raises(sqlite3.IntegrityError):
        items.create_item(conn, kind="story", title="Nope", parent_key=p, at=NOW)


def test_create_rejects_unknown_parent(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        items.create_item(conn, kind="epic", title="x", parent_key="NOPE", at=NOW)


def test_create_rejects_unknown_kind(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="kind"):
        items.create_item(conn, kind="saga", title="x", project_slug="AUTH", at=NOW)


def test_get_item_returns_none_when_missing(conn: sqlite3.Connection) -> None:
    assert items.get_item(conn, "NOPE-1") is None


def test_require_item_raises_when_missing(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        items.require_item(conn, "NOPE-1")


def test_children_are_ordered_by_position_then_key(conn: sqlite3.Connection) -> None:
    p = _project(conn)
    a = items.create_item(conn, kind="epic", title="a", parent_key=p, at=NOW)
    b = items.create_item(conn, kind="epic", title="b", parent_key=p, at=NOW)
    assert [c.key for c in items.children(conn, p)] == [a.key, b.key]
