"""Project-scoped orientation: what matches a topic, and what moved lately.

One call answers "where am I in this project?" within hard ceilings (row counts
and characters), and says which ceiling cut the answer and how to see the rest.
"""

from __future__ import annotations

import json
import shlex
import sqlite3
from dataclasses import dataclass

from onigiri import docs, items, keys, links, memory, search
from onigiri import query as query_mod
from onigiri.models import Link

HIT_LIMIT = 8
RECENT_LIMIT = 5
#: Ceiling on the summed ``len(title) + len(snippet)`` of every returned row.
CHAR_LIMIT = 6000
#: Item kinds recall surfaces; tasks are detail, reached by ``oni tree``.
RECALL_KINDS = ("epic", "story")
EXPAND_ROW_LIMIT = 20
#: Ceiling on the summed ``len(title)`` of every expansion row.
EXPAND_CHAR_LIMIT = 4000
LOG_MODES = ("recall", "expand")
#: ``recall_log.trigger`` values: which hook made the call. NULL means a direct call.
TRIGGERS = ("session-start", "first-prompt")


@dataclass(frozen=True, slots=True)
class RecallRow:
    """One line of recall. ``kind`` is the item kind or ``"note"``; notes have no status."""

    kind: str
    ident: str
    title: str
    status: str | None
    snippet: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Recall:
    project: str
    query: str | None
    terms: tuple[str, ...]
    hits: list[RecallRow]
    recent: list[RecallRow]
    hits_truncated: bool
    recent_truncated: bool
    more: list[str]
    live_memories: int
    pending_memories: int


@dataclass(frozen=True, slots=True)
class Neighbor:
    """One record a hit touches. ``relation`` is ``"child"`` or a link predicate.

    ``direction`` is ``"down"`` for a child, ``"out"`` when the anchor is the
    link's source and ``"in"`` when it is the target.
    """

    relation: str
    direction: str
    kind: str
    ident: str
    title: str
    status: str | None


@dataclass(frozen=True, slots=True)
class Expansion:
    """``project`` is None for a note anchor: a note bridges projects."""

    anchor: str
    anchor_kind: str
    project: str | None
    neighbors: list[Neighbor]
    truncated: bool
    omitted_other_projects: int
    more: list[str]


@dataclass(frozen=True, slots=True)
class RecallLogEntry:
    """One logged ``oni recall`` call. ``returned`` is the idents it printed;
    ``chars`` is the length of the text it printed; ``trigger`` is the hook that
    made the call, None for a direct one."""

    id: int
    ts: str
    actor: str
    mode: str
    project: str | None
    anchor: str | None
    query: str | None
    returned: list[str]
    chars: int
    trigger: str | None = None


def _hit_row(conn: sqlite3.Connection, hit: search.SearchHit) -> RecallRow:
    """Resolve a search hit to its kind, status and timestamp."""
    if hit.kind == "note":
        r = conn.execute("SELECT updated_at FROM note WHERE slug = ?", (hit.ident,)).fetchone()
        return RecallRow("note", hit.ident, hit.title, None, hit.snippet, r["updated_at"])
    r = conn.execute(
        "SELECT kind, status, updated_at FROM item WHERE key = ?", (hit.ident,)
    ).fetchone()
    return RecallRow(r["kind"], hit.ident, hit.title, r["status"], hit.snippet, r["updated_at"])


def _recent_rows(conn: sqlite3.Connection, project: str, limit: int) -> list[RecallRow]:
    rows = conn.execute(
        "SELECT key, kind, title, status, updated_at FROM item"
        " WHERE (path = ? OR instr(path, ? || '/') = 1)"
        f" AND kind IN ({', '.join('?' * len(RECALL_KINDS))}) AND status != 'dropped'"
        " ORDER BY updated_at DESC, id DESC LIMIT ?",
        (project, project, *RECALL_KINDS, limit),
    ).fetchall()
    return [RecallRow(r["kind"], r["key"], r["title"], r["status"], "", r["updated_at"])
            for r in rows]


def _size(rows: list[RecallRow]) -> int:
    return sum(len(r.title) + len(r.snippet) for r in rows)


