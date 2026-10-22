"""Notes and goals — documents and outcomes.

Kept out of ``item`` because neither has a status column that means the same
thing, a test, or a position on a board, and because the hierarchy trigger would
need a special case for each.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from onigiri import events, keys
from onigiri.models import Goal, Note

GOAL_STATUSES: tuple[str, ...] = ("active", "met", "missed", "abandoned")


class _Missing:
    pass


_MISSING = _Missing()


def _nullable_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def get_note(conn: sqlite3.Connection, slug: str) -> Note | None:
    row = conn.execute("SELECT * FROM note WHERE slug = ?", (slug,)).fetchone()
    return Note.from_row(row) if row else None


def get_goal(conn: sqlite3.Connection, slug: str) -> Goal | None:
    row = conn.execute("SELECT * FROM goal WHERE slug = ?", (slug,)).fetchone()
    return Goal.from_row(row) if row else None


def insert_note(
    conn: sqlite3.Connection,
    *,
    title: str,
    body: str = "",
    kind: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Note:
    """Insert a note and its ``created`` event without committing.

    For callers that must land the note in a larger transaction; everyone else
    wants :func:`create_note`.
    """
    ts = at or keys.now()
    slug = keys.unique_slug(conn, "note", title)
    conn.execute(
        "INSERT INTO note (slug,title,body,kind,created_at,updated_at) VALUES (?,?,?,?,?,?)",
        (slug, title, body, kind, ts, ts),
    )
    events.record(conn, field="created", new=kind or "note", note_slug=slug,
                  actor=actor, at=ts)
    note = get_note(conn, slug)
    assert note is not None
    return note


def create_note(
    conn: sqlite3.Connection,
    *,
    title: str,
    body: str = "",
    kind: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Note:
    """Create a note. ``kind`` is free-form: idea, spec, decision, reference, log."""
    note = insert_note(conn, title=title, body=body, kind=kind, actor=actor, at=at)
    conn.commit()
    return note


def create_goal(
    conn: sqlite3.Connection,
    *,
    title: str,
    body: str = "",
    measure: str | None = None,
    target: str | None = None,
    accountability: str | None = None,
    checkin_cadence: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Goal:
    """Create a goal — an outcome that work advances, not a unit of work."""
    ts = at or keys.now()
    slug = keys.unique_slug(conn, "goal", title)
    measure = _nullable_text(measure)
    target = _nullable_text(target)
    accountability = _nullable_text(accountability)
    checkin_cadence = _nullable_text(checkin_cadence)
    conn.execute(
        "INSERT INTO goal"
        " (slug,title,body,measure,target,accountability,checkin_cadence,created_at,updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (slug, title, body, measure, target, accountability, checkin_cadence, ts, ts),
    )
    events.record(conn, field="created", new="goal", goal_slug=slug, actor=actor, at=ts)
    conn.commit()
    goal = get_goal(conn, slug)
    assert goal is not None
    return goal


def _update(
    conn: sqlite3.Connection,
    table: str,
    slug: str,
    changes: dict[str, object | None],
    getter,
    actor: str,
    at: str | None,
    guard: Callable[[sqlite3.Connection, Note], None] | None = None,
) -> object:
    current = getter(conn, slug)
    if current is None:
        raise KeyError(f"no {table} with slug {slug!r}")
    ts = at or keys.now()
    real = {f: v for f, v in changes.items() if v != getattr(current, f)}
    if not real:
        return current
    if guard is not None:
        guard(conn, current)
    assignments = ", ".join(f"{f} = ?" for f in real)
    conn.execute(
        f"UPDATE {table} SET {assignments}, updated_at = ? WHERE slug = ?",
        [*real.values(), ts, slug],
    )
    address = {"note_slug": slug} if table == "note" else {"goal_slug": slug}
    for field, value in real.items():
        old = getattr(current, field)
        events.record(
            conn,
            field=field,
            old=None if old is None else str(old),
            new=None if value is None else str(value),
            actor=actor,
            at=ts,
            **address,
        )
    conn.commit()
    return getter(conn, slug)


def _guard_memory(conn: sqlite3.Connection, note: Note) -> None:
    """Protect the memory on ``note``, if it has one, from an edit that is about to land.

    A ``current`` memory refuses the edit. Any other state takes it, but its revision is
    bumped in the same write, so a reviewer who read the old text is refused as stale.
    The bump is conditional on the memory still not being ``current`` and takes the write
    lock before the note's own UPDATE, so an accept that lands after the read is caught.

    Queries ``memory`` directly because ``memory`` imports this module. Only called
    once a field would really change, and a store that predates the table has no
    memories to protect.

    Raises:
        ValueError: ``note`` is the note of a ``current`` memory.
    """
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'memory'"
    ).fetchone():
        return
    row = conn.execute("SELECT state FROM memory WHERE note_id = ?", (note.id,)).fetchone()
    if row is None:
        return
    refusal = ValueError(
        f"{note.slug} is a current {note.kind}; correct it with "
        f"`oni memory replace {note.slug}` or propose a new one"
    )
    if row["state"] == "current":
        raise refusal
    bumped = conn.execute(
        "UPDATE memory SET revision = revision + 1 WHERE note_id = ? AND state != 'current'",
        (note.id,),
    )
    if bumped.rowcount != 1:
        conn.rollback()  # the no-op UPDATE opened a transaction and holds the write lock
        raise refusal


def update_note(
    conn: sqlite3.Connection,
    slug: str,
    *,
    title: str | None = None,
    body: str | None = None,
    kind: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Note:
    """Update a note, writing one event per changed field.

    A real change to the note of a proposed, rejected, or superseded memory bumps that
    memory's revision, so a stale ``--expected-revision`` is refused.

    Raises:
        KeyError: no note has this slug.
        ValueError: the note is a ``current`` decision memory and the update would
            change its title, body, or kind. Use ``memory.replace`` instead.
    """
    return _update(  # type: ignore[return-value]
        conn, "note", slug,
        {field: value for field, value in {
            "title": title, "body": body, "kind": kind
        }.items() if value is not None},
        get_note, actor, at, guard=_guard_memory,
    )


def update_goal(
    conn: sqlite3.Connection,
    slug: str,
    *,
    title: str | None = None,
    body: str | None = None,
    measure: str | None | _Missing = _MISSING,
    target: str | None | _Missing = _MISSING,
    status: str | None = None,
    accountability: str | None | _Missing = _MISSING,
    checkin_cadence: str | None | _Missing = _MISSING,
    actor: str = "human",
    at: str | None = None,
) -> Goal:
    """Update a goal, writing one event per changed field."""
    changes: dict[str, object | None] = {
        field: value
        for field, value in {"title": title, "body": body, "status": status}.items()
        if value is not None
    }
    nullable = {
        "measure": measure,
        "target": target,
        "accountability": accountability,
        "checkin_cadence": checkin_cadence,
    }
    changes.update(
        (field, _nullable_text(value))
        for field, value in nullable.items()
        if not isinstance(value, _Missing)
    )
    return _update(  # type: ignore[return-value]
        conn, "goal", slug,
        changes,
        get_goal, actor, at,
    )
