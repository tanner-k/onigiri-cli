import sqlite3

import pytest

from onigiri import docs, events, items, links, memory, search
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


def _bill(conn: sqlite3.Connection) -> None:
    """A second project, BILL, with epic BILL-1."""
    items.create_item(conn, kind="project", title="Billing", project_slug="BILL", at=NOW)
    items.create_item(conn, kind="epic", title="Invoices", parent_key="BILL", at=NOW,
                      body="Invoices are net 30.")


def _record(conn: sqlite3.Connection, **overrides: object) -> memory.Memory:
    args: dict[str, object] = {
        "project": "AUTH", "kind": "decision", "title": "Rotate refresh tokens",
        "excerpt": "ship it", "session": "S1", "at": NOW,
    }
    return memory.record(conn, **{**args, **overrides})  # type: ignore[arg-type]


def _propose(conn: sqlite3.Connection, **overrides: object) -> memory.Memory:
    args: dict[str, object] = {
        "project": "AUTH", "kind": "constraint", "title": "Sessions are short",
        "source_type": "item", "source": "AUTH-2", "excerpt": EXCERPT, "at": NOW,
    }
    return memory.propose(conn, **{**args, **overrides})  # type: ignore[arg-type]


def _counts(conn: sqlite3.Connection) -> tuple[int, int, int, int]:
    return tuple(  # type: ignore[return-value]
        conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in ("note", "link", "memory", "event")
    )


def _documents(conn: sqlite3.Connection, slug: str) -> list[tuple[str, str]]:
    """The (note, item) ends of the note's outgoing ``documents`` links."""
    return [
        (slug, row["key"]) for row in conn.execute(
            "SELECT i.key FROM link l JOIN note n ON l.src_type = 'note' AND l.src_id = n.id"
            " JOIN item i ON l.dst_type = 'item' AND l.dst_id = i.id"
            " WHERE n.slug = ? AND l.predicate = 'documents'", (slug,))
    ]


def test_record_creates_current_chat_approved_memory(conn: sqlite3.Connection) -> None:
    _world(conn)
    excerpt = "  we ship  Friday \n"

    found = _record(conn, body="Short lived.", excerpt=excerpt, actor="agent:claude")

    assert (found.state, found.capture, found.source_type) == ("current", "chat-approved", "chat")
    assert (found.session, found.revision, found.source) == ("S1", 1, None)
    assert found.excerpt == excerpt  # never stripped or normalized
    assert (found.kind, found.body, found.scope) == ("decision", "Short lived.", None)
    assert (found.created_by, found.created_at, found.reviewed_at) == ("agent:claude", NOW, None)
    assert _documents(conn, found.slug) == [(found.slug, "AUTH")]
    events = conn.execute(
        "SELECT old, new, actor FROM event WHERE note_slug = ? AND field = 'memory_state'",
        (found.slug,),
    ).fetchall()
    assert [tuple(e) for e in events] == [(None, "current", "agent:claude")]


def test_record_scoped_links_to_scope_item(conn: sqlite3.Connection) -> None:
    _world(conn)

    found = _record(conn, scope="AUTH-2")

    assert found.scope == "AUTH-2"
    assert _documents(conn, found.slug) == [(found.slug, "AUTH-2")]


@pytest.mark.parametrize("excerpt, session", [("", "S1"), ("  ", "S1"), ("x", ""), ("x", "  ")])
def test_record_without_evidence_is_refused(
    conn: sqlite3.Connection, excerpt: str, session: str
) -> None:
    _world(conn)
    before = _counts(conn)

    with pytest.raises(ValueError, match="--excerpt"):
        _record(conn, excerpt=excerpt, session=session)

    assert _counts(conn) == before


def test_record_rejects_unknown_kind_and_foreign_scope(conn: sqlite3.Connection) -> None:
    _world(conn)
    _bill(conn)
    before = _counts(conn)

    with pytest.raises(ValueError, match="unknown memory kind 'idea'"):
        _record(conn, kind="idea")
    with pytest.raises(ValueError, match="BILL-1 is not in project AUTH"):
        _record(conn, scope="BILL-1")

    assert _counts(conn) == before


def test_record_rejects_bad_project_title_and_unknown_scope(conn: sqlite3.Connection) -> None:
    _world(conn)

    with pytest.raises(KeyError):
        _record(conn, project="NOPE")
    with pytest.raises(ValueError, match="not a project"):
        _record(conn, project="AUTH-2")
    with pytest.raises(ValueError, match="needs a statement"):
        _record(conn, title="  ")
    with pytest.raises(KeyError):
        _record(conn, scope="AUTH-99")


def test_propose_requires_verbatim_excerpt(conn: sqlite3.Connection) -> None:
    _world(conn)
    before = _counts(conn)

    for excerpt in (EXCERPT.lower(), "", "  "):
        with pytest.raises(ValueError, match="excerpt not found in item:AUTH-2"):
            _propose(conn, excerpt=excerpt)

    assert _counts(conn) == before


