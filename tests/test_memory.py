import sqlite3

import pytest

from onigiri import db, docs, events, items, links, memory, search
from onigiri.models import Note

NOW = "2026-10-21T12:00:00"
LATER = "2026-10-22T09:00:00"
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
    with pytest.raises(sqlite3.IntegrityError, match=r"source_id IS NULL"):
        _insert(conn, note, "AUTH", source_id=_item_id(conn, "AUTH-2"))
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match=r"session IS NOT NULL"):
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


def _state_events(conn: sqlite3.Connection, slug: str) -> list[tuple[str | None, str]]:
    return [
        (row["old"], row["new"]) for row in conn.execute(
            "SELECT old, new FROM event WHERE field = 'memory_state' AND note_slug = ?"
            " ORDER BY id", (slug,))
    ]


def _replace(conn: sqlite3.Connection, slug: str, **overrides: object) -> memory.Memory:
    args: dict[str, object] = {
        "expected_revision": 1, "title": "Rotate on every use", "excerpt": "use it",
        "session": "S2", "at": LATER,
    }
    return memory.replace(conn, slug, **{**args, **overrides})  # type: ignore[arg-type]


def test_accept_increments_revision_and_records_reviewer(conn: sqlite3.Connection) -> None:
    _world(conn)
    proposed = _propose(conn)

    accepted = memory.accept(conn, proposed.slug, expected_revision=1, actor="human:tanner",
                             at=LATER)

    assert (accepted.state, accepted.revision) == ("current", 2)
    assert (accepted.reviewed_by, accepted.reviewed_at) == ("human:tanner", LATER)
    assert _state_events(conn, proposed.slug) == [(None, "proposed"), ("proposed", "current")]
    assert not conn.in_transaction


def test_stale_expected_revision_is_conflict(conn: sqlite3.Connection) -> None:
    _world(conn)
    proposed = _propose(conn)

    with pytest.raises(items.RevisionConflict, match="is at revision 1"):
        memory.accept(conn, proposed.slug, expected_revision=5)

    after = memory.require(conn, proposed.slug)
    assert (after.state, after.revision) == ("proposed", 1)


def test_move_guard_catches_a_row_that_changed_after_it_was_read(
    conn: sqlite3.Connection,
) -> None:
    _world(conn)
    proposed = _propose(conn)
    snapshot = memory.require(conn, proposed.slug)
    conn.execute("UPDATE memory SET revision = revision + 1")
    conn.commit()

    with pytest.raises(items.RevisionConflict, match="changed concurrently"):
        with memory._immediate(conn):
            memory._move(conn, snapshot, "reject", expected_revision=snapshot.revision,
                         actor="human", ts=LATER)

    after = memory.require(conn, proposed.slug)
    assert (after.state, after.revision) == ("proposed", 2)
    assert _state_events(conn, proposed.slug) == [(None, "proposed")]
    assert not conn.in_transaction


def test_unknown_slug_is_key_error(conn: sqlite3.Connection) -> None:
    _world(conn)

    with pytest.raises(KeyError, match="no memory"):
        memory.reject(conn, "nope", expected_revision=1)
    assert not conn.in_transaction


def test_state_rules(conn: sqlite3.Connection) -> None:
    _world(conn)
    current = _record(conn)
    proposed = _propose(conn)
    old = _record(conn, title="Old rule")
    _replace(conn, old.slug)

    with pytest.raises(ValueError, match="is current; cannot accept it"):
        memory.accept(conn, current.slug, expected_revision=1)
    with pytest.raises(ValueError, match="is superseded; cannot reject it"):
        memory.reject(conn, old.slug, expected_revision=2)
    with pytest.raises(ValueError, match="is proposed; cannot replace it"):
        _replace(conn, proposed.slug)

    assert memory.require(conn, proposed.slug).revision == 1
    assert not conn.in_transaction


def test_accept_refuses_stale_proposal(conn: sqlite3.Connection) -> None:
    _world(conn)
    proposed = _propose(conn)
    items.update_item(conn, "AUTH-2", body="Sessions never expire.", expected_revision=1)

    with pytest.raises(ValueError, match="no longer contains"):
        memory.accept(conn, proposed.slug, expected_revision=1)

    assert memory.require(conn, proposed.slug).state == "proposed"


