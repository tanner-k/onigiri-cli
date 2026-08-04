"""Notes and goals — documents and outcomes.

Kept out of ``item`` because neither has a status column that means the same
thing, a test, or a position on a board, and because the hierarchy trigger would
need a special case for each.
"""

from __future__ import annotations

import sqlite3

from onigiri import events, keys
from onigiri.models import Goal, Note

TRIAGE_TABLES = frozenset({"note", "goal"})


def get_note(conn: sqlite3.Connection, slug: str) -> Note | None:
    row = conn.execute("SELECT * FROM note WHERE slug = ?", (slug,)).fetchone()
    return Note.from_row(row) if row else None


def get_goal(conn: sqlite3.Connection, slug: str) -> Goal | None:
    row = conn.execute("SELECT * FROM goal WHERE slug = ?", (slug,)).fetchone()
    return Goal.from_row(row) if row else None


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
    ts = at or keys.now()
    slug = keys.unique_slug(conn, "note", title)
    conn.execute(
        "INSERT INTO note (slug,title,body,kind,created_at,updated_at) VALUES (?,?,?,?,?,?)",
        (slug, title, body, kind, ts, ts),
    )
    events.record(conn, field="created", new=kind or "note", note_slug=slug,
                  actor=actor, at=ts)
    conn.commit()
    note = get_note(conn, slug)
    assert note is not None
    return note


def create_goal(
    conn: sqlite3.Connection,
    *,
    title: str,
    body: str = "",
    measure: str | None = None,
    target: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Goal:
    """Create a goal — an outcome that work advances, not a unit of work."""
    ts = at or keys.now()
    slug = keys.unique_slug(conn, "goal", title)
    conn.execute(
        "INSERT INTO goal (slug,title,body,measure,target,created_at,updated_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (slug, title, body, measure, target, ts, ts),
    )
    events.record(conn, field="created", new="goal", note_slug=slug, actor=actor, at=ts)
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
) -> object:
    current = getter(conn, slug)
    if current is None:
        raise KeyError(f"no {table} with slug {slug!r}")
    ts = at or keys.now()
    real = {f: v for f, v in changes.items() if v is not None and v != getattr(current, f)}
    if not real:
        return current
    assignments = ", ".join(f"{f} = ?" for f in real)
    conn.execute(
        f"UPDATE {table} SET {assignments}, updated_at = ? WHERE slug = ?",
        [*real.values(), ts, slug],
    )
    for field, value in real.items():
        events.record(conn, field=field, old=str(getattr(current, field)),
                      new=str(value), note_slug=slug, actor=actor, at=ts)
    conn.commit()
    return getter(conn, slug)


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
    """Update a note, writing one event per changed field."""
    return _update(  # type: ignore[return-value]
        conn, "note", slug,
        {"title": title, "body": body, "kind": kind},
        get_note, actor, at,
    )


def update_goal(
    conn: sqlite3.Connection,
    slug: str,
    *,
    title: str | None = None,
    body: str | None = None,
    measure: str | None = None,
    target: str | None = None,
    status: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Goal:
    """Update a goal, writing one event per changed field."""
    return _update(  # type: ignore[return-value]
        conn, "goal", slug,
        {"title": title, "body": body, "measure": measure,
         "target": target, "status": status},
        get_goal, actor, at,
    )


def mark_triaged(
    conn: sqlite3.Connection, table: str, slug: str, *, at: str | None = None
) -> None:
    """Stamp ``triaged_at``, removing the row from the unfiled inbox.

    Raises:
        ValueError: ``table`` is not ``note`` or ``goal``.
    """
    if table not in TRIAGE_TABLES:
        raise ValueError(f"mark_triaged: unsupported table {table!r}")
    conn.execute(
        f"UPDATE {table} SET triaged_at = ? WHERE slug = ?", (at or keys.now(), slug)
    )
    conn.commit()
