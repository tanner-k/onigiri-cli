"""Identifier allocation: clock, slugs, item keys, and materialized paths."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from datetime import UTC, datetime

_SLUG_STRIP = re.compile(r"[^a-z0-9]+")
_KEY_RE = re.compile(r"^([A-Za-z0-9]+)(?:-(\d+))?$")

# Tables that unique_slug may target. Table names cannot be parameterized in
# SQL, so this allowlist is what keeps the f-string safe.
_SLUG_TABLES = frozenset({"note", "goal"})
#: Longest base slug for a new note or goal; existing slugs are immutable and keep theirs.
_SLUG_MAX = 80


def now() -> str:
    """Current UTC time as ``YYYY-MM-DDTHH:MM:SS``."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")


def slugify(text: str) -> str:
    """Lowercase ASCII slug. Returns ``'untitled'`` when nothing survives."""
    ascii_text = (
        unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    )
    slug = _SLUG_STRIP.sub("-", ascii_text.lower()).strip("-")
    return slug or "untitled"


def _cap_slug(slug: str) -> str:
    """``slug`` cut to at most :data:`_SLUG_MAX` characters, at a word boundary if it has one."""
    if len(slug) <= _SLUG_MAX:
        return slug
    head = slug[: _SLUG_MAX + 1]
    # A slug has no leading or doubled hyphen, so cutting at a hyphen never leaves a trailing one.
    return head.rsplit("-", 1)[0] if "-" in head else head[:_SLUG_MAX]


def unique_slug(conn: sqlite3.Connection, table: str, text: str) -> str:
    """Slug for ``text`` that no row in ``table`` already uses.

    The base slug is capped at :data:`_SLUG_MAX` characters before any ``-N`` suffix.
    """
    if table not in _SLUG_TABLES:
        raise ValueError(f"unique_slug: unsupported table {table!r}")
    base = _cap_slug(slugify(text))
    candidate = base
    n = 1
    while conn.execute(f"SELECT 1 FROM {table} WHERE slug = ?", (candidate,)).fetchone():
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def project_of(key: str) -> str:
    """Project slug portion of an item key."""
    m = _KEY_RE.match(key)
    if not m:
        raise ValueError(f"malformed key: {key!r}")
    return m.group(1)


def next_key(conn: sqlite3.Connection, project_slug: str) -> str:
    """Next unused key for a project.

    One past the highest number ever issued, considering both live items and the
    event log — a retired key is never reissued, because reissuing silently
    reattaches history to the wrong item.
    """
    highest = 0
    prefix = f"{project_slug}-"
    rows = conn.execute(
        "SELECT key FROM item WHERE key LIKE ?||'%'"
        " UNION SELECT item_key FROM event WHERE item_key LIKE ?||'%'",
        (prefix, prefix),
    ).fetchall()
    for (key,) in rows:
        m = _KEY_RE.match(key or "")
        if m and m.group(1) == project_slug and m.group(2):
            highest = max(highest, int(m.group(2)))
    return f"{project_slug}-{highest + 1}"


def compute_path(
    conn: sqlite3.Connection, parent_id: int | None, key: str
) -> str:
    """Materialized ``/``-joined key chain from the root to ``key``."""
    if parent_id is None:
        return key
    row = conn.execute("SELECT path FROM item WHERE id = ?", (parent_id,)).fetchone()
    if row is None:
        raise ValueError(f"parent id {parent_id} does not exist")
    return f"{row['path']}/{key}"
