import sqlite3

from onigiri import docs, items, search

NOW = "2026-08-03T12:00:00"


def _seed(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="project", title="Authentication",
                      body="OAuth and access tokens", project_slug="AUTH", at=NOW)
    docs.create_note(conn, title="Session design", body="Sessions expire hourly", at=NOW)


def test_search_finds_items(conn: sqlite3.Connection) -> None:
    _seed(conn)
    hits = search.search(conn, "oauth")
    assert [h.ident for h in hits] == ["AUTH"]
    assert hits[0].kind == "item"


def test_search_finds_notes(conn: sqlite3.Connection) -> None:
    _seed(conn)
    hits = search.search(conn, "expire")
    assert [h.kind for h in hits] == ["note"]


def test_search_stems(conn: sqlite3.Connection) -> None:
    _seed(conn)
    assert search.search(conn, "session")


def test_search_can_restrict_to_items(conn: sqlite3.Connection) -> None:
    _seed(conn)
    assert search.search(conn, "session", want_notes=False) == []


def test_search_returns_a_snippet(conn: sqlite3.Connection) -> None:
    _seed(conn)
    assert "[" in search.search(conn, "oauth")[0].snippet


def test_search_snippets_a_title_only_item_match(conn: sqlite3.Connection) -> None:
    """'Authentication' is in the title and nowhere in the body."""
    _seed(conn)
    assert "[Authentication]" in search.search(conn, "authentication")[0].snippet


def test_search_snippets_a_title_only_note_match(conn: sqlite3.Connection) -> None:
    _seed(conn)
    assert "[design]" in search.search(conn, "design")[0].snippet


def test_update_is_reflected(conn: sqlite3.Connection) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH", expected_revision=items.require_item(conn, "AUTH").revision, body="now about SAML", at=NOW)
    assert search.search(conn, "oauth") == []
    assert search.search(conn, "saml")


def test_delete_is_reflected(conn: sqlite3.Connection) -> None:
    _seed(conn)
    conn.execute("DELETE FROM item WHERE key = 'AUTH'")
    conn.commit()
    assert search.search(conn, "oauth") == []


def test_rebuild_produces_identical_results(conn: sqlite3.Connection) -> None:
    """The index is a build artifact: dropping it must be a rebuild, not data loss."""
    _seed(conn)
    before = search.search(conn, "session")
    search.rebuild(conn)
    assert search.search(conn, "session") == before
