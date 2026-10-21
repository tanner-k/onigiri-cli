import sqlite3

import pytest

from onigiri import items

NOW = "2026-08-03T12:00:00"
LATER = "2026-08-04T09:00:00"


def _chain(conn: sqlite3.Connection) -> tuple[str, str, str, str]:
    p = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW).key
    e = items.create_item(conn, kind="epic", title="v1", parent_key=p, at=NOW).key
    s = items.create_item(conn, kind="story", title="Login", parent_key=e, at=NOW).key
    t = items.create_item(conn, kind="task", title="Write test", parent_key=s, at=NOW).key
    return p, e, s, t


def test_update_changes_the_field(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    out = items.update_item(conn, t, expected_revision=items.require_item(conn, t).revision, status="working", at=LATER)
    assert out.status == "working"
    assert out.updated_at == LATER


def test_update_writes_one_event_per_changed_field(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    items.update_item(conn, t, expected_revision=items.require_item(conn, t).revision, status="working", priority=5, at=LATER)
    rows = conn.execute(
        "SELECT field, old, new FROM event WHERE item_key = ? AND field NOT IN ('created', 'revision')"
        " ORDER BY field", (t,)
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        ("priority", "0", "5"),
        ("status", "backlog", "working"),
    ]


def test_update_ignores_unchanged_values(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    items.update_item(conn, t, expected_revision=items.require_item(conn, t).revision, status="backlog", at=LATER)
    n = conn.execute(
        "SELECT count(*) FROM event WHERE item_key = ? AND field = 'status'", (t,)
    ).fetchone()[0]
    assert n == 0


def test_status_done_stamps_done_at_once(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    items.update_item(conn, t, expected_revision=items.require_item(conn, t).revision, test_status="green", at=LATER)  # the Done gate
    first = items.update_item(conn, t, expected_revision=items.require_item(conn, t).revision, status="done", force=True, reason="timestamp fixture", at=LATER)
    assert first.done_at == LATER
    reopened = items.update_item(conn, t, expected_revision=items.require_item(conn, t).revision, status="working", at="2026-08-05T00:00:00")
    assert reopened.done_at is None


def test_update_rejects_unknown_field(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    with pytest.raises(TypeError):
        items.update_item(conn, t, expected_revision=items.require_item(conn, t).revision, colour="red", at=LATER)  # type: ignore[call-arg]


def test_update_rejects_invalid_status(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    with pytest.raises(sqlite3.IntegrityError):
        items.update_item(conn, t, expected_revision=items.require_item(conn, t).revision, status="nope", at=LATER)


def test_move_rewrites_the_whole_subtree_path(conn: sqlite3.Connection) -> None:
    p, e, s, t = _chain(conn)
    e2 = items.create_item(conn, kind="epic", title="v2", parent_key=p, at=NOW).key
    items.move_item(conn, s, e2, expected_revision=items.require_item(conn, s).revision, at=LATER)
    assert items.require_item(conn, s).path == f"AUTH/{e2}/{s}"
    assert items.require_item(conn, t).path == f"AUTH/{e2}/{s}/{t}"


def test_move_leaves_other_subtrees_alone(conn: sqlite3.Connection) -> None:
    p, e, s, t = _chain(conn)
    other = items.create_item(conn, kind="story", title="Logout", parent_key=e, at=NOW).key
    e2 = items.create_item(conn, kind="epic", title="v2", parent_key=p, at=NOW).key
    items.move_item(conn, s, e2, expected_revision=items.require_item(conn, s).revision, at=LATER)
    assert items.require_item(conn, other).path == f"AUTH/{e}/{other}"


def test_move_keeps_the_key_immutable(conn: sqlite3.Connection) -> None:
    p, _, s, _ = _chain(conn)
    e2 = items.create_item(conn, kind="epic", title="v2", parent_key=p, at=NOW).key
    assert items.move_item(conn, s, e2, expected_revision=items.require_item(conn, s).revision, at=LATER).key == s


def test_move_writes_a_moved_event(conn: sqlite3.Connection) -> None:
    p, e, s, _ = _chain(conn)
    e2 = items.create_item(conn, kind="epic", title="v2", parent_key=p, at=NOW).key
    items.move_item(conn, s, e2, expected_revision=items.require_item(conn, s).revision, at=LATER)
    row = conn.execute(
        "SELECT old, new FROM event WHERE item_key = ? AND field = 'moved'", (s,)
    ).fetchone()
    assert (row["old"], row["new"]) == (f"AUTH/{e}/{s}", f"AUTH/{e2}/{s}")


def test_move_rejects_an_invalid_new_parent(conn: sqlite3.Connection) -> None:
    p, _, s, _ = _chain(conn)
    with pytest.raises(sqlite3.IntegrityError):
        items.move_item(conn, s, p, expected_revision=items.require_item(conn, s).revision, at=LATER)


def test_move_to_none_rejects_a_task_without_changing_it(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    before = items.require_item(conn, t)
    event_count = conn.execute("SELECT COUNT(*) FROM event").fetchone()[0]

    with pytest.raises(ValueError, match="task requires a story parent"):
        items.move_item(conn, t, None, expected_revision=items.require_item(conn, t).revision, at=LATER)

    assert items.require_item(conn, t) == before
    assert conn.execute("SELECT COUNT(*) FROM event").fetchone()[0] == event_count


def test_move_rejects_making_an_item_its_own_ancestor(conn: sqlite3.Connection) -> None:
    _, e, s, _ = _chain(conn)
    with pytest.raises(ValueError, match="descendant"):
        items.move_item(conn, e, s, expected_revision=items.require_item(conn, e).revision, at=LATER)
