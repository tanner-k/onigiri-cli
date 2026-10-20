"""FTS5 search over items and notes.

The index is derived: ``rebuild`` regenerates it from the base tables, and doing
so must never change a result.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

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
    project: str | None = None,
) -> list[SearchHit]:
    """Ranked full-text search. ``rank`` is BM25 — lower is more relevant."""
    hits: list[SearchHit] = []
    if want_items:
        scope = ""
        params: list[object] = [query]
        if project:
            scope = (
                " AND key IN (SELECT key FROM item "
                "WHERE path = ? OR instr(path, ? || '/') = 1)"
            )
            params.extend((project, project))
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
            from onigiri.query import _linked_project

            scope = " AND slug IN (SELECT slug FROM note WHERE " + _linked_project("note") + ")"
            params.extend((project, project))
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
