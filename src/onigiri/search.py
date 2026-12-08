"""FTS5 search over items and notes.

The index is derived: ``rebuild`` regenerates it from the base tables, and doing
so must never change a result.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from onigiri import items as items_mod
from onigiri import memory
from onigiri.models import Item
from onigiri.query import ProjectScope, _linked_project, project_predicate, visible_task_predicate

SNIPPET = "'[', ']', '…', 12"

#: Column argument to FTS5's ``snippet()``. -1 means "the column with the most
#: matches" rather than a fixed one: pinning it to ``body`` snippeted the wrong
#: text for a query that matched only the title, which is most of them —
#: titles are what people search for.
BEST_COLUMN = -1

#: Most words of a plain-text query that reach FTS5; the rest are dropped.
MAX_TERMS = 16

#: A whole query that is one item key, as pasted or typed: ``ONI-99``, ``oni 99``, ``oni99``.
#: Without a separator the digits end the key, so ``v25`` reads as ``V-25``, never ``V2-5``.
#: Bounded so a long pasted query fails fast instead of backtracking.
_WHOLE_KEY = re.compile(r"([A-Za-z][A-Za-z0-9]{0,31}?)[\s-]{0,8}(\d{1,9})")
#: A key among other words: only the written form, so ``bug 99`` stays two words.
_KEY_IN_TEXT = re.compile(r"\b[A-Za-z][A-Za-z0-9]*-\d+\b")


def _one_line(snippet: str) -> str:
    """Collapse a snippet's whitespace runs, line breaks included, to single spaces.

    A body's line breaks would otherwise split one printed result row in two.
    """
    return " ".join(snippet.split())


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
    kinds: Sequence[str] | None = None,
    live_memory_only: bool = False,
) -> list[SearchHit]:
    """Ranked full-text search. ``rank`` is BM25 — lower is more relevant.

    ``kinds`` restricts *item* hits (notes have no kind) and, like ``project``,
    is applied in SQL before ``LIMIT`` so a filter never starves the result.
    ``live_memory_only`` drops notes whose memory is not live (proposed, stale,
    rejected, superseded), also before ``LIMIT``; notes without a memory stay.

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
        if project or closed_before:
            selected, values = project_predicate(project)
            visible, cutoff = visible_task_predicate(closed_before)
            conditions.extend((selected, visible))
            params.extend([*values, *cutoff])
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
            SearchHit("item", r["ident"], r["title"], _one_line(r["snip"]), float(r["rank"]))
            for r in rows
        ]
    if want_notes:
        conditions = []
        params = [query]
        if project:
            predicate, values = _linked_project("note", project)
            conditions.append(predicate)
            params.extend(values)
        if live_memory_only and memory.available(conn):
            conditions.append(
                "NOT EXISTS (SELECT 1 FROM memory m WHERE m.note_id = note.id"
                f" AND NOT {memory.LIVE_SQL})"
            )
        scope = (
            " AND slug IN (SELECT slug FROM note WHERE " + " AND ".join(conditions) + ")"
            if conditions else ""
        )
        params.append(limit)
        rows = conn.execute(
            f"SELECT slug AS ident, title,"
            f" snippet(note_fts, {BEST_COLUMN}, {SNIPPET}) AS snip, rank"
            " FROM note_fts WHERE note_fts MATCH ?" + scope + " ORDER BY rank LIMIT ?",
            params,
        ).fetchall()
        hits += [
            SearchHit("note", r["ident"], r["title"], _one_line(r["snip"]), float(r["rank"]))
            for r in rows
        ]
    hits.sort(key=lambda h: h.rank)
    return hits[:limit]


def terms(text: str) -> tuple[str, ...]:
    """The first :data:`MAX_TERMS` words (runs of Unicode word characters) of ``text``."""
    return tuple(re.findall(r"\w+", text)[:MAX_TERMS])


