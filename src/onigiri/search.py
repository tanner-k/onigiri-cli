"""FTS5 search over items and notes.

The index is derived: ``rebuild`` regenerates it from the base tables, and doing
so must never change a result.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from onigiri.query import ProjectScope, _linked_project, project_predicate, visible_task_predicate

SNIPPET = "'[', ']', '…', 12"

#: Column argument to FTS5's ``snippet()``. -1 means "the column with the most
#: matches" rather than a fixed one: pinning it to ``body`` snippeted the wrong
#: text for a query that matched only the title, which is most of them —
#: titles are what people search for.
BEST_COLUMN = -1


@dataclass(frozen=True, slots=True)
class SearchHit:
    kind: str
    ident: str
    title: str
    snippet: str
    rank: float


def search(
    conn: sqlite3.Connection,
    query: str,
    *,
    want_items: bool = True,
    want_notes: bool = True,
    limit: int = 20,
    project: ProjectScope = None,
    closed_before: str | None = None,
) -> list[SearchHit]:
    """Ranked full-text search. ``rank`` is BM25 — lower is more relevant."""
    hits: list[SearchHit] = []
    if want_items:
        scope = ""
        params: list[object] = [query]
        if project or closed_before:
            selected, values = project_predicate(project)
            visible, cutoff = visible_task_predicate(closed_before)
            scope = f" AND key IN (SELECT key FROM item WHERE {selected} AND {visible})"
            params.extend([*values, *cutoff])
        params.append(limit)
        rows = conn.execute(
            f"SELECT key AS ident, title,"
            f" snippet(item_fts, {BEST_COLUMN}, {SNIPPET}) AS snip, rank"
            " FROM item_fts WHERE item_fts MATCH ?" + scope + " ORDER BY rank LIMIT ?",
            params,
        ).fetchall()
        hits += [
            SearchHit("item", r["ident"], r["title"], r["snip"], float(r["rank"]))
            for r in rows
        ]
    if want_notes:
        scope = ""
        params = [query]
        if project:
            predicate, values = _linked_project("note", project)
            scope = " AND slug IN (SELECT slug FROM note WHERE " + predicate + ")"
            params.extend(values)
        params.append(limit)
        rows = conn.execute(
            f"SELECT slug AS ident, title,"
            f" snippet(note_fts, {BEST_COLUMN}, {SNIPPET}) AS snip, rank"
            " FROM note_fts WHERE note_fts MATCH ?" + scope + " ORDER BY rank LIMIT ?",
            params,
        ).fetchall()
        hits += [
            SearchHit("note", r["ident"], r["title"], r["snip"], float(r["rank"]))
            for r in rows
        ]
    hits.sort(key=lambda h: h.rank)
    return hits[:limit]


def rebuild(conn: sqlite3.Connection) -> None:
    """Regenerate both indexes from the base tables."""
    conn.execute("INSERT INTO item_fts(item_fts) VALUES ('rebuild')")
    conn.execute("INSERT INTO note_fts(note_fts) VALUES ('rebuild')")
    conn.commit()
