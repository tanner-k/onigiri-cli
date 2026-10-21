import sqlite3

import pytest

from onigiri import docs, items, memory
from onigiri.models import Note

NOW = "2026-10-21T12:00:00"
EXCERPT = "Sessions expire after 30 minutes."


def _world(conn: sqlite3.Connection) -> Note:
    """Project AUTH, epic AUTH-1, story AUTH-2 (body holds EXCERPT), and a decision note."""
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW)
    items.create_item(conn, kind="epic", title="Login", parent_key="AUTH", at=NOW)
    items.create_item(
        conn, kind="story", title="Sessions", parent_key="AUTH-1", body=EXCERPT, at=NOW
    )
    return docs.create_note(
        conn, title="Expire sessions", body="Short sessions limit exposure.",
        kind="decision", at=NOW,
    )


def _item_id(conn: sqlite3.Connection, key: str) -> int:
    return conn.execute("SELECT id FROM item WHERE key = ?", (key,)).fetchone()["id"]


def _insert(
    conn: sqlite3.Connection, note: Note, project: str, scope: str | None = None, **cols: object
) -> None:
    """Raw-SQL memory row; replaced by the real writers in later tasks."""
    row: dict[str, object] = {
        "note_id": note.id,
        "project_id": _item_id(conn, project),
        "scope_id": None if scope is None else _item_id(conn, scope),
        "state": "current",
        "capture": "chat-approved",
        "source_type": "chat",
        "source_id": None,
        "session": "s1",
        "excerpt": EXCERPT,
        "created_by": "human",
        "created_at": NOW,
        **cols,
    }
    conn.execute(
        f"INSERT INTO memory ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
        list(row.values()),
    )
    conn.commit()


def _stale(conn: sqlite3.Connection, note: Note) -> bool:
    found = memory.get(conn, note.slug)
    assert found is not None
    return found.stale


def test_unknown_state_rejected(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _insert(conn, note, "AUTH", state="maybe")


def test_chat_source_needs_session_and_no_source_id(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _insert(conn, note, "AUTH", source_id=_item_id(conn, "AUTH-2"))
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError):
        _insert(conn, note, "AUTH", session=None)


def test_get_joins_project_scope_and_source(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    _insert(
        conn, note, "AUTH", scope="AUTH-2", capture="proposed", state="proposed",
        source_type="item", source_id=_item_id(conn, "AUTH-2"), session=None,
    )

    found = memory.get(conn, note.slug)

    assert found is not None
    assert (found.slug, found.kind, found.title) == (note.slug, "decision", "Expire sessions")
    assert found.body == "Short sessions limit exposure."
    assert (found.project, found.scope, found.source) == ("AUTH", "AUTH-2", "AUTH-2")
    assert (found.state, found.capture, found.revision) == ("proposed", "proposed", 1)
    assert found.stale is False
    assert found.reviewed_by is None and found.reviewed_at is None


def test_get_resolves_note_source_to_slug(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    source = docs.create_note(conn, title="Spec", body=EXCERPT, at=NOW)
    _insert(conn, note, "AUTH", source_type="note", source_id=source.id, session=None)

    found = memory.get(conn, note.slug)

    assert found is not None
    assert (found.scope, found.source) == (None, source.slug)
    assert found.stale is False


def test_require_raises_without_memory(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    assert memory.get(conn, note.slug) is None
    with pytest.raises(KeyError, match="no memory for note"):
        memory.require(conn, note.slug)
    _insert(conn, note, "AUTH")
    assert memory.require(conn, note.slug).slug == note.slug


def test_stale_when_excerpt_leaves_item_source(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    _insert(conn, note, "AUTH", source_type="item", source_id=_item_id(conn, "AUTH-2"),
            session=None)
    assert _stale(conn, note) is False

    revision = items.get_item(conn, "AUTH-2").revision
    items.update_item(conn, "AUTH-2", body="something else", expected_revision=revision)

    assert _stale(conn, note) is True


def test_stale_when_note_source_deleted(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    source = docs.create_note(conn, title="Spec", body=EXCERPT, at=NOW)
    _insert(conn, note, "AUTH", source_type="note", source_id=source.id, session=None)
    assert _stale(conn, note) is False

    conn.execute("DELETE FROM note WHERE id = ?", (source.id,))
    conn.commit()

    assert _stale(conn, note) is True


def test_chat_source_never_stale(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    _insert(conn, note, "AUTH", excerpt="words that appear in no record")
    assert _stale(conn, note) is False


def test_stale_check_is_literal(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    source = docs.create_note(conn, title="Spec", body="100 percent done", at=NOW)
    _insert(conn, note, "AUTH", source_type="note", source_id=source.id, session=None,
            excerpt="100%_done")
    assert _stale(conn, note) is True  # LIKE-style wildcards must not match

    docs.update_note(conn, source.slug, body="we are 100%_done ✓")
    assert _stale(conn, note) is False

    conn.execute("UPDATE memory SET excerpt = 'say \"ok\"' WHERE note_id = ?", (note.id,))
    docs.update_note(conn, source.slug, body='please say "ok" now')
    assert _stale(conn, note) is False

    docs.update_note(conn, source.slug, body='please SAY "OK" now')
    assert _stale(conn, note) is True  # case-sensitive


def test_stale_check_spans_title_and_body(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    source = docs.create_note(conn, title="Spec", body="details", at=NOW)
    _insert(conn, note, "AUTH", source_type="note", source_id=source.id, session=None,
            excerpt="Spec\ndetails")
    assert _stale(conn, note) is False


def test_live_and_pending_sql(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    _insert(conn, note, "AUTH", source_type="item", source_id=_item_id(conn, "AUTH-2"),
            session=None)

    def counts() -> tuple[int, int]:
        live = conn.execute(f"SELECT count(*) FROM memory m WHERE {memory.LIVE_SQL}").fetchone()[0]
        pending = conn.execute(
            f"SELECT count(*) FROM memory m WHERE {memory.PENDING_SQL}"
        ).fetchone()[0]
        return live, pending

    assert counts() == (1, 0)
    revision = items.get_item(conn, "AUTH-2").revision
    items.update_item(conn, "AUTH-2", body="something else", expected_revision=revision)
    assert counts() == (0, 1)  # current but stale is pending, not live
    conn.execute("UPDATE memory SET state = 'proposed'")
    assert counts() == (0, 1)
    conn.execute("UPDATE memory SET state = 'rejected'")
    assert counts() == (0, 0)


def test_get_none_without_table(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    _insert(conn, note, "AUTH")
    assert memory.available(conn) is True

    conn.execute("DROP TABLE memory")

    assert memory.available(conn) is False
    assert memory.get(conn, note.slug) is None


def test_deleting_note_deletes_memory_row(conn: sqlite3.Connection) -> None:
    note = _world(conn)
    _insert(conn, note, "AUTH")

    conn.execute("DELETE FROM note WHERE id = ?", (note.id,))
    conn.commit()

    assert conn.execute("SELECT count(*) FROM memory").fetchone()[0] == 0


def test_vocabulary() -> None:
    assert memory.KINDS == ("decision", "constraint", "lesson")
    assert memory.STATES == ("proposed", "current", "rejected", "superseded")
    assert memory.CAPTURES == ("chat-approved", "proposed")
