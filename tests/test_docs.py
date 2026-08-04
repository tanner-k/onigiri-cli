import sqlite3

import pytest

from onigiri import docs

NOW = "2026-08-03T12:00:00"
LATER = "2026-08-04T09:00:00"


def test_create_note_slugifies_the_title(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Ship v1.0!", kind="idea", at=NOW)
    assert (n.slug, n.kind, n.triaged_at) == ("ship-v1-0", "idea", None)


def test_create_note_dedupes_slugs(conn: sqlite3.Connection) -> None:
    docs.create_note(conn, title="Ideas", at=NOW)
    assert docs.create_note(conn, title="Ideas", at=NOW).slug == "ideas-2"


def test_create_note_writes_an_event(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Ideas", at=NOW)
    row = conn.execute("SELECT field, note_slug FROM event").fetchone()
    assert (row["field"], row["note_slug"]) == ("created", n.slug)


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


def test_update_goal_rejects_invalid_status(conn: sqlite3.Connection) -> None:
    g = docs.create_goal(conn, title="Ship v1", at=NOW)
    with pytest.raises(sqlite3.IntegrityError):
        docs.update_goal(conn, g.slug, status="nope", at=LATER)


def test_mark_triaged_sets_the_timestamp(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Ideas", at=NOW)
    docs.mark_triaged(conn, "note", n.slug, at=LATER)
    assert docs.get_note(conn, n.slug).triaged_at == LATER


def test_mark_triaged_rejects_unknown_table(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="table"):
        docs.mark_triaged(conn, "item", "AUTH-1", at=LATER)


def test_get_note_returns_none_when_missing(conn: sqlite3.Connection) -> None:
    assert docs.get_note(conn, "nope") is None


def test_update_note_raises_when_missing(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        docs.update_note(conn, "nope", body="x", at=LATER)
