"""Labels — your taxonomy, flat and user-defined.

Flat on purpose (spec §4.4): the project→epic→story→task ladder already
provides structure, and a second tree in the labels would be two organizing
systems competing for the same job.

An attach is recorded as one event with ``+name``/``-name`` rather than a
field diff, because a label is a set membership, not a value that changed.
"""

from __future__ import annotations

import sqlite3

from onigiri import events, links
from onigiri.models import Label

#: Types a label may attach to. Spec §4.4 defines two join tables; a goal is an
#: outcome reached through `link`, not a thing you tag.
JOIN_TABLES: dict[str, tuple[str, str]] = {
    "item": ("item_label", "item_id"),
    "note": ("note_label", "note_id"),
}

#: How each labellable type is addressed. An item goes by ``key``, a note by
#: ``slug``. Used to look a row up when the caller already knows its type.
IDENT_COLUMNS: dict[str, str] = {"item": "key", "note": "slug"}


class LabelError(Exception):
    """A label could not be created or attached."""


def _clean(name: str) -> str:
    cleaned = " ".join(name.split()).lower()
    if not cleaned:
        raise LabelError("a label name cannot be empty")
    return cleaned


def get(conn: sqlite3.Connection, name: str) -> Label | None:
    row = conn.execute("SELECT * FROM label WHERE name = ?", (_clean(name),)).fetchone()
    return Label.from_row(row) if row else None


def list_all(conn: sqlite3.Connection) -> list[Label]:
    """Every label, alphabetical. Named ``list_all`` because ``all`` would
    shadow the builtin for the rest of this module."""
    return [Label.from_row(r) for r in conn.execute("SELECT * FROM label ORDER BY name")]


def create(conn: sqlite3.Connection, name: str, *, color: str | None = None) -> Label:
    """Create a label, or return the existing one with that name."""
    cleaned = _clean(name)
    conn.execute(
        "INSERT OR IGNORE INTO label (name, color) VALUES (?,?)", (cleaned, color)
    )
    conn.commit()
    existing = get(conn, cleaned)
    assert existing is not None
    return existing


def _target(
    conn: sqlite3.Connection, ident: str, type_: str | None = None
) -> tuple[str, int, str, str]:
    """Resolve an identifier to its join table, or refuse.

    ``type_`` skips the guess, and a caller that knows the answer should pass
    it. Slugs are unique only *within* a table, so a note and a goal can share
    one — and :func:`links.resolve` checks goals before notes, so it returns
    the goal and this refuses a note that is perfectly labellable. That is a
    500 on the notes page, not a hypothetical.

    Raises:
        KeyError: nothing of that type has this identifier.
        LabelError: the identifier names a goal, which cannot take labels.
    """
    if type_ is None:
        type_, row_id = links.resolve(conn, ident)
    elif type_ in JOIN_TABLES:
        row = conn.execute(
            f"SELECT id FROM {type_} WHERE {IDENT_COLUMNS[type_]} = ?", (ident,)
        ).fetchone()
        if row is None:
            raise KeyError(f"no {type_} with identifier {ident!r}")
        row_id = int(row["id"])
    if type_ not in JOIN_TABLES:
        raise LabelError(
            f"{ident!r} is a {type_}; only items and notes take labels"
            f" — link a goal instead"
        )
    table, column = JOIN_TABLES[type_]
    return type_, row_id, table, column


def _attribution(type_: str, ident: str) -> dict[str, str]:
    """Which event column this identifier belongs in."""
    return {"item_key": ident} if type_ == "item" else {"note_slug": ident}


def attach(
    conn: sqlite3.Connection,
    ident: str,
    name: str,
    *,
    color: str | None = None,
    type_: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Label:
    """Attach a label to an item or note, creating the label if needed.

    Re-attaching is a no-op and writes no event — nothing changed.

    Raises:
        KeyError: ``ident`` resolves to nothing.
        LabelError: ``ident`` is a goal, or ``name`` is blank.
    """
    type_, row_id, table, column = _target(conn, ident, type_)
    label = create(conn, name, color=color)
    cursor = conn.execute(
        f"INSERT OR IGNORE INTO {table} ({column}, label_id) VALUES (?,?)",
        (row_id, label.id),
    )
    if cursor.rowcount:
        events.record(
            conn, field="label", new=f"+{label.name}", actor=actor, at=at,
            **_attribution(type_, ident),
        )
    conn.commit()
    return label


def detach(
    conn: sqlite3.Connection,
    ident: str,
    name: str,
    *,
    type_: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> None:
    """Remove a label. Removing one that is not attached is a no-op."""
    type_, row_id, table, column = _target(conn, ident, type_)
    label = get(conn, name)
    if label is None:
        return
    cursor = conn.execute(
        f"DELETE FROM {table} WHERE {column} = ? AND label_id = ?", (row_id, label.id)
    )
    if cursor.rowcount:
        events.record(
            conn, field="label", new=f"-{label.name}", actor=actor, at=at,
            **_attribution(type_, ident),
        )
    conn.commit()


def for_ident(
    conn: sqlite3.Connection, ident: str, *, type_: str | None = None
) -> list[Label]:
    """Labels on one item or note, alphabetical.

    Pass ``type_`` when you already know it — see :func:`_target` for why
    guessing can pick the wrong row."""
    _, row_id, table, column = _target(conn, ident, type_)
    return [
        Label.from_row(r)
        for r in conn.execute(
            f"SELECT l.* FROM label l JOIN {table} j ON j.label_id = l.id"
            f" WHERE j.{column} = ? ORDER BY l.name",
            (row_id,),
        )
    ]
