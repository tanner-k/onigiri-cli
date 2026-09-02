import sqlite3

import pytest

from onigiri import events
from onigiri.models import Event

NOW = "2026-08-03T12:00:00"


def test_record_writes_one_row(conn: sqlite3.Connection) -> None:
    events.record(conn, field="status", old="backlog", new="working",
                  item_key="AUTH-1", at=NOW)
    rows = conn.execute("SELECT * FROM event").fetchall()
    assert len(rows) == 1
    e = Event.from_row(rows[0])
    assert (e.field, e.old, e.new, e.item_key, e.actor) == (
        "status", "backlog", "working", "AUTH-1", "human",
    )


def test_record_defaults_actor_to_human(conn: sqlite3.Connection) -> None:
    events.record(conn, field="created", new="task", item_key="AUTH-1", at=NOW)
    assert conn.execute("SELECT actor FROM event").fetchone()[0] == "human"


def test_record_accepts_agent_actor(conn: sqlite3.Connection) -> None:
    events.record(conn, field="created", new="task", item_key="AUTH-1",
                  actor="agent:claude", at=NOW)
    assert conn.execute("SELECT actor FROM event").fetchone()[0] == "agent:claude"


@pytest.mark.parametrize(
    ("item_key", "note_slug", "goal_slug"),
    [
        (None, None, None),
        ("AUTH-1", "note", None),
        ("AUTH-1", None, "goal"),
        (None, "note", "goal"),
        ("AUTH-1", "note", "goal"),
    ],
)
def test_record_requires_exactly_one_address(
    conn: sqlite3.Connection,
    item_key: str | None,
    note_slug: str | None,
    goal_slug: str | None,
) -> None:
    with pytest.raises(ValueError, match="exactly one"):
        events.record(
            conn,
            field="created",
            new="task",
            item_key=item_key,
            note_slug=note_slug,
            goal_slug=goal_slug,
            at=NOW,
        )


def test_record_does_not_commit(conn: sqlite3.Connection) -> None:
    """The caller owns the transaction, so a rollback must take the event with it."""
    events.record(conn, field="created", new="task", item_key="AUTH-1", at=NOW)
    conn.rollback()
    assert conn.execute("SELECT count(*) FROM event").fetchone()[0] == 0


def test_since_filters_and_orders(conn: sqlite3.Connection) -> None:
    events.record(conn, field="a", new="1", item_key="K", at="2026-08-01T00:00:00")
    events.record(conn, field="b", new="2", item_key="K", at="2026-08-03T00:00:00")
    events.record(conn, field="c", new="3", item_key="K", at="2026-08-02T00:00:00")
    got = [e.field for e in events.since(conn, "2026-08-02T00:00:00")]
    assert got == ["c", "b"]


def test_for_item_orders_newest_first_and_ignores_other_keys(
    conn: sqlite3.Connection,
) -> None:
    events.record(conn, field="a", new="1", item_key="K", at="2026-08-01T00:00:00")
    events.record(conn, field="b", new="2", item_key="K", at="2026-08-03T00:00:00")
    events.record(conn, field="c", new="3", item_key="OTHER", at="2026-08-02T00:00:00")
    got = [e.field for e in events.for_item(conn, "K")]
    assert got == ["b", "a"]


def test_for_item_respects_limit(conn: sqlite3.Connection) -> None:
    for i in range(3):
        events.record(conn, field=f"f{i}", new=str(i), item_key="K",
                       at=f"2026-08-0{i + 1}T00:00:00")
    got = [e.field for e in events.for_item(conn, "K", limit=2)]
    assert got == ["f2", "f1"]


def test_for_goal_orders_newest_first_respects_limit_and_ignores_other_goals(
    conn: sqlite3.Connection,
) -> None:
    events.record(conn, field="a", new="1", goal_slug="goal", at=NOW)
    events.record(conn, field="b", new="2", goal_slug="goal", at=NOW)
    events.record(
        conn, field="other", new="x", goal_slug="other", at="2026-08-05T00:00:00"
    )
    events.record(
        conn, field="c", new="3", goal_slug="goal", at="2026-08-04T00:00:00"
    )

    got = [event.field for event in events.for_goal(conn, "goal", limit=2)]

    assert got == ["c", "b"]
