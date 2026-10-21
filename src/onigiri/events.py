"""Append-only telemetry.

Never update a tracking column — append an event and derive. Cycle time,
throughput, time-in-red, and human-vs-agent attribution all come from this table.

``record`` deliberately does not commit: the caller owns the transaction so the
row and its event land together or not at all.
"""

from __future__ import annotations

import sqlite3

from onigiri import keys
from onigiri.models import Event


def record(
    conn: sqlite3.Connection,
    *,
    field: str,
    new: str | None,
    old: str | None = None,
    item_key: str | None = None,
    note_slug: str | None = None,
    goal_slug: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> None:
    """Append one event. Does not commit.

    Raises:
        ValueError: unless exactly one event address is given.
    """
    subjects = (item_key, note_slug, goal_slug)
    if sum(subject is not None for subject in subjects) != 1:
        raise ValueError(
            "record() needs exactly one of item_key, note_slug, or goal_slug"
        )
    conn.execute(
        "INSERT INTO event (ts, item_key, note_slug, goal_slug, field, old, new, actor)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (at or keys.now(), item_key, note_slug, goal_slug, field, old, new, actor),
    )


def since(conn: sqlite3.Connection, ts: str) -> list[Event]:
    """Events at or after ``ts``, oldest first."""
    rows = conn.execute(
        "SELECT * FROM event WHERE ts >= ? ORDER BY ts, id", (ts,)
    ).fetchall()
    return [Event.from_row(r) for r in rows]


def for_item(
    conn: sqlite3.Connection, key: str, *, limit: int | None = 200
) -> list[Event]:
    """One item's history, newest first.

    ``(item_key, ts)`` is already indexed, because this is the query the
    history view and the digest both want.
    """
    sql = "SELECT * FROM event WHERE item_key = ? ORDER BY ts DESC, id DESC"
    params: tuple[object, ...] = (key,)
    if limit is not None:
        sql += " LIMIT ?"
        params += (limit,)
    return [Event.from_row(r) for r in conn.execute(sql, params)]


def for_goal(
    conn: sqlite3.Connection, slug: str, *, limit: int = 200
) -> list[Event]:
    """One goal's history, newest first."""
    return [
        Event.from_row(row)
        for row in conn.execute(
            "SELECT * FROM event WHERE goal_slug = ? ORDER BY ts DESC, id DESC"
            " LIMIT ?",
            (slug, limit),
        )
    ]
