import sqlite3

import pytest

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


def test_snippet_stays_on_one_line(conn: sqlite3.Connection) -> None:
    """A body's line breaks would split one result row across several lines."""
    docs.create_note(conn, title="Review", body="## Concerns\n\n`ruff`  is not\tinstalled", at=NOW)
    items.create_item(conn, kind="project", title="Tools", body="ruff\nnot\r\ninstalled",
                      project_slug="TOOL", at=NOW)
    snippets = {h.kind: h.snippet for h in search.search(conn, "installed")}
    assert snippets == {"note": "## Concerns `ruff` is not [installed]",
                        "item": "ruff not [installed]"}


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


def _project(conn: sqlite3.Connection, slug: str) -> str:
    return items.create_item(conn, kind="project", title=f"{slug} project",
                             project_slug=slug, at=NOW).key


def _epic(conn: sqlite3.Connection, project: str) -> str:
    return items.create_item(conn, kind="epic", title="v1", parent_key=project, at=NOW).key


def test_kind_filter_applies_before_limit(conn: sqlite3.Connection) -> None:
    epic = _epic(conn, _project(conn, "AUTH"))
    # One 'session' in a long title ranks the story below every short, repetitive
    # task, so a kind filter applied after LIMIT would lose it.
    story = items.create_item(
        conn, kind="story", title="session lifecycle for the long running billing and "
        "authentication flows described in the release plan", parent_key=epic, at=NOW,
    ).key
    for n in range(25):
        items.create_item(conn, kind="task", title=f"session session {n}",
                          parent_key=story, at=NOW)
    unfiltered = search.search(conn, "session", limit=5, want_notes=False)
    assert story not in [h.ident for h in unfiltered]
    hits = search.search(conn, "session", kinds=("story",), limit=5, want_notes=False)
    assert [h.ident for h in hits] == [story]


def test_kind_filter_combines_with_project_scope(conn: sqlite3.Connection) -> None:
    keys = {}
    for slug in ("AUTH", "BILL"):
        epic = _epic(conn, _project(conn, slug))
        keys[slug] = items.create_item(conn, kind="story", title="session",
                                       parent_key=epic, at=NOW).key
    hits = search.search(conn, "session", project="AUTH", kinds=("story",),
                         want_notes=False)
    assert [h.ident for h in hits] == [keys["AUTH"]]


def test_unknown_kind_is_rejected(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="unknown kind 'x'; expected one of project, epic"):
        search.search(conn, "session", kinds=("x",))


def test_fts_query_quotes_every_term() -> None:
    assert search.fts_query('fix "auth" (v1): post-login*') == '"fix" "auth" "v1" "post" "login"'


def test_fts_query_or_mode() -> None:
    assert search.fts_query("a b", any_term=True) == '"a" OR "b"'


def test_fts_query_returns_none_without_words() -> None:
    assert search.fts_query("") is None
    assert search.fts_query("!!! -- ::") is None


def test_fts_query_caps_terms() -> None:
    query = search.fts_query(" ".join(f"w{n}" for n in range(20)))
    assert query is not None and query.count('"') == 2 * search.MAX_TERMS


def test_terms_splits_on_non_word_characters_and_caps() -> None:
    assert search.terms("post-login: v1") == ("post", "login", "v1")
    assert len(search.terms(" ".join("w" * 3 for _ in range(20)))) == search.MAX_TERMS


def test_search_text_never_raises_on_fts_syntax(conn: sqlite3.Connection) -> None:
    _seed(conn)
    for q in ['"', "a AND", "NEAR(", "x:y", "-z", "(", "*", "OR"]:
        assert isinstance(search.search_text(conn, q), list)


def test_search_text_falls_back_to_any_term(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="project", title="session refresh", project_slug="SES", at=NOW)
    assert search.search(conn, search.fts_query("session payroll")) == []
    assert [h.ident for h in search.search_text(conn, "session payroll")] == ["SES"]
    assert [h.ident for h in search.search_text(conn, "session refresh")] == ["SES"]
