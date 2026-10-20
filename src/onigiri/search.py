"""FTS5 search over items and notes.

The index is derived: ``rebuild`` regenerates it from the base tables, and doing
so must never change a result.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from onigiri import items as items_mod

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
    kinds: Sequence[str] | None = None,
) -> list[SearchHit]:
    """Ranked full-text search. ``rank`` is BM25 — lower is more relevant.

    ``kinds`` restricts *item* hits (notes have no kind) and, like ``project``,
    is applied in SQL before ``LIMIT`` so a filter never starves the result.

    Raises:
        ValueError: if ``kinds`` names a kind that does not exist.
    """
    for kind in kinds or ():
        if kind not in items_mod.KINDS:
            raise ValueError(
                f"unknown kind {kind!r}; expected one of {', '.join(items_mod.KINDS)}"
            )
    hits: list[SearchHit] = []
    if want_items:
        conditions: list[str] = []
        params: list[object] = [query]
        if project:
            conditions.append("(path = ? OR instr(path, ? || '/') = 1)")
            params.extend((project, project))
        if kinds:
            conditions.append(f"kind IN ({', '.join('?' * len(kinds))})")
            params.extend(kinds)
        scope = (
            " AND key IN (SELECT key FROM item WHERE " + " AND ".join(conditions) + ")"
            if conditions else ""
        )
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