def recall(
    conn: sqlite3.Connection,
    project: str,
    query: str | None = None,
    *,
    hit_limit: int = HIT_LIMIT,
    recent_limit: int = RECENT_LIMIT,
    char_limit: int = CHAR_LIMIT,
) -> Recall:
    """Epics, stories and project-linked notes matching ``query``, plus recent work.

    Each list is fetched one row past its limit so truncation is known, not
    guessed. Past ``char_limit`` the recent rows are dropped first, then hits.
    Notes whose memory is not live are not hits; the counts say how many wait.

    Raises:
        KeyError: if ``project`` does not exist.
        ValueError: if ``project`` is not a project.
    """
    query_mod.require_project(conn, project)
    found = (search.search_text(conn, query, project=project, kinds=RECALL_KINDS,
                                limit=hit_limit + 1, live_memory_only=True)
             if query is not None else [])
    hits = [_hit_row(conn, h) for h in found]
    recent = _recent_rows(conn, project, recent_limit + 1)
    hits_cut, recent_cut = len(hits) > hit_limit, len(recent) > recent_limit
    hits, recent = hits[:hit_limit], recent[:recent_limit]
    while (hits or recent) and _size(hits) + _size(recent) > char_limit:
        if recent:
            recent, recent_cut = recent[:-1], True
        else:
            hits, hits_cut = hits[:-1], True
    more = []
    if hits_cut and query is not None:
        more.append(f"oni search --project {shlex.quote(project)} --kind epic,story -- "
                    f"{shlex.quote(query)}")
    if recent_cut:
        more.append(f"oni tree {shlex.quote(project)}")
    return Recall(project, query, search.terms(query) if query is not None else (),
                  hits, recent, hits_cut, recent_cut, more,
                  memory.count(conn, project=project, state="live"),
                  memory.count(conn, project=project, state="pending"))


def _line(r: RecallRow) -> str:
    text = f"{r.kind:<5} {r.ident:<14} {r.status or '-':<8} {r.title}"
    return f"{text} — {r.snippet}" if r.snippet else text


def render(result: Recall) -> str:
    """Human text: Matches (when queried), Recent work, a Memory line, then follow-ups."""
    lines: list[str] = []
    if result.query is not None:
        lines.append("Matches")
        if not result.terms:
            lines.append("No searchable words in query.")
        elif not result.hits:
            lines.append("No matches.")
        lines.extend(_line(r) for r in result.hits)
    lines.append("Recent work")
    if not result.recent and not result.recent_truncated:
        lines.append("No recent work.")
    lines.extend(_line(r) for r in result.recent)
    memory_line = f"Memory: {result.live_memories} current, {result.pending_memories} pending"
    if result.live_memories or result.pending_memories:
        memory_line += f" — oni memory ls --project {shlex.quote(result.project)}"
    lines.append(memory_line)
    lines.extend(f"More: {cmd}" for cmd in result.more)
    return "\n".join(lines)


# Columns every link end needs, per record type; goals have a status, notes none.
_END_SQL = {
    "item": "SELECT key AS ident, kind, title, status, path FROM item WHERE id = ?",
    "note": "SELECT slug AS ident, 'note' AS kind, title, NULL AS status, NULL AS path"
            " FROM note WHERE id = ?",
    "goal": "SELECT slug AS ident, 'goal' AS kind, title, status, NULL AS path"
            " FROM goal WHERE id = ?",
}


def _link_end(
    conn: sqlite3.Connection, anchor: tuple[str, int], link: Link
) -> tuple[Neighbor, str, int, str | None]:
    """The record at the far end of ``link``, with its type, id and item path."""
    out = (link.src_type, link.src_id) == anchor
    end_type, end_id = (link.dst_type, link.dst_id) if out else (link.src_type, link.src_id)
    r = conn.execute(_END_SQL[end_type], (end_id,)).fetchone()
    neighbor = Neighbor(link.predicate, "out" if out else "in",
                        r["kind"], r["ident"], r["title"], r["status"])
    return neighbor, end_type, end_id, r["path"]


