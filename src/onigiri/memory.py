"""Decision memory: metadata over a note, so agents can record and recall decisions.

A memory is a ``memory`` row keyed by its note. The statement is the note's
title, the rationale its body, and the note's kind is one of :data:`KINDS`.
Staleness is never stored; :data:`STALE_SQL` computes it at read time.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from onigiri import docs, events, items, keys, links, query
from onigiri.models import Item, Note

KINDS = ("decision", "constraint", "lesson")
STATES = ("proposed", "current", "rejected", "superseded")
CAPTURES = ("chat-approved", "proposed")

#: Boolean over a ``memory`` row aliased ``m``. An item or note source is stale
#: once its ``title || char(10) || body`` no longer contains the excerpt, or the
#: source row is gone. ``instr`` is a literal, case-sensitive match, so ``%`` and
#: ``_`` in an excerpt mean themselves. A chat source is never stale.
STALE_SQL = """CASE m.source_type
  WHEN 'item' THEN NOT EXISTS (SELECT 1 FROM item s WHERE s.id = m.source_id
                               AND instr(s.title || char(10) || s.body, m.excerpt) > 0)
  WHEN 'note' THEN NOT EXISTS (SELECT 1 FROM note s WHERE s.id = m.source_id
                               AND instr(s.title || char(10) || s.body, m.excerpt) > 0)
  ELSE 0
END"""
#: The project key of a memory row aliased ``m``, derived at read time (over the aliases
#: ``p`` and ``sc``, its project and scope items): the root of the scope item's current
#: path, else the stored project's key. A scope item moved to another project (``oni mv``)
#: takes its memory along, and this is the one place that rule lives.
PROJECT_SQL = "COALESCE(substr(sc.path, 1, instr(sc.path || '/', '/') - 1), p.key)"
#: Shown by recall, context, and dashboards.
LIVE_SQL = f"(m.state = 'current' AND NOT ({STALE_SQL}))"
#: Waiting on a human: never reviewed, or reviewed but its source has moved.
PENDING_SQL = f"(m.state = 'proposed' OR (m.state = 'current' AND ({STALE_SQL})))"


@dataclass(frozen=True, slots=True)
class Memory:
    """A memory with its note's text. ``scope`` None means project-wide.

    ``source`` is the item key or note slug; None for a chat source, or when the
    source row has since been deleted (``stale`` is then True).
    """

    slug: str
    kind: str
    title: str
    body: str
    revision: int
    project: str
    scope: str | None
    state: str
    capture: str
    source_type: str
    source: str | None
    session: str | None
    excerpt: str
    stale: bool
    created_by: str
    created_at: str
    reviewed_by: str | None
    reviewed_at: str | None


#: Every read of a memory goes through this SELECT; callers append WHERE/ORDER BY.
_SELECT = f"""SELECT n.slug, n.kind, n.title, n.body, m.revision,
       {PROJECT_SQL} AS project, sc.key AS scope, m.state, m.capture, m.source_type,
       CASE m.source_type WHEN 'item' THEN si.key WHEN 'note' THEN sn.slug END AS source,
       m.session, m.excerpt, {STALE_SQL} AS stale,
       m.created_by, m.created_at, m.reviewed_by, m.reviewed_at
