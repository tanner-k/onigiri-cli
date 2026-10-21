"""Decision memory: metadata over a note, so agents can record and recall decisions.

A memory is a ``memory`` row keyed by its note. The statement is the note's
title, the rationale its body, and the note's kind is one of :data:`KINDS`.
Staleness is never stored; :data:`STALE_SQL` computes it at read time.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

KINDS = ("decision", "constraint", "lesson")
STATES = ("proposed", "current", "rejected", "superseded")
CAPTURES = ("chat-approved", "proposed")

#: Boolean over a ``memory`` row aliased ``m``. An item or note source is stale
#: once its ``title || char(10) || body`` no longer contains the excerpt, or the
#: source row is gone. ``instr`` is a literal, case-sensitive match, so ``%`` and
#: ``_`` in an excerpt mean themselves. A chat source is never stale.
STALE_SQL = """CASE m.source_type
  WHEN 'item' THEN NOT EXISTS (SELECT 1 FROM item s WHERE s.id = m.source_id
                               AND instr(s.title || char(10) || s.body, m.excerpt) > 0)
  WHEN 'note' THEN NOT EXISTS (SELECT 1 FROM note s WHERE s.id = m.source_id
                               AND instr(s.title || char(10) || s.body, m.excerpt) > 0)
  ELSE 0
END"""
#: Shown by recall, context, and dashboards.
LIVE_SQL = f"(m.state = 'current' AND NOT ({STALE_SQL}))"
#: Waiting on a human: never reviewed, or reviewed but its source has moved.
PENDING_SQL = f"(m.state = 'proposed' OR (m.state = 'current' AND ({STALE_SQL})))"


@dataclass(frozen=True, slots=True)
class Memory:
    """A memory with its note's text. ``scope`` None means project-wide.

    ``source`` is the item key or note slug; None for a chat source, or when the
    source row has since been deleted (``stale`` is then True).
    """

    slug: str
    kind: str
    title: str
    body: str
    revision: int
    project: str
    scope: str | None
    state: str
    capture: str
    source_type: str
    source: str | None
    session: str | None
    excerpt: str
    stale: bool
    created_by: str
    created_at: str
    reviewed_by: str | None
    reviewed_at: str | None


#: Every read of a memory goes through this SELECT; callers append WHERE/ORDER BY.
_SELECT = f"""SELECT n.slug, n.kind, n.title, n.body, m.revision,
       p.key AS project, sc.key AS scope, m.state, m.capture, m.source_type,
       CASE m.source_type WHEN 'item' THEN si.key WHEN 'note' THEN sn.slug END AS source,
       m.session, m.excerpt, {STALE_SQL} AS stale,
       m.created_by, m.created_at, m.reviewed_by, m.reviewed_at
FROM memory m
JOIN note n ON n.id = m.note_id
JOIN item p ON p.id = m.project_id
LEFT JOIN item sc ON sc.id = m.scope_id
LEFT JOIN item si ON m.source_type = 'item' AND si.id = m.source_id
LEFT JOIN note sn ON m.source_type = 'note' AND sn.id = m.source_id"""


def _memory(row: sqlite3.Row) -> Memory:
    fields = {name: row[name] for name in Memory.__slots__}
    return Memory(**{**fields, "stale": bool(fields["stale"])})


def available(conn: sqlite3.Connection) -> bool:
    """Whether the ``memory`` table exists; a store opened read-only may predate it."""
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'memory'"
    ).fetchone() is not None


def get(conn: sqlite3.Connection, slug: str) -> Memory | None:
    """The memory on note ``slug``; None if the note has none or the table is absent."""
    if not available(conn):
        return None
    row = conn.execute(f"{_SELECT} WHERE n.slug = ?", (slug,)).fetchone()
    return _memory(row) if row else None


def require(conn: sqlite3.Connection, slug: str) -> Memory:
    """Like :func:`get`.

    Raises:
        KeyError: the note has no memory.
    """
    found = get(conn, slug)
    if found is None:
        raise KeyError(f"no memory for note {slug!r}")
    return found