def expand(
    conn: sqlite3.Connection,
    ident: str,
    *,
    row_limit: int = EXPAND_ROW_LIMIT,
    char_limit: int = EXPAND_CHAR_LIMIT,
) -> Expansion:
    """Everything one hop from an item or note: its children, then its links.

    An item key wins over a note slug, as in ``oni links``. For an item, links
    to other projects' items (and to notes or goals that only touch other
    projects) are counted in ``omitted_other_projects``, not listed. Rows stop
    at ``row_limit`` and a summed title length of ``char_limit``.

    Raises:
        KeyError: if neither an item nor a note has this identifier.
    """
    item = items.get_item(conn, ident)
    if item is not None:
        anchor, kind, project = ("item", item.id), item.kind, item.path.split("/")[0]
        # Numeric key order: SQL's text order puts AUTH-10 before AUTH-2.
        kids = sorted(items.children(conn, ident), key=lambda c: int(c.key.rsplit("-", 1)[1]))
        found = [Neighbor("child", "down", c.kind, c.key, c.title, c.status) for c in kids]
    else:
        note = docs.get_note(conn, ident)
        if note is None:
            raise KeyError(f"no item or note {ident!r}")
        anchor, kind, project, found = ("note", note.id), "note", None, []
    omitted = 0
    for link in links.links_for(conn, ident, type_=anchor[0]):
        neighbor, end_type, end_id, path = _link_end(conn, anchor, link)
        if project is not None:
            in_project = (path.split("/")[0] == project if end_type == "item"
                          else query_mod.related_to_project(conn, end_type, end_id, project))
            if not in_project:
                omitted += 1
                continue
        found.append(neighbor)
    kept: list[Neighbor] = []
    size = 0
    for n in found[:row_limit]:
        if size + len(n.title) > char_limit:
            break
        kept.append(n)
        size += len(n.title)
    more = [f"oni tree {shlex.quote(ident)}"] if item is not None else []
    more.append(f"oni links {shlex.quote(ident)}")
    return Expansion(ident, kind, project, kept, len(kept) < len(found), omitted, more)


def render_expansion(result: Expansion) -> str:
    """Human text: a header, one line per neighbor, then notices and follow-ups."""
    scope = f", project {result.project}" if result.project else ""
    lines = [f"{result.anchor} ({result.anchor_kind}{scope})"]
    if not result.neighbors:
        lines.append("No connected records.")
    lines.extend(
        f"{n.relation:<10} {n.direction:<4} {n.kind:<7} {n.ident:<14} "
        f"{n.status or '-':<8} {n.title}"
        for n in result.neighbors
    )
    if result.omitted_other_projects:
        count = result.omitted_other_projects
        lines.append(f"{count} linked record{'s' if count != 1 else ''} in other projects omitted.")
    if result.truncated:
        lines.append(f"Truncated: showing the first {len(result.neighbors)} records.")
    lines.extend(f"More: {cmd}" for cmd in result.more)
    return "\n".join(lines)


def log_call(
    conn: sqlite3.Connection,
    *,
    mode: str,
    actor: str,
    project: str | None,
    anchor: str | None,
    query: str | None,
    returned: list[str],
    chars: int,
    trigger: str | None = None,
    at: str | None = None,
) -> None:
    """Record one recall or expand call for later evaluation, and commit.

    Writes no ``event`` row: the log is measurement, not item history.
    ``trigger`` marks hook use (:data:`TRIGGERS`); the actor still says who.

    Raises:
        ValueError: if ``mode`` is not ``recall`` or ``expand``, or ``trigger``
            is neither None nor one of :data:`TRIGGERS`.
    """
    if mode not in LOG_MODES:
        raise ValueError(f"mode must be one of {', '.join(LOG_MODES)}, not {mode!r}")
    if trigger is not None and trigger not in TRIGGERS:
        raise ValueError(f"trigger must be one of {', '.join(TRIGGERS)}, not {trigger!r}")
    conn.execute(
        "INSERT INTO recall_log"
        " (ts, actor, mode, project, anchor, query, returned, chars, trigger)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (at or keys.now(), actor, mode, project, anchor, query, json.dumps(returned),
         chars, trigger),
    )
    conn.commit()


def read_log(conn: sqlite3.Connection, *, limit: int | None = None) -> list[RecallLogEntry]:
    """Logged calls, newest first.

    Raises:
        ValueError: if ``limit`` is below 1.
    """
    if limit is not None and limit < 1:
        raise ValueError(f"limit must be at least 1, not {limit}")
    # Named columns, not *: a reader must survive a store with more columns than
    # it knows, and one opened read-only before the trigger column was added.
    has_trigger = any(r[1] == "trigger" for r in conn.execute("PRAGMA table_info(recall_log)"))
    rows = conn.execute(
        "SELECT id, ts, actor, mode, project, anchor, query, returned, chars, "
        f"{'trigger' if has_trigger else 'NULL AS trigger'} FROM recall_log"
        " ORDER BY id DESC LIMIT ?",
        (-1 if limit is None else limit,),
    ).fetchall()
    return [RecallLogEntry(**{**dict(r), "returned": json.loads(r["returned"])}) for r in rows]
