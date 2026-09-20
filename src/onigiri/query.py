"""Read paths. Every query answers a whole question in one call, because an
agent that has to fetch three things and join them itself burns tokens and
makes mistakes.
"""

from __future__ import annotations

import sqlite3

from onigiri import items as items_mod
from onigiri.models import Event, Goal, Item, Note

ACTIONABLE: tuple[str, ...] = ("backlog", "working")

#: Every status the schema's CHECK constraint allows, in board column order.
#: The single source of truth for both the board's columns and the move
#: endpoint's validation — keep in sync with schema.sql if that ever changes.
STATUSES: tuple[str, ...] = ("backlog", "working", "waiting", "done", "dropped")


def list_items(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    test_status: str | None = None,
    under: str | None = None,
    due_before: str | None = None,
    done_on: str | None = None,
    label: str | None = None,
    limit: int = 200,
) -> list[Item]:
    """Filtered item list, ordered by priority then key."""
    sql = "SELECT * FROM item WHERE 1=1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    if test_status:
        sql += " AND test_status = ?"
        params.append(test_status)
    if due_before:
        sql += " AND due IS NOT NULL AND due <= ?"
        params.append(due_before)
    if done_on:
        # done_at is YYYY-MM-DDTHH:MM:SS, so a date prefix is an exact day match.
        # A date contains no LIKE wildcards, so there is nothing to escape.
        sql += " AND done_at IS NOT NULL AND done_at LIKE ? || '%'"
        params.append(done_on)
    if under:
        parent = items_mod.require_item(conn, under)
        sql += " AND path LIKE ? || '/%'"
        params.append(parent.path)
    if label:
        sql += (
            " AND id IN (SELECT j.item_id FROM item_label j"
            " JOIN label l ON l.id = j.label_id WHERE l.name = ?)"
        )
        params.append(" ".join(label.split()).lower())
    sql += " ORDER BY priority DESC, key LIMIT ?"
    params.append(limit)
    return [Item.from_row(r) for r in conn.execute(sql, params)]


def list_notes(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    label: str | None = None,
    limit: int = 200,
) -> list[Note]:
    """Filtered note list, most recently updated first."""
    sql = "SELECT * FROM note WHERE 1=1"
    params: list[object] = []
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    if label:
        sql += (
            " AND id IN (SELECT j.note_id FROM note_label j"
            " JOIN label l ON l.id = j.label_id WHERE l.name = ?)"
        )
        params.append(" ".join(label.split()).lower())
    sql += " ORDER BY updated_at DESC, slug LIMIT ?"
    params.append(limit)
    return [Note.from_row(r) for r in conn.execute(sql, params)]


def status_counts(conn: sqlite3.Connection, *, under: str | None = None) -> dict[str, int]:
    """Item counts by status, optionally scoped to a subtree.

    Same ``under`` semantics as :func:`list_items` — the named item itself is
    excluded, only its descendants count — but unlike ``list_items`` this is
    never capped: a rollup count has to answer the real total, not a page of
    it, so it does the counting in SQL rather than counting a limited list.
    """
    sql = "SELECT status, COUNT(*) AS n FROM item WHERE 1=1"
    params: list[object] = []
    if under:
        parent = items_mod.require_item(conn, under)
        sql += " AND path LIKE ? || '/%'"
        params.append(parent.path)
    sql += " GROUP BY status"
    return {r["status"]: r["n"] for r in conn.execute(sql, params)}


def list_goals(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    limit: int = 200,
) -> list[Goal]:
    """Filtered goal list, most recently updated first."""
    sql = "SELECT * FROM goal"
    params: list[object] = []
    if status is not None:
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY updated_at DESC, slug LIMIT ?"
    params.append(limit)
    return [Goal.from_row(row) for row in conn.execute(sql, params)]


def goal_count(conn: sqlite3.Connection, *, status: str | None = None) -> int:
    """Number of goals, optionally scoped by status, without a page limit."""
    if status is None:
        row = conn.execute("SELECT count(*) FROM goal").fetchone()
    else:
        row = conn.execute(
            "SELECT count(*) FROM goal WHERE status = ?", (status,)
        ).fetchone()
    return int(row[0])


def item_by_id(conn: sqlite3.Connection, item_id: int) -> Item | None:
    """One item by its internal row id, for resolving a link's endpoint."""
    row = conn.execute("SELECT * FROM item WHERE id = ?", (item_id,)).fetchone()
    return Item.from_row(row) if row else None


def _bounded(rows: list[object], limit: int) -> tuple[list[object], bool]:
    """Keep one sentinel row so callers can say when a list was cut short."""
    return rows[:limit], len(rows) > limit


