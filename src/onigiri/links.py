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
RECORD_TYPES: tuple[str, ...] = ("item", "note", "goal")


def resolve(
    conn: sqlite3.Connection, ident: str, *, type_: str
) -> tuple[str, int]:
    """Map an explicitly typed identifier to ``(type, row id)``.

    Raises:
        ValueError: ``type_`` is not a record type.
        KeyError: no record of ``type_`` has this identifier.
    """
    if type_ == "item":
        column = "key"
    elif type_ in ("note", "goal"):
        column = "slug"
    else:
        raise ValueError(
            f"unknown record type {type_!r}; expected one of {RECORD_TYPES}"
        )
    row = conn.execute(
        f"SELECT id FROM {type_} WHERE {column} = ?", (ident,)
    ).fetchone()
    if row is None:
        raise KeyError(f"no {type_} with identifier {ident!r}")
    return type_, int(row["id"])


def insert_link(
    conn: sqlite3.Connection,
    src_ident: str,
    predicate: str,
    dst_ident: str,
    *,
    src_type: str,
    dst_type: str,
    at: str | None = None,
) -> Link:
    """Link two records without committing. Re-linking the same triple is a no-op.

    Raises:
        ValueError: ``predicate`` is not in :data:`PREDICATES`.
        KeyError: either identifier does not resolve.
    """
    if predicate not in PREDICATES:
        raise ValueError(
            f"unknown predicate {predicate!r}; expected one of {PREDICATES}"
        )
    from onigiri import keys  # local import keeps the module dependency-light

    _, src_id = resolve(conn, src_ident, type_=src_type)
    _, dst_id = resolve(conn, dst_ident, type_=dst_type)
    conn.execute(
        "INSERT OR IGNORE INTO link"
        " (src_type,src_id,dst_type,dst_id,predicate,created_at) VALUES (?,?,?,?,?,?)",
        (src_type, src_id, dst_type, dst_id, predicate, at or keys.now()),
    )
    row = conn.execute(
        "SELECT * FROM link WHERE src_type=? AND src_id=? AND dst_type=?"
        " AND dst_id=? AND predicate=?",
        (src_type, src_id, dst_type, dst_id, predicate),
    ).fetchone()
    return Link.from_row(row)


def create_link(
    conn: sqlite3.Connection,
    src_ident: str,
    predicate: str,
    dst_ident: str,
    *,
    src_type: str,
    dst_type: str,
    at: str | None = None,
) -> Link:
    """Link two records. Re-linking the same triple is a no-op.

    Raises:
        ValueError: ``predicate`` is not in :data:`PREDICATES`.
        KeyError: either identifier does not resolve.
    """
    link = insert_link(
        conn, src_ident, predicate, dst_ident,
        src_type=src_type, dst_type=dst_type, at=at,
    )
    conn.commit()
    return link


def links_for(
    conn: sqlite3.Connection,
    ident: str,
    *,
    type_: str,
    predicate: str | None = None,
) -> list[Link]:
    """Every link touching this record, in either direction."""
    _, id_ = resolve(conn, ident, type_=type_)
    sql = (
        "SELECT * FROM link WHERE ((src_type=? AND src_id=?) OR (dst_type=? AND dst_id=?))"
    )
    params: list[object] = [type_, id_, type_, id_]
    if predicate is not None:
        sql += " AND predicate = ?"
        params.append(predicate)
    return [Link.from_row(r) for r in conn.execute(sql + " ORDER BY id", params)]
