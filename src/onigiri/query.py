"""Read paths. Every query answers a whole question in one call, because an
agent that has to fetch three things and join them itself burns tokens and
makes mistakes.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from onigiri import items as items_mod
from onigiri.models import Event, Goal, Item, Note

ACTIONABLE: tuple[str, ...] = ("backlog", "working")

#: Every status the schema's CHECK constraint allows, in board column order.
#: The single source of truth for both the board's columns and the move
#: endpoint's validation — keep in sync with schema.sql if that ever changes.
STATUSES: tuple[str, ...] = ("backlog", "working", "waiting", "done", "dropped")

ProjectScope = str | Sequence[str] | None


def project_predicate(project: ProjectScope, column: str = "path") -> tuple[str, list[object]]:
    """Match any selected project's current path, with bound case-sensitive keys."""
    keys = [project] if isinstance(project, str) else list(project or [])
    if not keys:
        return "1=1", []
    return (
        "(" + " OR ".join(f"({column} = ? OR instr({column}, ? || '/') = 1)" for _ in keys) + ")",
        [value for key in keys for value in (key, key)],
    )


def visible_task_predicate(closed_before: str | None, alias: str = "item") -> tuple[str, list[object]]:
    """UI-only history window; edits after closure do not reset its age.

    Dropped tasks have no done_at, so use their latest status transition.
    Legacy records without that history fall back to updated_at. Keep records
    with unreadable timestamps visible rather than silently losing them.
    """
    if closed_before is None:
        return "1=1", []
    return (
        f"({alias}.kind != 'task' OR {alias}.status NOT IN ('done','dropped') OR "
        "COALESCE(julianday(COALESCE("
        f"CASE WHEN {alias}.status = 'done' THEN {alias}.done_at END,"
        f"(SELECT ts FROM event WHERE item_key = {alias}.key AND field = 'status' "
        f"AND new = {alias}.status ORDER BY id DESC LIMIT 1), {alias}.updated_at"
        ")), julianday(?)) >= julianday(?))",
        [closed_before, closed_before],
    )


def item_visible(conn: sqlite3.Connection, item: Item, closed_before: str | None) -> bool:
    predicate, params = visible_task_predicate(closed_before)
    return conn.execute(f"SELECT 1 FROM item WHERE id = ? AND {predicate}",
                        [item.id, *params]).fetchone() is not None