def test_reject_proposal_and_current_recorded_decision(conn: sqlite3.Connection) -> None:
    _world(conn)
    proposed = _propose(conn)
    current = _record(conn)

    first = memory.reject(conn, proposed.slug, expected_revision=1, actor="human:t", at=LATER)
    second = memory.reject(conn, current.slug, expected_revision=1, at=LATER)

    assert (first.state, first.revision, first.reviewed_by) == ("rejected", 2, "human:t")
    assert (second.state, second.revision) == ("rejected", 2)
    assert _state_events(conn, current.slug) == [(None, "current"), ("current", "rejected")]


def test_replace_supersedes_atomically(conn: sqlite3.Connection) -> None:
    _world(conn)
    old = _record(conn, scope="AUTH-2", kind="constraint")

    new = _replace(conn, old.slug, body="Reuse is a replay risk.", actor="human:t")

    assert new.slug != old.slug
    assert (new.state, new.revision, new.capture) == ("current", 1, "chat-approved")
    assert (new.project, new.scope, new.kind) == ("AUTH", "AUTH-2", "constraint")
    assert (new.title, new.body, new.excerpt, new.session) == (
        "Rotate on every use", "Reuse is a replay risk.", "use it", "S2")
    assert (new.created_by, new.created_at) == ("human:t", LATER)
    gone = memory.require(conn, old.slug)
    assert (gone.state, gone.revision, gone.reviewed_by, gone.reviewed_at) == (
        "superseded", 2, "human:t", LATER)
    assert [
        (row["src"], row["dst"]) for row in conn.execute(
            "SELECT s.slug AS src, d.slug AS dst FROM link l"
            " JOIN note s ON l.src_type = 'note' AND l.src_id = s.id"
            " JOIN note d ON l.dst_type = 'note' AND l.dst_id = d.id"
            " WHERE l.predicate = 'supersedes'")
    ] == [(new.slug, old.slug)]
    assert _documents(conn, old.slug) == [(old.slug, "AUTH-2")]
    assert _documents(conn, new.slug) == [(new.slug, "AUTH-2")]
    assert _state_events(conn, old.slug) == [(None, "current"), ("current", "superseded")]
    assert _state_events(conn, new.slug) == [(None, "current")]


@pytest.mark.parametrize("overrides, match", [
    ({"title": " "}, "needs a statement"),
    ({"excerpt": ""}, "--excerpt"),
    ({"session": " "}, "--session"),
])
def test_replace_validates_like_record_before_the_revision(
    conn: sqlite3.Connection, overrides: dict[str, object], match: str
) -> None:
    _world(conn)
    old = _record(conn)
    before = _counts(conn)

    with pytest.raises(ValueError, match=match) as err:
        _replace(conn, old.slug, expected_revision=9, **overrides)

    assert not isinstance(err.value, items.RevisionConflict)
    assert _counts(conn) == before
    assert not conn.in_transaction


