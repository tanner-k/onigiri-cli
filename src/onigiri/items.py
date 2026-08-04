"""Item creation and reads. The four-level work hierarchy lives in one table."""

from __future__ import annotations

import sqlite3

from onigiri import events, keys
from onigiri.models import Item

KINDS: tuple[str, ...] = ("project", "epic", "story", "task")


def get_item(conn: sqlite3.Connection, key: str) -> Item | None:
    """The item with this key, or None."""
    row = conn.execute("SELECT * FROM item WHERE key = ?", (key,)).fetchone()
    return Item.from_row(row) if row else None


def require_item(conn: sqlite3.Connection, key: str) -> Item:
    """The item with this key.

    Raises:
        KeyError: if no such item exists.
    """
    it = get_item(conn, key)
    if it is None:
        raise KeyError(f"no item with key {key!r}")
    return it


def children(conn: sqlite3.Connection, key: str) -> list[Item]:
    """Direct children, ordered by position then key."""
    parent = require_item(conn, key)
    rows = conn.execute(
        "SELECT * FROM item WHERE parent_id = ? ORDER BY position, key", (parent.id,)
    ).fetchall()
    return [Item.from_row(r) for r in rows]


def create_item(
    conn: sqlite3.Connection,
    *,
    kind: str,
    title: str,
    parent_key: str | None = None,
    project_slug: str | None = None,
    body: str = "",
    type: str | None = None,
    test_target: str | None = None,
    due: str | None = None,
    priority: int = 0,
    actor: str = "human",
    at: str | None = None,
) -> Item:
    """Create an item and its ``created`` event in one transaction.

    Args:
        kind: One of :data:`KINDS`.
        parent_key: Parent item. None for a project, or for an unfiled task.
        project_slug: Key prefix. Required when ``parent_key`` is None;
            defaults to a slug of the title for projects.

    Returns:
        The created item.

    Raises:
        ValueError: unknown kind, or no way to determine the project slug.
        KeyError: ``parent_key`` names an item that does not exist.
        sqlite3.IntegrityError: the parent's kind cannot hold this kind.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}; expected one of {KINDS}")

    ts = at or keys.now()

    if parent_key is None:
        slug = project_slug or keys.slugify(title).upper()
        parent_id = None
    else:
        parent = require_item(conn, parent_key)
        slug = keys.project_of(parent.key)
        parent_id = parent.id

    key = slug if kind == "project" and parent_id is None else keys.next_key(conn, slug)
    path = keys.compute_path(conn, parent_id, key)

    conn.execute(
        "INSERT INTO item (key, kind, parent_id, path, title, body, type,"
        " test_target, priority, due, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (key, kind, parent_id, path, title, body, type, test_target, priority, due, ts, ts),
    )
    events.record(conn, field="created", new=kind, item_key=key, actor=actor, at=ts)
    conn.commit()
    return require_item(conn, key)
