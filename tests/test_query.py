import sqlite3

from onigiri import docs, items, query

NOW = "2026-08-03T12:00:00"


def _tree(conn: sqlite3.Connection) -> dict[str, str]:
    p = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW).key
    e = items.create_item(conn, kind="epic", title="v1", parent_key=p, at=NOW).key
    s = items.create_item(conn, kind="story", title="Login", parent_key=e, at=NOW).key
    t1 = items.create_item(conn, kind="task", title="Test", parent_key=s, at=NOW).key
    t2 = items.create_item(conn, kind="task", title="Impl", parent_key=s, at=NOW).key
    return {"p": p, "e": e, "s": s, "t1": t1, "t2": t2}


def test_list_filters_by_kind(conn: sqlite3.Connection) -> None:
    _tree(conn)
    assert {i.kind for i in query.list_items(conn, kind="task")} == {"task"}


def test_list_filters_by_status(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["t1"], expected_revision=items.require_item(conn, k["t1"]).revision, status="working", at=NOW)
    assert [i.key for i in query.list_items(conn, status="working")] == [k["t1"]]


def test_list_scopes_by_under(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    keys_under = {i.key for i in query.list_items(conn, under=k["s"])}
    assert keys_under == {k["t1"], k["t2"]}


def test_list_filters_by_test_status(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["t1"], expected_revision=items.require_item(conn, k["t1"]).revision, test_status="red", at=NOW)
    assert [i.key for i in query.list_items(conn, test_status="red")] == [k["t1"]]


def test_tree_returns_depths(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    got = [(d, i.key) for d, i in query.tree(conn, k["p"])]
    assert got[0] == (0, k["p"])
    assert (1, k["e"]) in got and (3, k["t1"]) in got


def test_tree_respects_depth_limit(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    assert {d for d, _ in query.tree(conn, k["p"], depth=1)} == {0, 1}


def test_next_prefers_higher_priority(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["t2"], expected_revision=items.require_item(conn, k["t2"]).revision, priority=5, at=NOW)
    assert query.next_item(conn, kind="task").key == k["t2"]


def test_next_prefers_earlier_due_at_equal_priority(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["t2"], expected_revision=items.require_item(conn, k["t2"]).revision, due="2026-08-10", at=NOW)
    assert query.next_item(conn, kind="task").key == k["t2"]


def test_next_skips_done_and_dropped(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["t1"], expected_revision=items.require_item(conn, k["t1"]).revision, test_status="green", at=NOW)  # the Done gate
    items.update_item(conn, k["t1"], expected_revision=items.require_item(conn, k["t1"]).revision, status="done", force=True, reason="query fixture", at=NOW)
    items.update_item(conn, k["t2"], expected_revision=items.require_item(conn, k["t2"]).revision, status="dropped", at=NOW)
    assert query.next_item(conn, kind="task") is None


def test_next_skips_items_blocked_by_a_waiting_ancestor(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["e"], expected_revision=items.require_item(conn, k["e"]).revision, status="waiting", at=NOW)
    assert query.next_item(conn, kind="task") is None


def test_next_is_deterministic(conn: sqlite3.Connection) -> None:
    _tree(conn)
    assert query.next_item(conn).key == query.next_item(conn).key


def test_next_returns_none_when_empty(conn: sqlite3.Connection) -> None:
    assert query.next_item(conn) is None


def test_done_on_matches_only_that_days_closures(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    epic = items.create_item(conn, kind="epic", title="v1", parent_key="AUTH").key
    story = items.create_item(conn, kind="story", title="Login", parent_key=epic).key
    for title in ("Yesterday", "Today"):
        items.create_item(conn, kind="task", title=title, parent_key=story)
    items.update_item(conn, "AUTH-3", expected_revision=items.require_item(conn, "AUTH-3").revision, test_status="green")
    items.update_item(conn, "AUTH-3", expected_revision=items.require_item(conn, "AUTH-3").revision, status="done", force=True, reason="query fixture", at="2026-08-03T18:00:00")
    items.update_item(conn, "AUTH-4", expected_revision=items.require_item(conn, "AUTH-4").revision, test_status="green")
    items.update_item(conn, "AUTH-4", expected_revision=items.require_item(conn, "AUTH-4").revision, status="done", force=True, reason="query fixture", at="2026-08-04T09:00:00")

    got = query.list_items(conn, done_on="2026-08-04")

    assert [i.key for i in got] == ["AUTH-4"]


def test_done_on_ignores_items_that_were_never_closed(
    conn: sqlite3.Connection,
) -> None:
    _tree(conn)
    assert query.list_items(conn, done_on="2026-08-04") == []


def test_list_goals_filters_orders_and_limits(conn: sqlite3.Connection) -> None:
    older = docs.create_goal(conn, title="Zebra", at="2026-08-01T12:00:00")
    first = docs.create_goal(conn, title="Alpha", at="2026-08-03T12:00:00")
    second = docs.create_goal(conn, title="Beta", at="2026-08-03T12:00:00")
    docs.update_goal(conn, older.slug, status="met", at="2026-08-04T12:00:00")

    assert [goal.slug for goal in query.list_goals(conn)] == [
        older.slug,
        first.slug,
        second.slug,
    ]
    assert [goal.slug for goal in query.list_goals(conn, status="active", limit=1)] == [
        first.slug
    ]


def test_goal_count_is_not_capped(conn: sqlite3.Connection) -> None:
    for number in range(201):
        docs.create_goal(conn, title=f"Goal {number}", at=NOW)

    assert query.goal_count(conn, status="active") == 201
