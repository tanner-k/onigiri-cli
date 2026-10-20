"""Project-scoped orientation: what matches a topic, and what moved lately.

One call answers "where am I in this project?" within hard ceilings (row counts
and characters), and says which ceiling cut the answer and how to see the rest.
"""

from __future__ import annotations

import shlex
import sqlite3
from dataclasses import dataclass

from onigiri import query as query_mod
from onigiri import search

HIT_LIMIT = 8
RECENT_LIMIT = 5
#: Ceiling on the summed ``len(title) + len(snippet)`` of every returned row.
CHAR_LIMIT = 6000
#: Item kinds recall surfaces; tasks are detail, reached by ``oni tree``.
RECALL_KINDS = ("epic", "story")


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

    Raises:
        KeyError: if ``project`` does not exist.
        ValueError: if ``project`` is not a project.
    """
    query_mod.require_project(conn, project)
    found = (search.search_text(conn, query, project=project, kinds=RECALL_KINDS,
                                limit=hit_limit + 1) if query is not None else [])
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
        more.append(f"oni search {shlex.quote(query)} --project {project} --kind epic,story")
    if recent_cut:
        more.append(f"oni tree {project}")
    return Recall(project, query, search.terms(query) if query is not None else (),
                  hits, recent, hits_cut, recent_cut, more)


def _line(r: RecallRow) -> str:
    text = f"{r.kind:<5} {r.ident:<14} {r.status or '-':<8} {r.title}"
    return f"{text} — {r.snippet}" if r.snippet else text


def render(result: Recall) -> str:
    """Human text: a Matches section (when queried), Recent work, then follow-ups."""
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
    lines.extend(f"More: {cmd}" for cmd in result.more)
    return "\n".join(lines)