def fts_query(text: str, *, any_term: bool = False) -> str | None:
    """Plain text as an FTS5 query: every word quoted, so no word is syntax.

    Words are ANDed, or ORed when ``any_term``. ``None`` when ``text`` has no
    words — FTS5 rejects an empty query.
    """
    words = terms(text)
    if not words:
        return None
    return (" OR " if any_term else " ").join(f'"{w}"' for w in words)


def key_in(text: str) -> str | None:
    """The item key ``text`` consists of, as ``PREFIX-N`` in upper case, or None.

    A bare project key such as ``ONI`` is not one: it reads as a search word.
    """
    m = _WHOLE_KEY.fullmatch(text.strip())
    return f"{m[1].upper()}-{int(m[2])}" if m else None


def find_key(
    conn: sqlite3.Connection,
    key: str,
    *,
    project: ProjectScope = None,
    closed_before: str | None = None,
    kinds: Sequence[str] | None = None,
) -> Item | None:
    """The item whose key is ``key`` ignoring case, if it falls in the given scope.

    The scope arguments mean what they mean to :func:`search`.
    """
    selected, values = project_predicate(project)
    visible, cutoff = visible_task_predicate(closed_before)
    kind_filter = f"kind IN ({', '.join('?' * len(kinds))})" if kinds else "1=1"
    # ponytail: NOCASE skips the key index; a scan is sub-millisecond at a local store's size.
    row = conn.execute(
        f"SELECT * FROM item WHERE key = ? COLLATE NOCASE AND {selected} AND {visible}"
        f" AND {kind_filter} ORDER BY key = ? DESC LIMIT 1",
        [key, *values, *cutoff, *(kinds or ()), key],
    ).fetchone()
    return Item.from_row(row) if row else None


def search_text(
    conn: sqlite3.Connection,
    text: str,
    *,
    want_items: bool = True,
    want_notes: bool = True,
    limit: int = 20,
    project: ProjectScope = None,
    closed_before: str | None = None,
    kinds: Sequence[str] | None = None,
    live_memory_only: bool = False,
) -> list[SearchHit]:
    """:func:`search` over plain words; never raises on FTS5 syntax.

    Tries every word first; if that finds nothing and there are several words,
    retries with any word.

    Item keys in ``text`` (see :func:`key_in`; among other words, written
    ``ONI-99``) that name an item in scope come first, then the text hits for
    the other words. A query that is only a key adds the items that mention it.
    """

    def run(query: str) -> list[SearchHit]:
        return search(conn, query, want_items=want_items, want_notes=want_notes,
                      limit=limit, project=project, closed_before=closed_before,
                      kinds=kinds, live_memory_only=live_memory_only)

    def words(query_text: str, *, fallback: bool = True) -> list[SearchHit]:
        all_words = fts_query(query_text)
        if all_words is None:
            return []
        hits = run(all_words)
        if fallback and not hits and len(terms(query_text)) > 1:
            hits = run(fts_query(query_text, any_term=True) or all_words)
        return hits

    whole = key_in(text)
    written = [whole] if whole else [*dict.fromkeys(map(str.upper, _KEY_IN_TEXT.findall(text)))]
    found = [item for key in written
             if (item := find_key(conn, key, project=project, closed_before=closed_before,
                                  kinds=kinds))] if want_items else []
    if not found:
        return words(text)
    rest = _KEY_IN_TEXT.sub(" ", text)
    # A key's own words ("ONI", "99") only find what mentions it: no any-word fallback.
    hits = words(rest) if not whole and terms(rest) else words(whole or text, fallback=False)
    pinned = {item.key for item in found}
    best = hits[0].rank if hits else 0.0
    return [
        *(SearchHit("item", item.key, item.title, f"[{item.key}]", best - 1) for item in found),
        *(h for h in hits if h.kind != "item" or h.ident not in pinned),
    ][:limit]


def rebuild(conn: sqlite3.Connection) -> None:
    """Regenerate both indexes from the base tables."""
    conn.execute("INSERT INTO item_fts(item_fts) VALUES ('rebuild')")
    conn.execute("INSERT INTO note_fts(note_fts) VALUES ('rebuild')")
    conn.commit()