def test_propose_rejects_source_in_other_project(conn: sqlite3.Connection) -> None:
    _world(conn)
    _bill(conn)
    billing_note = docs.create_note(conn, title="Billing spec", body="Net 30.", at=NOW)
    links.create_link(conn, billing_note.slug, "documents", "BILL-1",
                      src_type="note", dst_type="item")
    before = _counts(conn)

    with pytest.raises(ValueError, match="source item:BILL-1 is not in project AUTH"):
        _propose(conn, source="BILL-1", excerpt="Invoices are net 30.")
    with pytest.raises(ValueError, match=f"source note:{billing_note.slug} is not in project AUTH"):
        _propose(conn, source_type="note", source=billing_note.slug, excerpt="Net 30.")

    assert _counts(conn) == before


def test_propose_rejects_unusable_source(conn: sqlite3.Connection) -> None:
    _world(conn)
    goal = docs.create_goal(conn, title="Ship", at=NOW)

    for source_type in ("goal", "chat"):
        with pytest.raises(ValueError, match="source must be an item or a note"):
            _propose(conn, source_type=source_type, source=goal.slug)
    with pytest.raises(KeyError):
        _propose(conn, source="AUTH-99")
    with pytest.raises(KeyError):
        _propose(conn, source_type="note", source="no-such-note")


def test_propose_creates_pending_proposal(conn: sqlite3.Connection) -> None:
    _world(conn)

    found = _propose(conn, scope="AUTH-2", actor="agent:claude")

    assert (found.state, found.capture, found.source_type) == ("proposed", "proposed", "item")
    assert (found.source, found.session, found.revision) == ("AUTH-2", None, 1)
    assert (found.excerpt, found.scope, found.stale) == (EXCERPT, "AUTH-2", False)
    assert _documents(conn, found.slug) == [(found.slug, "AUTH-2")]
    events = conn.execute(
        "SELECT old, new, actor FROM event WHERE note_slug = ? AND field = 'memory_state'",
        (found.slug,),
    ).fetchall()
    assert [tuple(e) for e in events] == [(None, "proposed", "agent:claude")]


def test_propose_from_note_in_project(conn: sqlite3.Connection) -> None:
    _world(conn)
    spec = docs.create_note(conn, title="Spec", body="Tokens rotate hourly.", at=NOW)
    links.create_link(conn, spec.slug, "documents", "AUTH-2", src_type="note", dst_type="item")

    found = _propose(conn, source_type="note", source=spec.slug, excerpt="rotate hourly")

    assert (found.source_type, found.source, found.state) == ("note", spec.slug, "proposed")


def _fail_link(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("write failed")

    monkeypatch.setattr(links, "insert_link", boom)


def _fail_memory_event(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the ``memory_state`` event, after the note, link, and memory row are written."""
    real = events.record

    def flaky(conn: sqlite3.Connection, *, field: str, **kwargs: object) -> None:
        if field == "memory_state":
            raise RuntimeError("write failed")
        real(conn, field=field, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(events, "record", flaky)


@pytest.mark.parametrize("fail", [_fail_link, _fail_memory_event])
@pytest.mark.parametrize("write", ["record", "propose"])
def test_write_is_atomic(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch, fail, write: str
) -> None:
    _world(conn)
    before = _counts(conn)
    fail(monkeypatch)

    with pytest.raises(RuntimeError, match="write failed"):
        (_record if write == "record" else _propose)(conn, title="Atomic title")

    assert _counts(conn) == before
    assert conn.execute("SELECT 1 FROM note WHERE title = 'Atomic title'").fetchone() is None
    assert not conn.in_transaction


def test_record_applies_to_project_key_is_project_wide(conn: sqlite3.Connection) -> None:
    _world(conn)

    found = _record(conn, scope="AUTH")

    assert found.scope is None
    assert _documents(conn, found.slug) == [(found.slug, "AUTH")]


def test_halves_run_inside_a_callers_transaction(conn: sqlite3.Connection) -> None:
    """``_validate`` + ``_insert`` never begin or commit, so a caller's rollback undoes them."""
    _world(conn)
    before = _counts(conn)
    fields = {"kind": "decision", "title": "Shared txn", "capture": "chat-approved",
              "source_type": "chat", "session": "S1", "excerpt": "ship it"}

    conn.execute("BEGIN IMMEDIATE")
    checked = memory._validate(conn, project="AUTH", scope="AUTH-2", source=None, **fields)
    slug = memory._insert(conn, checked, body="", state="current", actor="human", ts=NOW,
                          **fields)
    assert memory.get(conn, slug) is not None
    assert conn.in_transaction
    conn.rollback()

    assert _counts(conn) == before


def test_memory_note_found_by_project_search(conn: sqlite3.Connection) -> None:
    _world(conn)
    _bill(conn)
    found = _record(conn)

    hits = search.search_text(conn, "refresh", project="AUTH")

    assert [h.ident for h in hits] == [found.slug]
    assert search.search_text(conn, "refresh", project="BILL") == []