FROM memory m
JOIN note n ON n.id = m.note_id
JOIN item p ON p.id = m.project_id
LEFT JOIN item sc ON sc.id = m.scope_id
LEFT JOIN item si ON m.source_type = 'item' AND si.id = m.source_id
LEFT JOIN note sn ON m.source_type = 'note' AND sn.id = m.source_id"""


def _memory(row: sqlite3.Row) -> Memory:
    fields = {name: row[name] for name in Memory.__slots__}
    return Memory(**{**fields, "stale": bool(fields["stale"])})


def available(conn: sqlite3.Connection) -> bool:
    """Whether the ``memory`` table exists; a store opened read-only may predate it."""
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'memory'"
    ).fetchone() is not None


def get(conn: sqlite3.Connection, slug: str) -> Memory | None:
    """The memory on note ``slug``; None if the note has none or the table is absent."""
    if not available(conn):
        return None
    row = conn.execute(f"{_SELECT} WHERE n.slug = ?", (slug,)).fetchone()
    return _memory(row) if row else None


def require(conn: sqlite3.Connection, slug: str) -> Memory:
    """Like :func:`get`.

    Raises:
        KeyError: the note has no memory.
    """
    found = get(conn, slug)
    if found is None:
        raise KeyError(f"no memory for note {slug!r}")
    return found


def _in_project(path: str, project: str) -> bool:
    return path == project or path.startswith(f"{project}/")


def _scope_item(conn: sqlite3.Connection, project: Item, scope: str | None) -> Item | None:
    """The item a memory applies to; None when project-wide (no scope, or the project itself)."""
    if scope is None:
        return None
    found = items.require_item(conn, scope)
    if not _in_project(found.path, project.key):
        raise ValueError(f"{scope} is not in project {project.key}")
    return None if found.id == project.id else found


def _source_id(
    conn: sqlite3.Connection, project: str, source_type: str, source: str, excerpt: str
) -> int:
    """The id of a proposal's source, once it is in the project and quotes ``excerpt``."""
    if source_type == "item":
        found: Item | Note | None = items.require_item(conn, source)
        in_project = _in_project(found.path, project)
    elif source_type == "note":
        found = docs.get_note(conn, source)
        if found is None:
            raise KeyError(f"no note with slug {source!r}")
        in_project = query.related_to_project(conn, "note", found.id, project)
    else:
        raise ValueError("a proposal's source must be an item or a note")
    ref = f"{source_type}:{source}"
    if not in_project:
        raise ValueError(f"source {ref} is not in project {project}")
    if not excerpt.strip() or excerpt not in f"{found.title}\n{found.body}":
        raise ValueError(f"excerpt not found in {ref}; quote the source verbatim")
    return found.id


