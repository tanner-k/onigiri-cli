"""Relationships across items, notes, and goals.

The predicate vocabulary is closed on purpose. An agent that can invent
predicates will, and then ``relates_to``, ``related-to``, ``is_related`` and
``refs`` all mean the same thing and no query finds all four. Widening the list
is a deliberate migration, not a runtime decision.
"""

from __future__ import annotations

import sqlite3

from onigiri.models import Link

PREDICATES: tuple[str, ...] = (
    "advances", "blocks", "relates_to", "documents", "supersedes", "duplicates",
)


def resolve(conn: sqlite3.Connection, ident: str) -> tuple[str, int]:
    """Map an identifier to ``(type, row id)``.

    Item keys are checked first, then goal slugs, then note slugs.

    Raises:
        KeyError: nothing anywhere has this identifier.
    """
    for type_, table, column in (
        ("item", "item", "key"),
        ("goal", "goal", "slug"),
        ("note", "note", "slug"),
    ):
        row = conn.execute(
            f"SELECT id FROM {table} WHERE {column} = ?", (ident,)
        ).fetchone()
        if row:
            return type_, int(row["id"])
    raise KeyError(f"no item, goal, or note with identifier {ident!r}")


def create_link(
    conn: sqlite3.Connection,
    src_ident: str,
    predicate: str,
    dst_ident: str,
    *,
    at: str | None = None,
) -> Link:
    """Link two records. Re-linking the same triple is a no-op.

    Raises:
        ValueError: ``predicate`` is not in :data:`PREDICATES`.
        KeyError: either identifier does not resolve.
    """
    if predicate not in PREDICATES:
        raise ValueError(
            f"unknown predicate {predicate!r}; expected one of {PREDICATES}"
        )
    from onigiri import keys  # local import keeps the module dependency-light

    src_type, src_id = resolve(conn, src_ident)
    dst_type, dst_id = resolve(conn, dst_ident)
    conn.execute(
        "INSERT OR IGNORE INTO link"
        " (src_type,src_id,dst_type,dst_id,predicate,created_at) VALUES (?,?,?,?,?,?)",
        (src_type, src_id, dst_type, dst_id, predicate, at or keys.now()),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM link WHERE src_type=? AND src_id=? AND dst_type=?"
        " AND dst_id=? AND predicate=?",
        (src_type, src_id, dst_type, dst_id, predicate),
    ).fetchone()
    return Link.from_row(row)


def links_for(
    conn: sqlite3.Connection, ident: str, *, predicate: str | None = None
) -> list[Link]:
    """Every link touching this record, in either direction."""
    type_, id_ = resolve(conn, ident)
    sql = (
        "SELECT * FROM link WHERE ((src_type=? AND src_id=?) OR (dst_type=? AND dst_id=?))"
    )
    params: list[object] = [type_, id_, type_, id_]
    if predicate is not None:
        sql += " AND predicate = ?"
        params.append(predicate)
    return [Link.from_row(r) for r in conn.execute(sql + " ORDER BY id", params)]