def task_context(
    conn: sqlite3.Connection, key: str, *, limit: int
) -> dict[str, object]:
    """Read only the records that form one task's handoff packet.

    Notes and blockers must be directly linked to the task. This avoids a
    global search while retaining an explicit cross-project blocker.
    """
    task = items_mod.require_item(conn, key)
    ancestor_keys = task.path.split("/")[:-1]
    ancestors = [items_mod.require_item(conn, ancestor) for ancestor in ancestor_keys]

    note_sql = """
        SELECT DISTINCT n.* FROM note n
        JOIN link l ON (
            (l.src_type = 'note' AND l.src_id = n.id AND l.dst_type = 'item' AND l.dst_id = ?)
         OR (l.dst_type = 'note' AND l.dst_id = n.id AND l.src_type = 'item' AND l.src_id = ?)
        )
        WHERE lower(COALESCE(n.kind, '')) = ?
        ORDER BY n.updated_at DESC, n.id DESC
    """

    def notes(kind: str, count: int) -> list[Note]:
        return [
            Note.from_row(row)
            for row in conn.execute(note_sql + " LIMIT ?", (task.id, task.id, kind, count))
        ]

    handoffs = notes("handoff", 1)
    decisions = notes("decision", 1)
    evidence_rows = notes("evidence", limit + 1)
    evidence, evidence_truncated = _bounded(evidence_rows, limit)

    blocker_rows = [
        Item.from_row(row)
        for row in conn.execute(
            """
            SELECT i.* FROM link l
            JOIN item i ON l.src_type = 'item' AND l.src_id = i.id
            WHERE l.predicate = 'blocks' AND l.dst_type = 'item' AND l.dst_id = ?
            ORDER BY l.created_at DESC, l.id DESC
            LIMIT ?
            """,
            (task.id, limit + 1),
        )
    ]
    blockers, blockers_truncated = _bounded(blocker_rows, limit)
    activity_rows = [
        Event.from_row(row)
        for row in conn.execute(
            "SELECT * FROM event WHERE item_key = ? ORDER BY ts DESC, id DESC LIMIT ?",
            (task.key, limit + 1),
        )
    ]
    activity, activity_truncated = _bounded(activity_rows, limit)
    return {
        "task": task,
        "ancestors": ancestors,
        "handoff": handoffs[0] if handoffs else None,
        "decision": decisions[0] if decisions else None,
        "evidence": evidence,
        "evidence_truncated": evidence_truncated,
        "blockers": blockers,
        "blockers_truncated": blockers_truncated,
        "activity": activity,
        "activity_truncated": activity_truncated,
    }

def tree(
    conn: sqlite3.Connection, key: str, depth: int | None = None
) -> list[tuple[int, Item]]:
    """The item and its descendants as ``(relative depth, item)`` pairs."""
    root = items_mod.require_item(conn, key)
    base = root.path.count("/")
    rows = conn.execute(
        "SELECT * FROM item WHERE path = ? OR path LIKE ? || '/%' ORDER BY path",
        (root.path, root.path),
    ).fetchall()
    out = [(r["path"].count("/") - base, Item.from_row(r)) for r in rows]
    if depth is not None:
        out = [(d, i) for d, i in out if d <= depth]
    return out


def next_item(
    conn: sqlite3.Connection, *, kind: str | None = None, under: str | None = None
) -> Item | None:
    """The single highest-priority actionable item.

    Actionable means status is backlog or working, and no ancestor is waiting.
    Ordering is priority desc, then due asc (nulls last), then position, then key —
    fully deterministic, so repeated calls are stable. With no ``kind`` the
    deepest match wins, because that is the one you can actually start.
    """
    placeholders = ",".join("?" * len(ACTIONABLE))
    sql = (
        f"SELECT i.* FROM item i WHERE i.status IN ({placeholders})"
        " AND NOT EXISTS ("
        "   SELECT 1 FROM item a"
        "   WHERE a.status = 'waiting' AND a.id != i.id"
        "     AND (i.path = a.path OR i.path LIKE a.path || '/%')"
        " )"
    )
    params: list[object] = list(ACTIONABLE)
    if kind:
        sql += " AND i.kind = ?"
        params.append(kind)
    if under:
        parent = items_mod.require_item(conn, under)
        sql += " AND i.path LIKE ? || '/%'"
        params.append(parent.path)
    sql += (
        " ORDER BY i.priority DESC,"
        " CASE WHEN i.due IS NULL THEN 1 ELSE 0 END, i.due,"
        " length(i.path) - length(replace(i.path, '/', '')) DESC,"
        " i.position, i.key LIMIT 1"
    )
    row = conn.execute(sql, params).fetchone()
    return Item.from_row(row) if row else None
