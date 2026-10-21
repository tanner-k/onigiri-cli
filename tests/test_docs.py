import sqlite3
from pathlib import Path

import pytest

from onigiri import docs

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


def test_maintained_docs_show_goal_addresses_and_typed_cli_refs() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    models = (ROOT / "docs" / "models.md").read_text(encoding="utf-8")

    assert "oni goal set improve-reliability --status met" in readme
    assert "item:KEY" in readme and "note:slug" in readme and "goal:slug" in readme
    assert "item.key / note.slug / goal.slug" in models
