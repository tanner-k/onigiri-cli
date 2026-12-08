import sqlite3
from pathlib import Path

import pytest

from onigiri import db, docs, items, memory
from onigiri.models import Note

NOW = "2026-08-03T12:00:00"
LATER = "2026-08-04T09:00:00"
ROOT = Path(__file__).parent.parent


def test_create_note_slugifies_the_title(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Ship v1.0!", kind="idea", at=NOW)
    assert (n.slug, n.kind) == ("ship-v1-0", "idea")


def test_create_note_dedupes_slugs(conn: sqlite3.Connection) -> None:
    docs.create_note(conn, title="Ideas", at=NOW)
    assert docs.create_note(conn, title="Ideas", at=NOW).slug == "ideas-2"


def test_create_note_writes_an_event(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Ideas", at=NOW)
    row = conn.execute("SELECT field, note_slug FROM event").fetchone()
    assert (row["field"], row["note_slug"]) == ("created", n.slug)


def test_insert_note_does_not_commit(conn: sqlite3.Connection) -> None:
    n = docs.insert_note(conn, title="Ideas", kind="idea", at=NOW)
    assert (n.slug, n.kind) == ("ideas", "idea")
    conn.rollback()
    assert docs.get_note(conn, "ideas") is None
    assert conn.execute("SELECT count(*) FROM event").fetchone()[0] == 0


def test_update_note_records_the_change(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Ideas", at=NOW)
    out = docs.update_note(conn, n.slug, body="new body", at=LATER)
    assert out.body == "new body" and out.updated_at == LATER
    assert conn.execute(
        "SELECT count(*) FROM event WHERE field = 'body'"
    ).fetchone()[0] == 1


def test_create_goal_defaults_to_active(conn: sqlite3.Connection) -> None:
    g = docs.create_goal(conn, title="Ship v1", target="2026-12-31", at=NOW)
    assert (g.slug, g.status, g.target) == ("ship-v1", "active", "2026-12-31")


def test_create_goal_normalizes_nullable_fields_and_uses_goal_event_address(
    conn: sqlite3.Connection,
) -> None:
    g = docs.create_goal(
        conn,
        title="Ship v1",
        measure="  deploys  ",
        target="  ",
        accountability="  team  ",
        checkin_cadence=None,
        at=NOW,
    )

    assert (g.measure, g.target, g.accountability, g.checkin_cadence) == (
        "deploys",
        None,
        "team",
        None,
    )
    row = conn.execute(
        "SELECT item_key,note_slug,goal_slug FROM event WHERE field = 'created'"
    ).fetchone()
    assert tuple(row) == (None, None, g.slug)


def test_update_goal_rejects_invalid_status(conn: sqlite3.Connection) -> None:
    g = docs.create_goal(conn, title="Ship v1", at=NOW)
    with pytest.raises(sqlite3.IntegrityError):
        docs.update_goal(conn, g.slug, status="nope", at=LATER)


def test_update_goal_can_clear_nullable_fields_and_uses_goal_event_address(
    conn: sqlite3.Connection,
) -> None:
    g = docs.create_goal(
        conn,
        title="Ship v1",
        measure="deploys",
        target="10",
        accountability="team",
        checkin_cadence="weekly",
        at=NOW,
    )

    out = docs.update_goal(
        conn,
        g.slug,
        measure=None,
        target=None,
        accountability=None,
        checkin_cadence=None,
        at=LATER,
    )

    assert (out.measure, out.target, out.accountability, out.checkin_cadence) == (
        None,
        None,
        None,
        None,
    )
    rows = conn.execute(
        """SELECT field,old,new,item_key,note_slug,goal_slug
        FROM event WHERE field != 'created' ORDER BY id"""
    ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("measure", "deploys", None, None, None, g.slug),
        ("target", "10", None, None, None, g.slug),
        ("accountability", "team", None, None, None, g.slug),
        ("checkin_cadence", "weekly", None, None, None, g.slug),
    ]


def test_get_note_returns_none_when_missing(conn: sqlite3.Connection) -> None:
    assert docs.get_note(conn, "nope") is None


def test_update_note_raises_when_missing(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        docs.update_note(conn, "nope", body="x", at=LATER)


def _memory_note(conn: sqlite3.Connection, state: str) -> Note:
    """A decision note backed by a memory row in ``state``."""
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW)
    note = docs.create_note(conn, title="Rotate", body="why", kind="decision", at=NOW)
    conn.execute(
        "INSERT INTO memory (note_id, project_id, state, capture, source_type, session,"
        " excerpt, created_by, created_at) SELECT ?, id, ?, 'chat-approved', 'chat', 'S1',"
        " 'ship it', 'human', ? FROM item WHERE key = 'AUTH'", (note.id, state, NOW))
    conn.commit()
    return note


def test_update_note_refuses_current_memory(conn: sqlite3.Connection) -> None:
    note = _memory_note(conn, "current")

    for change in ({"body": "new"}, {"title": "Other"}, {"kind": "lesson"}):
        with pytest.raises(ValueError, match="oni memory replace rotate"):
            docs.update_note(conn, note.slug, at=LATER, **change)

    assert docs.get_note(conn, note.slug) == note
    assert conn.execute("SELECT count(*) FROM event WHERE field != 'created'").fetchone()[0] == 0


def test_update_note_refusal_names_the_decision_kind(conn: sqlite3.Connection) -> None:
    note = _memory_note(conn, "current")

    with pytest.raises(ValueError, match="rotate is a current decision; correct it with"):
        docs.update_note(conn, note.slug, body="new")


def test_update_note_allows_a_no_op_on_current_memory(conn: sqlite3.Connection) -> None:
    note = _memory_note(conn, "current")

    assert docs.update_note(conn, note.slug, body="why", title="Rotate", kind="decision") == note


@pytest.mark.parametrize("state", ["proposed", "rejected", "superseded"])
def test_update_note_allows_edits_to_a_non_current_memory(
    conn: sqlite3.Connection, state: str
) -> None:
    note = _memory_note(conn, state)

    assert docs.update_note(conn, note.slug, body="new", at=LATER).body == "new"


@pytest.mark.parametrize("state", ["proposed", "rejected", "superseded"])
def test_update_note_bumps_a_non_current_memory_revision(
    conn: sqlite3.Connection, state: str
) -> None:
    note = _memory_note(conn, state)

    docs.update_note(conn, note.slug, body="new", at=LATER)

    assert memory.require(conn, note.slug).revision == 2


def test_update_note_leaves_the_revision_alone_when_nothing_changes(
    conn: sqlite3.Connection,
) -> None:
    note = _memory_note(conn, "proposed")

    docs.update_note(conn, note.slug, body="why", title="Rotate", kind="decision")

    assert memory.require(conn, note.slug).revision == 1


def test_update_note_refusal_leaves_a_current_memory_revision_alone(
    conn: sqlite3.Connection,
) -> None:
    note = _memory_note(conn, "current")

    with pytest.raises(ValueError):
        docs.update_note(conn, note.slug, body="new")

    assert memory.require(conn, note.slug).revision == 1


class _AcceptLandsBeforeBump:
    """A connection whose reviewer accepts the memory just before the guard's revision bump."""

    def __init__(self, conn: sqlite3.Connection, reviewer: sqlite3.Connection) -> None:
        self._conn = conn
        self._reviewer = reviewer

    def __getattr__(self, name: str) -> object:
        return getattr(self._conn, name)

    def execute(self, sql: str, *params: object) -> sqlite3.Cursor:
        if sql.startswith("UPDATE memory SET revision"):
            self._reviewer.execute("UPDATE memory SET state = 'current', revision = revision + 1")
            self._reviewer.commit()
        return self._conn.execute(sql, *params)


def test_update_note_refuses_when_an_accept_lands_after_the_guard_read(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    note = _memory_note(conn, "proposed")
    reviewer = db.connect(tmp_path / "test.db")
    try:
        with pytest.raises(ValueError, match="rotate is a current decision"):
            docs.update_note(_AcceptLandsBeforeBump(conn, reviewer), note.slug,  # type: ignore[arg-type]
                             body="new", at=LATER)
    finally:
        reviewer.close()

    assert docs.get_note(conn, note.slug) == note
    after = memory.require(conn, note.slug)
    assert (after.state, after.revision) == ("current", 2)
    assert conn.execute("SELECT count(*) FROM event WHERE field != 'created'").fetchone()[0] == 0
    assert not conn.in_transaction


def test_update_note_guard_survives_a_store_without_memory(conn: sqlite3.Connection) -> None:
    note = docs.create_note(conn, title="Ideas", at=NOW)
    conn.execute("DROP TABLE memory")

    assert docs.update_note(conn, note.slug, body="new", at=LATER).body == "new"


def test_update_note_guard_leaves_a_plain_note_editable(conn: sqlite3.Connection) -> None:
    _memory_note(conn, "current")
    other = docs.create_note(conn, title="Ideas", at=NOW)

    assert docs.update_note(conn, other.slug, body="new", at=LATER).body == "new"
    assert memory.get(conn, other.slug) is None


def test_maintained_docs_show_goal_addresses_and_typed_cli_refs() -> None:
    cli_ref = (ROOT / "docs" / "cli-reference.md").read_text(encoding="utf-8")
    models = (ROOT / "docs" / "models.md").read_text(encoding="utf-8")

    assert "oni goal set improve-reliability --status met" in cli_ref
    assert "item:KEY" in cli_ref and "note:slug" in cli_ref and "goal:slug" in cli_ref
    assert "item.key / note.slug / goal.slug" in models