@contextmanager
def _immediate(conn: sqlite3.Connection) -> Iterator[None]:
    """A ``BEGIN IMMEDIATE`` transaction: commit on success, roll back and re-raise on error."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except Exception:
        conn.rollback()
        raise


@dataclass(frozen=True, slots=True)
class _Checked:
    """What :func:`_validate` resolved, for :func:`_insert`. ``scope`` None is project-wide."""

    project: Item
    scope: Item | None
    source_id: int | None


def _validate(
    conn: sqlite3.Connection,
    *,
    project: str,
    kind: str,
    title: str,
    scope: str | None,
    capture: str,
    source_type: str,
    source: str | None,
    session: str | None,
    excerpt: str,
) -> _Checked:
    """Check a new memory against the store, in the order users should hear about problems.

    It reads the database, so run it inside the transaction that will :func:`_insert`.
    A ``chat-approved`` capture needs the developer's words and a session; any other
    capture needs an item or note ``source`` in the project that quotes ``excerpt``.

    Raises:
        KeyError: the project, scope, or source does not exist.
        ValueError: any other validation in the message fails.
    """
    project_item = query.require_project(conn, project)
    if kind not in KINDS:
        raise ValueError(f"unknown memory kind {kind!r}; expected one of {', '.join(KINDS)}")
    if not title.strip():
        raise ValueError("a memory needs a statement (--title)")
    chat = capture == "chat-approved"
    if chat and (not excerpt.strip() or not (session or "").strip()):
        raise ValueError(
            "record needs the developer's words (--excerpt) and a session reference "
            "(--session); without approval evidence, use `oni memory propose`"
        )
    scope_item = _scope_item(conn, project_item, scope)
    source_id = (
        None if chat
        else _source_id(conn, project_item.key, source_type, source or "", excerpt)
    )
    return _Checked(project_item, scope_item, source_id)


def _insert(
    conn: sqlite3.Connection,
    checked: _Checked,
    *,
    kind: str,
    title: str,
    body: str,
    state: str,
    capture: str,
    source_type: str,
    session: str | None,
    excerpt: str,
    actor: str,
    ts: str,
) -> str:
    """Write the note, its ``documents`` link, the memory row, and one ``memory_state``
    event; return the note slug.

    Never begins or commits: the caller owns the transaction, so ``replace`` and
    import can run this inside theirs.
    """
    note = docs.insert_note(conn, title=title, body=body, kind=kind, actor=actor, at=ts)
    target = (checked.scope or checked.project).key
    links.insert_link(conn, note.slug, "documents", target,
                      src_type="note", dst_type="item", at=ts)
    conn.execute(
        "INSERT INTO memory (note_id, project_id, scope_id, state, capture, source_type,"
        " source_id, session, excerpt, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (note.id, checked.project.id, checked.scope.id if checked.scope else None, state,
         capture, source_type, checked.source_id, session, excerpt, actor, ts),
    )
    events.record(conn, field="memory_state", old=None, new=state, note_slug=note.slug,
                  actor=actor, at=ts)
    return note.slug


def _create(
    conn: sqlite3.Connection,
    *,
    project: str,
    kind: str,
    title: str,
    body: str,
    scope: str | None,
    state: str,
    capture: str,
    source_type: str,
    source: str | None,
    session: str | None,
    excerpt: str,
    actor: str,
    at: str | None,
) -> Memory:
    """:func:`_validate` and :func:`_insert` in one ``BEGIN IMMEDIATE`` of their own.

    Nothing is written on any failure. Callers that must share a transaction with
    other writes call the two halves themselves.
    """
    with _immediate(conn):
        checked = _validate(
            conn, project=project, kind=kind, title=title, scope=scope, capture=capture,
            source_type=source_type, source=source, session=session, excerpt=excerpt,
        )
        slug = _insert(
            conn, checked, kind=kind, title=title, body=body, state=state, capture=capture,
            source_type=source_type, session=session, excerpt=excerpt, actor=actor,
            ts=at or keys.now(),
        )
    return require(conn, slug)


def record(
    conn: sqlite3.Connection,
    *,
    project: str,
    kind: str,
    title: str,
    body: str = "",
    scope: str | None = None,
    excerpt: str,
    session: str,
    actor: str = "human",
    at: str | None = None,
) -> Memory:
    """Record a memory the developer made or approved in chat; it is ``current`` at once.

    ``excerpt`` is the developer's own words and ``session`` names the conversation,
    both kept exactly as given. ``scope`` is an item key inside ``project``; None
    means project-wide.

    Raises:
        KeyError: the project or scope does not exist.
        ValueError: the kind, statement, evidence, or scope is invalid.
    """
    return _create(
        conn, project=project, kind=kind, title=title, body=body, scope=scope,
        state="current", capture="chat-approved", source_type="chat", source=None,
        session=session, excerpt=excerpt, actor=actor, at=at,
    )


def propose(
    conn: sqlite3.Connection,
    *,
    project: str,
    kind: str,
    title: str,
    body: str = "",
    scope: str | None = None,
    source_type: str,
    source: str,
    excerpt: str,
    actor: str = "human",
    at: str | None = None,
) -> Memory:
    """Propose a memory an agent inferred; it stays ``proposed`` until a human accepts it.

    ``source`` is an item key or note slug in ``project`` and ``excerpt`` must appear
    verbatim in its ``title + "\n" + body``.

    Raises:
        KeyError: the project, scope, or source does not exist.
        ValueError: the kind, statement, source, excerpt, or scope is invalid.
    """
    return _create(
        conn, project=project, kind=kind, title=title, body=body, scope=scope,
        state="proposed", capture="proposed", source_type=source_type, source=source,
        session=None, excerpt=excerpt, actor=actor, at=at,
    )


#: verb -> (states it may act on, state it leaves the memory in)
_TRANSITIONS = {
    "accept": (("proposed",), "current"),
    "reject": (("proposed", "current"), "rejected"),
    "replace": (("current",), "superseded"),
}


def _move(
    conn: sqlite3.Connection, old: Memory, verb: str, *, expected_revision: int,
    actor: str, ts: str,
) -> None:
    """Check ``old`` against the caller's revision and the state rule, then move it.

    The revision is checked first, so a caller acting on a stale view hears about that
    before the state. Runs inside the caller's ``BEGIN IMMEDIATE``; the guarded UPDATE
    is belt and braces for a caller that forgot the lock.

    Raises:
        items.RevisionConflict: ``expected_revision`` is stale, or the row changed.
        ValueError: the memory is in a state ``verb`` cannot act on, or (accept) stale.
    """
    allowed, new_state = _TRANSITIONS[verb]
    if old.revision != expected_revision:
        raise items.RevisionConflict(
            f"stale expected_revision {expected_revision}; {old.slug} is at revision "
            f"{old.revision}"
        )
    if old.state not in allowed:
        raise ValueError(f"{old.slug} is {old.state}; cannot {verb} it")
    if verb == "accept" and old.stale:
        raise ValueError(
            f"{old.slug}'s source no longer contains its excerpt; "
            "reject it or propose it again"
        )
    moved = conn.execute(
        "UPDATE memory SET state = ?, revision = revision + 1, reviewed_by = ?,"
        " reviewed_at = ? WHERE note_id = (SELECT id FROM note WHERE slug = ?)"
        " AND revision = ?",
        (new_state, actor, ts, old.slug, expected_revision),
    )
    if moved.rowcount != 1:
        raise items.RevisionConflict(f"{old.slug} changed concurrently")
    events.record(conn, field="memory_state", old=old.state, new=new_state,
                  note_slug=old.slug, actor=actor, at=ts)


def _review(
    conn: sqlite3.Connection, slug: str, verb: str, *, expected_revision: int,
    actor: str, at: str | None,
) -> Memory:
    """``accept`` and ``reject``: one :func:`_move` in one ``BEGIN IMMEDIATE``."""
    with _immediate(conn):
        _move(conn, require(conn, slug), verb, expected_revision=expected_revision,
              actor=actor, ts=at or keys.now())
    return require(conn, slug)


def accept(
    conn: sqlite3.Connection, slug: str, *, expected_revision: int, actor: str = "human",
    at: str | None = None,
) -> Memory:
    """Accept a proposal: ``proposed`` becomes ``current``, and ``actor`` is the reviewer.

    Raises:
        KeyError: the note has no memory.
        items.RevisionConflict: ``expected_revision`` is not the memory's revision.
        ValueError: the memory is not ``proposed``, or its source no longer contains
            the excerpt.
    """
    return _review(conn, slug, "accept", expected_revision=expected_revision,
                   actor=actor, at=at)


def reject(
    conn: sqlite3.Connection, slug: str, *, expected_revision: int, actor: str = "human",
    at: str | None = None,
) -> Memory:
    """Reject a ``proposed`` or ``current`` memory; it stays on record as ``rejected``.

    Raises:
        KeyError: the note has no memory.
        items.RevisionConflict: ``expected_revision`` is not the memory's revision.
        ValueError: the memory is already rejected or superseded.
    """
    return _review(conn, slug, "reject", expected_revision=expected_revision,
                   actor=actor, at=at)


def replace(
    conn: sqlite3.Connection,
    slug: str,
    *,
    expected_revision: int,
    title: str,
    body: str = "",
    excerpt: str,
    session: str,
    actor: str = "human",
    at: str | None = None,
) -> Memory:
    """Supersede a ``current`` memory with a chat-approved one; return the new memory.

    The new memory keeps the old one's project, scope, and kind, and gets a
    ``supersedes`` link to it. The supersede, the new memory, and the link share one
    ``BEGIN IMMEDIATE``, so two concurrent replacements cannot both win: the loser
    sees the bumped revision and writes nothing.

    Raises:
        KeyError: the note has no memory.
        items.RevisionConflict: ``expected_revision`` is not the memory's revision.
        ValueError: the statement, excerpt, or session is invalid (as for
            :func:`record`), or the memory is not ``current``.
    """
    ts = at or keys.now()
    with _immediate(conn):
        old = require(conn, slug)
        # Input errors outrank revision and state errors, as for `record`.
        checked = _validate(
            conn, project=old.project, kind=old.kind, title=title, scope=old.scope,
            capture="chat-approved", source_type="chat", source=None, session=session,
            excerpt=excerpt,
        )
        _move(conn, old, "replace", expected_revision=expected_revision, actor=actor, ts=ts)
        new_slug = _insert(
            conn, checked, kind=old.kind, title=title, body=body, state="current",
            capture="chat-approved", source_type="chat", session=session, excerpt=excerpt,
            actor=actor, ts=ts,
        )
        links.insert_link(conn, new_slug, "supersedes", slug,
                          src_type="note", dst_type="note", at=ts)
    return require(conn, new_slug)


@dataclass(frozen=True, slots=True)
class ImportResult:
    """What :func:`import_notes` did: slugs it proposed, and ``(slug, reason)`` it left alone."""

    imported: list[str]
    skipped: list[tuple[str, str]]


#: Items a note is directly linked to, in either direction (the note-to-project rule of
#: ``query._linked_project``), with the note's id as ``:n``.
_LINKED_ITEMS = """SELECT DISTINCT i.id, i.path FROM item i JOIN link l ON
  ((l.src_type = 'note' AND l.src_id = :n AND l.dst_type = 'item' AND l.dst_id = i.id)
   OR (l.dst_type = 'note' AND l.dst_id = :n AND l.src_type = 'item' AND l.src_id = i.id))"""


def _propose_note(
    conn: sqlite3.Connection, note: sqlite3.Row, *, actor: str, ts: str
) -> str | None:
    """Propose ``note`` itself as a memory of the one project it is linked to.

    Returns why it was left alone, or None once its ``memory`` row and event are written.
    The memory applies to the single item the note is linked to, unless that is the
    project (or the note is linked to several items): then it is project-wide.
    """
    if not note["title"].strip():
        return "has no title"
    linked = conn.execute(_LINKED_ITEMS, {"n": note["id"]}).fetchall()
    projects = sorted({row["path"].split("/")[0] for row in linked})
    if not projects:
        return "not linked to a project"
    if len(projects) > 1:
        return f"linked to several projects: {', '.join(projects)}"
    project = projects[0]
    scope = linked[0] if len(linked) == 1 and linked[0]["path"] != project else None
    project_id = conn.execute("SELECT id FROM item WHERE key = ?", (project,)).fetchone()["id"]
    conn.execute(
        "INSERT INTO memory (note_id, project_id, scope_id, state, capture, source_type,"
        " source_id, excerpt, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (note["id"], project_id, scope["id"] if scope else None, "proposed", "proposed",
         "note", note["id"], note["title"], actor, ts),
    )
    events.record(conn, field="memory_state", old=None, new="proposed",
                  note_slug=note["slug"], actor=actor, at=ts)
    return None


def import_notes(
    conn: sqlite3.Connection, *, actor: str = "human", at: str | None = None
) -> ImportResult:
    """Propose every decision, constraint, and lesson note that is not yet a memory.

    Each note is its own source and its title its excerpt, so nothing is stale until
    someone edits the title. A note must be linked to items of exactly one project; the
    rest are skipped with a reason. No note or link is created, and everything runs in one
    ``BEGIN IMMEDIATE``, so a second run imports nothing new.
    """
    ts = at or keys.now()
    imported: list[str] = []
    skipped: list[tuple[str, str]] = []
    with _immediate(conn):
        candidates = conn.execute(
            "SELECT n.id, n.slug, n.title FROM note n"
            f" WHERE n.kind IN ({', '.join('?' * len(KINDS))})"
            " AND NOT EXISTS (SELECT 1 FROM memory m WHERE m.note_id = n.id) ORDER BY n.slug",
            KINDS,
        ).fetchall()
        for note in candidates:
            reason = _propose_note(conn, note, actor=actor, ts=ts)
            if reason is None:
                imported.append(note["slug"])
            else:
                skipped.append((note["slug"], reason))
    return ImportResult(imported, skipped)


#: What ``oni memory ls --state`` and :func:`count` accept: the two derived views, then each state.
LIST_FILTERS = ("live", "pending", *STATES)
_VIEWS = {"live": LIVE_SQL, "pending": PENDING_SQL}


def _where(project: query.ProjectScope, state: str | None) -> tuple[str, list[object]]:
    """A WHERE body over the aliases ``m``, ``p``, ``sc`` for a project scope and a state filter.

    Raises:
        ValueError: ``state`` is neither None nor one of :data:`LIST_FILTERS`.
    """
    scope, params = query.project_predicate(project, PROJECT_SQL)
    if state is None:
        return scope, params
    if state in _VIEWS:
        return f"{scope} AND {_VIEWS[state]}", params
    if state not in STATES:
        raise ValueError(
            f"unknown memory state {state!r}; expected one of {', '.join(LIST_FILTERS)}"
        )
    return f"{scope} AND m.state = ?", [*params, state]


def _page(
    conn: sqlite3.Connection, where: str, params: list[object], limit: int
) -> tuple[list[Memory], bool]:
    """The newest ``limit`` memories matching ``where``, and whether more matched."""
    rows = conn.execute(
        f"{_SELECT} WHERE {where} ORDER BY m.created_at DESC, n.slug LIMIT ?",
        [*params, limit + 1],
    ).fetchall()
    return [_memory(row) for row in rows[:limit]], len(rows) > limit


def list_memories(
    conn: sqlite3.Connection,
    project: str | None = None,
    *,
    state: str | None = None,
    limit: int = 50,
) -> tuple[list[Memory], bool]:
    """Memories newest first, then by slug, as ``(rows, truncated)``.

    ``project`` None means every project. ``state`` None means every state; otherwise
    it is one of :data:`LIST_FILTERS`. Without the ``memory`` table, nothing.

    Raises:
        KeyError: ``project`` does not exist.
        ValueError: ``project`` is not a project, or ``state`` is unknown.
    """
    if not available(conn):
        return [], False
    if project is not None:
        query.require_project(conn, project)
    where, params = _where(project, state)
    return _page(conn, where, params, limit)


def count(
    conn: sqlite3.Connection, *, project: query.ProjectScope = None, state: str
) -> int:
    """How many memories match, with no limit; ``state`` is one of :data:`LIST_FILTERS`.

    ``project`` is a key, a sequence of keys, or None for every project. Without the
    ``memory`` table, 0.

    Raises:
        ValueError: ``state`` is unknown.
    """
    if not available(conn):
        return 0
    where, params = _where(project, state)
    return conn.execute(
        "SELECT count(*) FROM memory m JOIN item p ON p.id = m.project_id"
        f" LEFT JOIN item sc ON sc.id = m.scope_id WHERE {where}",
        params,
    ).fetchone()[0]


def applicable(
    conn: sqlite3.Connection, key: str, *, limit: int
) -> tuple[list[Memory], bool]:
    """Live memories that govern ``key``, newest first, as ``(rows, truncated)``.

    They are in ``key``'s project and are project-wide, or apply to ``key`` itself or
    to one of its ancestors. Without the ``memory`` table, nothing.

    Raises:
        KeyError: ``key`` does not exist.
    """
    if not available(conn):
        return [], False
    path = items.require_item(conn, key).path
    return _page(
        conn,
        f"{PROJECT_SQL} = ? AND {LIVE_SQL}"
        " AND (m.scope_id IS NULL OR sc.path = ? OR instr(?, sc.path || '/') = 1)",
        [path.split("/")[0], path, path],
        limit,
    )


def pending_under(
    conn: sqlite3.Connection, key: str, *, limit: int
) -> tuple[list[Memory], bool]:
    """Pending memories at ``key`` or below it, newest first, as ``(rows, truncated)``.

    A memory sits where it applies: at its scope item, or at the project when it is
    project-wide. Without the ``memory`` table, nothing.

    Raises:
        KeyError: ``key`` does not exist.
    """
    if not available(conn):
        return [], False
    path = items.require_item(conn, key).path
    return _page(
        conn,
        f"{PENDING_SQL} AND (COALESCE(sc.path, p.path) = ?"
        " OR instr(COALESCE(sc.path, p.path), ? || '/') = 1)",
        [path, path],
        limit,
    )