def test_replace_is_atomic(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _world(conn)
    old = _record(conn)
    before = _counts(conn)
    real = links.insert_link

    def boom(c: sqlite3.Connection, src: str, predicate: str, *args: object, **kw: object):
        if predicate == "supersedes":
            raise RuntimeError("write failed")
        return real(c, src, predicate, *args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(links, "insert_link", boom)

    with pytest.raises(RuntimeError, match="write failed"):
        _replace(conn, old.slug, title="Atomic title")

    assert _counts(conn) == before
    assert memory.require(conn, old.slug).state == "current"
    assert conn.execute("SELECT 1 FROM note WHERE title = 'Atomic title'").fetchone() is None
    assert not conn.in_transaction


def test_concurrent_replace_one_wins_no_orphans(
    conn: sqlite3.Connection, tmp_path
) -> None:
    _world(conn)
    old = _record(conn)
    other = db.connect(tmp_path / "test.db")
    try:
        assert memory.require(other, old.slug).revision == 1
        winner = _replace(conn, old.slug, title="A wins")

        with pytest.raises(items.RevisionConflict, match="is at revision 2"):
            _replace(other, old.slug, title="B loses")
    finally:
        other.close()

    assert [
        (row["slug"], row["state"]) for row in conn.execute(
            "SELECT n.slug, m.state FROM memory m JOIN note n ON n.id = m.note_id"
            " ORDER BY m.note_id")
    ] == [(old.slug, "superseded"), (winner.slug, "current")]
    assert conn.execute("SELECT count(*) FROM link WHERE predicate = 'supersedes'"
                        ).fetchone()[0] == 1
    assert conn.execute("SELECT 1 FROM note WHERE title = 'B loses'").fetchone() is None


def test_stale_current_memory_leaves_live_and_enters_pending(conn: sqlite3.Connection) -> None:
    _world(conn)
    made = memory.accept(conn, _propose(conn).slug, expected_revision=1)
    assert memory.count(conn, state="live") == 1
    assert memory.count(conn, state="pending") == 0

    items.update_item(conn, "AUTH-2", body="Sessions never expire.", expected_revision=1)

    assert memory.count(conn, state="live") == 0
    assert memory.count(conn, state="pending") == 1
    pending, truncated = memory.list_memories(conn, state="pending")
    assert [(m.slug, m.state, m.stale) for m in pending] == [(made.slug, "current", True)]
    assert truncated is False
    assert memory.list_memories(conn, state="live") == ([], False)


def test_superseded_and_rejected_are_not_live(conn: sqlite3.Connection) -> None:
    _world(conn)
    rejected = memory.reject(conn, _record(conn, title="Dropped").slug, expected_revision=1)
    old = _record(conn, title="Old rule")
    new = _replace(conn, old.slug)

    def slugs(state: str) -> list[str]:
        return [m.slug for m in memory.list_memories(conn, state=state)[0]]

    assert slugs("rejected") == [rejected.slug]
    assert slugs("superseded") == [old.slug]
    assert slugs("live") == [new.slug]
    assert slugs("pending") == []
    assert memory.count(conn, state="live") == 1
    assert memory.count(conn, state="superseded") == 1


def _tree(conn: sqlite3.Connection) -> str:
    """AUTH-1 > AUTH-2 > AUTH-3 (task), a sibling story AUTH-4 under AUTH-1, and BILL."""
    _world(conn)
    items.create_item(conn, kind="task", title="Expiry", parent_key="AUTH-2", at=NOW)
    items.create_item(conn, kind="story", title="Logout", parent_key="AUTH-1", at=NOW)
    _bill(conn)
    return "AUTH-3"


def test_applicable_follows_scope_ancestry(conn: sqlite3.Connection) -> None:
    task = _tree(conn)
    wide = _record(conn, title="Project-wide", scope="AUTH", at="2026-10-21T01:00:00")
    epic = _record(conn, title="Epic rule", scope="AUTH-1", at="2026-10-21T02:00:00")
    story = _record(conn, title="Story rule", scope="AUTH-2", at="2026-10-21T03:00:00")
    _record(conn, title="Sibling story", scope="AUTH-4")
    _record(conn, title="Billing", project="BILL")
    _propose(conn, title="Not reviewed", scope="AUTH-2")

    found, truncated = memory.applicable(conn, task, limit=10)

    assert [m.slug for m in found] == [story.slug, epic.slug, wide.slug]  # newest first
    assert truncated is False
    own = _record(conn, title="Task rule", scope=task)
    assert [m.slug for m in memory.applicable(conn, task, limit=10)[0]][0] == own.slug
    assert [m.slug for m in memory.applicable(conn, "AUTH-1", limit=10)[0]] == [
        epic.slug, wide.slug]
    assert [m.slug for m in memory.applicable(conn, "AUTH", limit=10)[0]] == [wide.slug]


def test_applicable_truncates_and_rejects_unknown_key(conn: sqlite3.Connection) -> None:
    _world(conn)
    for n in range(3):
        _record(conn, title=f"Rule {n}", at=f"2026-10-21T0{n}:00:00")

    found, truncated = memory.applicable(conn, "AUTH-2", limit=2)

    assert [m.title for m in found] == ["Rule 2", "Rule 1"] and truncated is True
    with pytest.raises(KeyError):
        memory.applicable(conn, "AUTH-99", limit=2)


def test_pending_under_subtree(conn: sqlite3.Connection) -> None:
    _tree(conn)
    scoped = _propose(conn, scope="AUTH-2")
    wide = _propose(conn, title="Project-wide proposal", at=LATER)
    _record(conn, title="Live, not pending", scope="AUTH-2")

    def under(key: str) -> list[str]:
        return [m.slug for m in memory.pending_under(conn, key, limit=10)[0]]

    assert under("AUTH") == [wide.slug, scoped.slug]
    assert under("AUTH-1") == [scoped.slug]
    assert under("AUTH-2") == [scoped.slug]
    assert under("AUTH-3") == []
    assert under("AUTH-4") == []
    assert under("BILL") == []
    with pytest.raises(KeyError):
        memory.pending_under(conn, "AUTH-99", limit=10)


def test_pending_under_includes_stale_current_and_truncates(conn: sqlite3.Connection) -> None:
    _world(conn)
    stale = memory.accept(conn, _propose(conn, scope="AUTH-2").slug, expected_revision=1)
    _propose(conn, title="Second", scope="AUTH-2", at=LATER)
    items.update_item(conn, "AUTH-2", body="Gone.", expected_revision=1)

    found, truncated = memory.pending_under(conn, "AUTH-1", limit=1)
    everything, _ = memory.pending_under(conn, "AUTH-1", limit=5)

    assert len(found) == 1 and truncated is True
    assert {m.slug for m in everything} >= {stale.slug} and len(everything) == 2


def test_list_limit_truncates(conn: sqlite3.Connection) -> None:
    _world(conn)
    for n in range(3):
        _record(conn, title=f"Rule {n}", at=f"2026-10-21T0{n}:00:00")

    rows, truncated = memory.list_memories(conn, limit=2)
    everything, not_truncated = memory.list_memories(conn, limit=3)

    assert [m.title for m in rows] == ["Rule 2", "Rule 1"] and truncated is True
    assert len(everything) == 3 and not_truncated is False


def test_list_orders_by_time_then_slug_and_filters_by_project(conn: sqlite3.Connection) -> None:
    _world(conn)
    _bill(conn)
    first = _record(conn, title="Bravo")
    second = _record(conn, title="Alpha")
    billing = _record(conn, project="BILL", title="Billing rule", at=LATER)

    everyone, _ = memory.list_memories(conn)
    auth, _ = memory.list_memories(conn, "AUTH")

    assert [m.slug for m in everyone][0] == billing.slug
    assert [m.slug for m in auth] == sorted([first.slug, second.slug])
    assert memory.count(conn, state="live") == 3
    assert memory.count(conn, project="AUTH", state="live") == 2
    assert memory.count(conn, project=["AUTH", "BILL"], state="live") == 3
    assert memory.count(conn, project="NOPE", state="live") == 0
    with pytest.raises(KeyError):
        memory.list_memories(conn, "NOPE")
    with pytest.raises(ValueError, match="not a project"):
        memory.list_memories(conn, "AUTH-2")


def test_reads_without_memory_table_return_nothing(conn: sqlite3.Connection) -> None:
    _world(conn)
    conn.execute("DROP TABLE memory")

    assert memory.list_memories(conn, "NOPE", state="live") == ([], False)
    assert memory.count(conn, state="pending") == 0
    assert memory.applicable(conn, "AUTH-99", limit=5) == ([], False)
    assert memory.pending_under(conn, "AUTH-99", limit=5) == ([], False)


def test_unknown_state_filter_rejected(conn: sqlite3.Connection) -> None:
    _world(conn)
    expected = ("unknown memory state 'maybe'; expected one of "
                "live, pending, proposed, current, rejected, superseded")

    with pytest.raises(ValueError) as listed:
        memory.list_memories(conn, state="maybe")
    with pytest.raises(ValueError) as counted:
        memory.count(conn, state="maybe")

    assert str(listed.value) == str(counted.value) == expected
    assert memory.LIST_FILTERS == ("live", "pending", *memory.STATES)


def _linked_note(
    conn: sqlite3.Connection, title: str, kind: str, *keys: str, reverse: bool = False
) -> Note:
    """A note of ``kind`` linked to each item in ``keys``; ``reverse`` links item -> note."""
    note = docs.create_note(conn, title=title, kind=kind, at=NOW)
    for key in keys:
        if reverse:
            links.create_link(conn, key, "relates_to", note.slug,
                              src_type="item", dst_type="note", at=NOW)
        else:
            links.create_link(conn, note.slug, "documents", key,
                              src_type="note", dst_type="item", at=NOW)
    return note


def _import_world(conn: sqlite3.Connection) -> dict[str, Note]:
    """AUTH and BILL with one note per import case."""
    _bill(conn)
    scoped = _world(conn)
    links.create_link(conn, scoped.slug, "documents", "AUTH-2",
                      src_type="note", dst_type="item", at=NOW)
    return {
        "scoped": scoped,
        "wide": _linked_note(conn, "Tokens rotate", "constraint", "AUTH-1", "AUTH-2"),
        "project": _linked_note(conn, "Auth is internal", "lesson", "AUTH"),
        "reverse": _linked_note(conn, "Login is slow", "lesson", "AUTH-1", reverse=True),
        "loose": _linked_note(conn, "Loose lesson", "lesson"),
        "crossing": _linked_note(conn, "Shared rule", "decision", "AUTH", "BILL"),
        "reference": _linked_note(conn, "A reference", "reference", "AUTH-2"),
    }


def test_import_notes_creates_proposals(conn: sqlite3.Connection) -> None:
    notes = _import_world(conn)
    before = conn.execute("SELECT count(*) FROM link").fetchone()[0]

    result = memory.import_notes(conn, at=LATER)

    assert result.imported == sorted(
        notes[name].slug for name in ("scoped", "wide", "project", "reverse"))
    assert dict(result.skipped) == {
        notes["loose"].slug: "not linked to a project",
        notes["crossing"].slug: "linked to several projects: AUTH, BILL",
    }
    scopes = {name: memory.require(conn, notes[name].slug).scope
              for name in ("scoped", "wide", "project", "reverse")}
    assert scopes == {"scoped": "AUTH-2", "wide": None, "project": None, "reverse": "AUTH-1"}
    for slug in result.imported:
        m = memory.require(conn, slug)
        assert (m.project, m.state, m.capture, m.revision) == ("AUTH", "proposed", "proposed", 1)
        assert (m.source_type, m.source, m.excerpt) == ("note", slug, m.title)
        assert (m.session, m.created_by, m.created_at, m.stale) == (None, "human", LATER, False)
    assert memory.get(conn, notes["reference"].slug) is None
    assert conn.execute("SELECT count(*) FROM link").fetchone()[0] == before
    assert memory.count(conn, state="pending") == 4 and memory.count(conn, state="live") == 0


def test_import_notes_records_one_event_per_memory(conn: sqlite3.Connection) -> None:
    notes = _import_world(conn)

    memory.import_notes(conn, actor="agent:claude", at=LATER)

    rows = conn.execute(
        "SELECT note_slug, old, new, actor, ts FROM event WHERE field = 'memory_state'"
        " ORDER BY note_slug"
    ).fetchall()
    imported = sorted(notes[name].slug for name in ("scoped", "wide", "project", "reverse"))
    assert [tuple(row) for row in rows] == [
        (slug, None, "proposed", "agent:claude", LATER) for slug in imported]


def test_import_notes_twice_imports_nothing(conn: sqlite3.Connection) -> None:
    notes = _import_world(conn)
    first = memory.import_notes(conn)
    events_after_first = conn.execute("SELECT count(*) FROM event").fetchone()[0]

    second = memory.import_notes(conn)

    assert first.imported and second.imported == []
    assert [slug for slug, _ in second.skipped] == [slug for slug, _ in first.skipped]
    assert conn.execute("SELECT count(*) FROM event").fetchone()[0] == events_after_first
    assert memory.get(conn, notes["loose"].slug) is None


def test_import_notes_is_all_or_nothing(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _import_world(conn)
    real = events.record
    written: list[str] = []

    def fail_on_second(conn: sqlite3.Connection, **kwargs: object) -> None:
        if kwargs.get("field") == "memory_state":
            if written:
                raise RuntimeError("disk full")
            written.append(str(kwargs["note_slug"]))
        real(conn, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(events, "record", fail_on_second)

    with pytest.raises(RuntimeError, match="disk full"):
        memory.import_notes(conn)

    assert written and memory.count(conn, state="pending") == 0
    assert conn.execute(
        "SELECT count(*) FROM event WHERE field = 'memory_state'").fetchone()[0] == 0


def test_imported_proposal_can_be_accepted(conn: sqlite3.Connection) -> None:
    _world(conn)
    note = _linked_note(conn, "Keep SQLite", "decision", "AUTH-2")
    memory.import_notes(conn)

    accepted = memory.accept(conn, note.slug, expected_revision=1)

    assert (accepted.state, accepted.stale) == ("current", False)
    assert [m.slug for m in memory.applicable(conn, "AUTH-2", limit=5)[0]] == [note.slug]


def test_import_notes_skips_untitled_notes(conn: sqlite3.Connection) -> None:
    _world(conn)
    untitled = _linked_note(conn, "  ", "decision", "AUTH-2")

    result = memory.import_notes(conn)

    assert (untitled.slug, "has no title") in result.skipped
    assert untitled.slug not in result.imported


def test_import_notes_scopes_a_note_linked_to_one_story_both_ways(
    conn: sqlite3.Connection,
) -> None:
    _world(conn)
    note = _linked_note(conn, "Sessions rule", "decision", "AUTH-2")
    links.create_link(conn, "AUTH-2", "relates_to", note.slug,
                      src_type="item", dst_type="note", at=NOW)

    result = memory.import_notes(conn)

    assert result.imported == [note.slug]
    assert memory.require(conn, note.slug).scope == "AUTH-2"


def test_import_notes_makes_a_note_linked_to_the_project_and_a_story_project_wide(
    conn: sqlite3.Connection,
) -> None:
    _world(conn)
    note = _linked_note(conn, "Auth rule", "decision", "AUTH", "AUTH-2")

    result = memory.import_notes(conn)

    assert result.imported == [note.slug]
    assert memory.require(conn, note.slug).scope is None


def test_import_notes_skips_a_note_linked_only_to_goals_and_notes(
    conn: sqlite3.Connection,
) -> None:
    _world(conn)
    note = _linked_note(conn, "Floating rule", "lesson")
    goal = docs.create_goal(conn, title="Ship v1", at=NOW)
    other = docs.create_note(conn, title="Background", kind="reference", at=NOW)
    links.create_link(conn, note.slug, "relates_to", goal.slug,
                      src_type="note", dst_type="goal", at=NOW)
    links.create_link(conn, note.slug, "relates_to", other.slug,
                      src_type="note", dst_type="note", at=NOW)

    result = memory.import_notes(conn)

    assert result.imported == []
    assert (note.slug, "not linked to a project") in result.skipped
    assert memory.get(conn, note.slug) is None


def test_import_notes_ignores_memory_notes_and_other_kinds(conn: sqlite3.Connection) -> None:
    _world(conn)
    recorded = _record(conn)
    _linked_note(conn, "Mood", "log", "AUTH-2")

    result = memory.import_notes(conn)

    assert result.imported == [] and recorded.slug not in dict(result.skipped)


def test_import_notes_without_candidates(conn: sqlite3.Connection) -> None:
    assert memory.import_notes(conn) == memory.ImportResult(imported=[], skipped=[])


def test_moved_scope_takes_its_memory_to_the_new_project(conn: sqlite3.Connection) -> None:
    task = _tree(conn)  # AUTH-2 > AUTH-3; BILL > BILL-1
    made = _record(conn, title="Story rule", scope="AUTH-2")
    items.move_item(conn, "AUTH-2", "BILL-1",
                    expected_revision=items.require_item(conn, "AUTH-2").revision)

    assert [m.slug for m in memory.applicable(conn, task, limit=10)[0]] == [made.slug]
    assert [m.slug for m in memory.pending_under(conn, "BILL-1", limit=10)[0]] == []
    assert memory.count(conn, project="BILL", state="live") == 1
    assert memory.count(conn, project="AUTH", state="live") == 0
    assert [(m.slug, m.project) for m in memory.list_memories(conn, "BILL")[0]] == [
        (made.slug, "BILL")]
    assert memory.list_memories(conn, "AUTH") == ([], False)
    assert memory.require(conn, made.slug).project == "BILL"

    new = _replace(conn, made.slug)

    assert (new.project, new.scope, new.state) == ("BILL", "AUTH-2", "current")
    assert [m.slug for m in memory.applicable(conn, task, limit=10)[0]] == [new.slug]


def test_moved_scope_counts_agree_with_pending_under(conn: sqlite3.Connection) -> None:
    _tree(conn)
    proposal = _propose(conn, scope="AUTH-2")
    items.move_item(conn, "AUTH-2", "BILL-1",
                    expected_revision=items.require_item(conn, "AUTH-2").revision)

    assert memory.count(conn, project="BILL", state="pending") == 1
    assert memory.count(conn, project="AUTH", state="pending") == 0
    assert [m.slug for m in memory.pending_under(conn, "BILL", limit=10)[0]] == [proposal.slug]
    assert memory.pending_under(conn, "AUTH", limit=10) == ([], False)


def test_list_orders_by_the_displayed_date_not_the_note_date(conn: sqlite3.Connection) -> None:
    _world(conn)
    recorded = _record(conn, title="Recorded", at="2026-10-22T00:00:00")
    old_note = _linked_note(conn, "Old decision", "decision", "AUTH-2")  # note made at NOW

    memory.import_notes(conn, at="2026-10-23T00:00:00")  # imported later than `recorded`

    rows, _ = memory.list_memories(conn)
    assert [m.slug for m in rows] == [old_note.slug, recorded.slug]
    assert [m.created_at for m in rows] == ["2026-10-23T00:00:00", "2026-10-22T00:00:00"]


def _prefix_world(conn: sqlite3.Connection) -> None:
    """AUTH-1 and AUTH-12 are epics (one is a string prefix of the other), each holding a story."""
    _world(conn)  # AUTH-1 epic, AUTH-2 story under it
    for n in range(3, 13):
        items.create_item(conn, kind="epic", title=f"Epic {n}", parent_key="AUTH", at=NOW)
    items.create_item(conn, kind="story", title="Under twelve", parent_key="AUTH-12", at=NOW)
    assert items.require_item(conn, "AUTH-12").kind == "epic"


def test_prefix_scope_keys_do_not_collide(conn: sqlite3.Connection) -> None:
    _prefix_world(conn)
    under_one, under_twelve = "AUTH-2", "AUTH-13"
    on_one = _record(conn, title="Epic one rule", scope="AUTH-1")
    on_twelve = _record(conn, title="Epic twelve rule", scope="AUTH-12")
    pending_one = _propose(conn, title="Pending one", scope="AUTH-1")
    pending_twelve = _propose(conn, title="Pending twelve", scope="AUTH-12")

    def live(key: str) -> list[str]:
        return [m.slug for m in memory.applicable(conn, key, limit=10)[0]]

    def pending(key: str) -> list[str]:
        return [m.slug for m in memory.pending_under(conn, key, limit=10)[0]]

    assert live(under_one) == [on_one.slug]
    assert live(under_twelve) == [on_twelve.slug]
    assert live("AUTH-1") == [on_one.slug] and live("AUTH-12") == [on_twelve.slug]
    assert pending("AUTH-1") == [pending_one.slug]
    assert pending("AUTH-12") == [pending_twelve.slug]


def test_editing_a_proposed_note_invalidates_the_reviewers_revision(
    conn: sqlite3.Connection,
) -> None:
    _world(conn)
    made = _propose(conn)  # r1, as the reviewer saw it

    docs.update_note(conn, made.slug, body="A rationale changed after review began.")

    assert memory.require(conn, made.slug).revision == 2
    with pytest.raises(items.RevisionConflict, match="stale expected_revision 1"):
        memory.accept(conn, made.slug, expected_revision=1)
    assert memory.require(conn, made.slug).state == "proposed"
    assert memory.accept(conn, made.slug, expected_revision=2).state == "current"