def list_items(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    test_status: str | None = None,
    under: str | None = None,
    project: ProjectScope = None,
    closed_before: str | None = None,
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
        sql += " AND instr(path, ? || '/') = 1"
        params.append(parent.path)
    if project:
        predicate, values = project_predicate(project)
        sql += " AND " + predicate
        params.extend(values)
    predicate, values = visible_task_predicate(closed_before)
    sql += " AND " + predicate
    params.extend(values)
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
    project: ProjectScope = None,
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
    if project:
        predicate, values = _linked_project("note", project)
        sql += " AND " + predicate
        params.extend(values)
    sql += " ORDER BY updated_at DESC, slug LIMIT ?"
    params.append(limit)
    return [Note.from_row(r) for r in conn.execute(sql, params)]


def status_counts(
    conn: sqlite3.Connection, *, under: str | None = None, closed_before: str | None = None
) -> dict[str, int]:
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
        sql += " AND instr(path, ? || '/') = 1"
        params.append(parent.path)
    predicate, values = visible_task_predicate(closed_before)
    sql += " AND " + predicate + " GROUP BY status"
    params.extend(values)
    return {r["status"]: r["n"] for r in conn.execute(sql, params)}


def _scope(
    root: Item, closed_before: str | None = None, alias: str = "item"
) -> tuple[str, list[object]]:
    """SQL predicate and values for an item and every descendant."""
    scope, params = project_predicate(root.path, f"{alias}.path")
    visible, values = visible_task_predicate(closed_before, alias)
    return scope + " AND " + visible, params + values


def _exception_page(rows: list[dict[str, object]], limit: int) -> dict[str, object]:
    return {"items": rows[:limit], "truncated": len(rows) > limit}


def _exception_limit(limit: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("exception limit must be a positive integer")
    return limit


def _exception_time(at: str | None) -> datetime:
    try:
        return datetime.fromisoformat(at) if at else datetime.now(UTC).replace(tzinfo=None)
    except ValueError as exc:
        raise ValueError("exception time must be an ISO-8601 timestamp") from exc


def _scoped_tasks(conn: sqlite3.Connection, root: Item, closed_before: str | None = None) -> list[Item]:
    scope, params = _scope(root, closed_before)
    return [
        Item.from_row(row)
        for row in conn.execute(
            f"SELECT * FROM item WHERE kind = 'task' AND {scope} ORDER BY key", params
        )
    ]


def progress_rollup(
    conn: sqlite3.Connection, key: str, *, closed_before: str | None = None
) -> dict[str, int]:
    """Unbounded completion and current-verification counts for leaf tasks."""
    tasks = _scoped_tasks(conn, items_mod.require_item(conn, key), closed_before)
    counts = {
        "total": len(tasks), "done": sum(task.status == "done" for task in tasks),
        "verified": 0, "not_applicable": 0, "overridden": 0,
        "unknown": 0, "failed": 0, "stale": 0,
    }
    for task in tasks:
        counts[items_mod.assess_completion_evidence(conn, task).state] += 1
    return counts


def unresolved_dependencies(
    conn: sqlite3.Connection, *, project: ProjectScope = None,
    closed_before: str | None = None, limit: int = -1,
) -> list[dict]:
    """Dependency edges for visible targets, including blockers hidden by history.

    Today needs every edge to classify work accurately. Exception panels can
    request a bounded page. A dropped blocker is unresolved until it is done,
    irrespective of whether its own row appears in recent-work lists.
    """
    if limit != -1:
        _exception_limit(limit)
    scope, params = project_predicate(project, "target.path")
    visible, values = visible_task_predicate(closed_before, "target")
    selected = [project] if isinstance(project, str) else project or []
    return [
        {"key": row["target_key"], "title": row["target_title"],
         "blocker": {
             "key": row["blocker_key"], "title": row["blocker_title"], "status": row["blocker_status"],
             "external": bool(selected) and not any(
                 row["blocker_path"] == key or row["blocker_path"].startswith(key + "/") for key in selected),
         }}
        for row in conn.execute(
            "SELECT target.key AS target_key, target.title AS target_title, "
            "blocker.key AS blocker_key, blocker.title AS blocker_title, "
            "blocker.status AS blocker_status, blocker.path AS blocker_path "
            "FROM link dependency JOIN item blocker "
            "ON dependency.src_type = 'item' AND dependency.src_id = blocker.id "
            "JOIN item target ON dependency.dst_type = 'item' AND dependency.dst_id = target.id "
            f"WHERE dependency.predicate = 'blocks' AND {scope} AND {visible} "
            "AND blocker.status != 'done' ORDER BY target.key,blocker.key LIMIT ?",
            (*params, *values, limit),
        )
    ]


def scoped_exceptions(
    conn: sqlite3.Connection,
    key: str,
    *,
    at: str | None = None,
    stale_after_days: int = 7,
    limit: int = 200,
    closed_before: str | None = None,
) -> dict[str, dict[str, object]]:
    """Bounded exception rows for one subtree, with each list's own truncation.

    Rollups deliberately use :func:`progress_rollup` instead: lists are useful
    for follow-up, while totals must never inherit a page ceiling.
    """
    from onigiri import memory  # local import: memory imports this module

    if isinstance(stale_after_days, bool) or not isinstance(stale_after_days, int) or stale_after_days < 1:
        raise ValueError("stale_after_days must be a positive integer")
    root = items_mod.require_item(conn, key)
    page_limit = _exception_limit(limit)
    now = _exception_time(at)
    now_text = now.strftime("%Y-%m-%dT%H:%M:%S")
    stale_before = (now - timedelta(days=stale_after_days)).strftime("%Y-%m-%dT%H:%M:%S")
    scope, params = _scope(root, closed_before)
    target_scope, target_params = _scope(root, closed_before, "target")

    expired_claims = [
        {"key": row["key"], "title": row["title"], "owner": row["claim_owner"], "session": row["claim_session"], "expires_at": row["claim_expires_at"]}
        for row in conn.execute(
            f"SELECT key,title,claim_owner,claim_session,claim_expires_at FROM item "
            f"WHERE {scope} AND claim_owner IS NOT NULL AND claim_expires_at <= ? ORDER BY key LIMIT ?",
            (*params, now_text, page_limit + 1),
        )
    ]
    stale_activity = [
        {"key": row["key"], "title": row["title"], "status": row["status"], "updated_at": row["updated_at"]}
        for row in conn.execute(
            f"SELECT key,title,status,updated_at FROM item WHERE {scope} "
            "AND status IN ('working','waiting') AND updated_at < ? ORDER BY updated_at,key LIMIT ?",
            (*params, stale_before, page_limit + 1),
        )
    ]
    dependencies = unresolved_dependencies(
        conn, project=root.path, closed_before=closed_before, limit=page_limit + 1,
    )
    red_checks = [
        {"key": row["key"], "title": row["title"]}
        for row in conn.execute(
            f"SELECT key,title FROM item WHERE kind = 'task' AND test_status = 'red' AND {scope} ORDER BY key LIMIT ?",
            (*params, page_limit + 1),
        )
    ]
    completion_evidence = []
    for row in conn.execute(
        f"SELECT * FROM item WHERE kind = 'task' AND status = 'done' AND {scope} ORDER BY key", params
    ):
        task = Item.from_row(row)
        assessment = items_mod.assess_completion_evidence(conn, task)
        if assessment.state in {"verified", "not_applicable"}:
            continue
        completion_evidence.append(
            {"key": task.key, "title": task.title, "state": assessment.state, "reason": assessment.reason}
        )
        if len(completion_evidence) > page_limit:
            break
    review_needed_handoffs = [
        {"key": row["key"], "title": row["title"], "note": {"slug": row["slug"], "title": row["note_title"]}}
        for row in conn.execute(
            "SELECT DISTINCT target.key,target.title,n.slug,n.title AS note_title FROM note n "
            "JOIN note_label nl ON nl.note_id = n.id JOIN label label ON label.id = nl.label_id "
            "JOIN link handoff ON ((handoff.src_type = 'note' AND handoff.src_id = n.id "
            "AND handoff.dst_type = 'item') OR (handoff.dst_type = 'note' AND handoff.dst_id = n.id "
            "AND handoff.src_type = 'item')) "
            "JOIN item target ON target.id = CASE WHEN handoff.dst_type = 'item' THEN handoff.dst_id ELSE handoff.src_id END "
            f"WHERE n.kind = 'handoff' AND label.name = 'review-needed' AND {target_scope} "
            "ORDER BY target.key,n.slug LIMIT ?",
            (*target_params, page_limit + 1),
        )
    ]
    pending, pending_more = memory.pending_under(conn, key, limit=page_limit)
    pending_memories = [
        {"key": m.scope or m.project, "title": m.title,
         "note": {"slug": m.slug, "title": m.title}, "state": "stale" if m.stale else m.state}
        for m in pending
    ]
    return {
        "expired_claims": _exception_page(expired_claims, page_limit),
        "stale_activity": _exception_page(stale_activity, page_limit),
        "unresolved_dependencies": _exception_page(dependencies, page_limit),
        "red_checks": _exception_page(red_checks, page_limit),
        "completion_evidence": _exception_page(completion_evidence, page_limit),
        "review_needed_handoffs": _exception_page(review_needed_handoffs, page_limit),
        "pending_memories": {"items": pending_memories, "truncated": pending_more},
    }


def require_project(conn: sqlite3.Connection, key: str) -> Item:
    """The project with exactly this key.

    Raises:
        KeyError: if no item has that key.
        ValueError: if the item exists but is not a project.
    """
    item = items_mod.get_item(conn, key)
    if item is None:
        raise KeyError(f"no project {key!r}")
    if item.kind != "project":
        article = "an" if item.kind[0] in "aeiou" else "a"
        raise ValueError(f"{key} is {article} {item.kind}, not a project")
    return item


def _linked_project(record_type: str, project: ProjectScope) -> tuple[str, list[object]]:
    """A directly linked item belongs to the project by its current path."""
    if record_type not in {"note", "goal"}:
        raise ValueError("expected a note or goal")
    scope, params = project_predicate(project, "i.path")
    return (
        "EXISTS (SELECT 1 FROM link l JOIN item i ON "
        f"((l.src_type = '{record_type}' AND l.src_id = {record_type}.id "
        "AND l.dst_type = 'item' AND l.dst_id = i.id) OR "
        f"(l.dst_type = '{record_type}' AND l.dst_id = {record_type}.id "
        "AND l.src_type = 'item' AND l.src_id = i.id)) "
        f"WHERE {scope})",
        params,
    )


def related_to_project(
    conn: sqlite3.Connection, record_type: str, record_id: int, project: ProjectScope
) -> bool:
    predicate, params = _linked_project(record_type, project)
    return conn.execute(
        f"SELECT 1 FROM {record_type} WHERE id = ? AND {predicate}",
        [record_id, *params],
    ).fetchone() is not None


def list_goals(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    project: ProjectScope = None,
    limit: int = 200,
) -> list[Goal]:
    """Filtered goal list, most recently updated first."""
    sql = "SELECT * FROM goal WHERE 1=1"
    params: list[object] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if project:
        predicate, values = _linked_project("goal", project)
        sql += " AND " + predicate
        params.extend(values)
    sql += " ORDER BY updated_at DESC, slug LIMIT ?"
    params.append(limit)
    return [Goal.from_row(row) for row in conn.execute(sql, params)]


def goal_count(
    conn: sqlite3.Connection, *, status: str | None = None, project: ProjectScope = None
) -> int:
    """Number of matching goals without a page limit."""
    sql = "SELECT count(*) FROM goal WHERE 1=1"
    params: list[object] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if project:
        predicate, values = _linked_project("goal", project)
        sql += " AND " + predicate
        params.extend(values)
    return int(conn.execute(sql, params).fetchone()[0])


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
        "assessment": items_mod.assess_completion_evidence(conn, task),
        "ancestors": ancestors,
        "handoff": handoffs[0] if handoffs else None,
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
        "SELECT * FROM item WHERE path = ? OR instr(path, ? || '/') = 1 ORDER BY path",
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
        " AND NOT EXISTS ("
        "   SELECT 1 FROM link dependency"
        "   JOIN item blocker ON dependency.src_type = 'item' AND dependency.src_id = blocker.id"
        "   JOIN item blocked ON dependency.dst_type = 'item' AND dependency.dst_id = blocked.id"
        "   WHERE dependency.predicate = 'blocks' AND blocker.status != 'done'"
        "     AND (i.path = blocked.path OR i.path LIKE blocked.path || '/%')"
        " )"
    )
    params: list[object] = list(ACTIONABLE)
    if kind:
        sql += " AND i.kind = ?"
        params.append(kind)
    if under:
        parent = items_mod.require_item(conn, under)
        sql += " AND instr(i.path, ? || '/') = 1"
        params.append(parent.path)
    sql += (
        " ORDER BY i.priority DESC,"
        " CASE WHEN i.due IS NULL THEN 1 ELSE 0 END, i.due,"
        " length(i.path) - length(replace(i.path, '/', '')) DESC,"
        " i.position, i.key LIMIT 1"
    )
    row = conn.execute(sql, params).fetchone()
    return Item.from_row(row) if row else None
