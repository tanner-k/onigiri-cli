import sqlite3

import pytest

from onigiri import docs, items, links, recall

NOW = "2026-08-03T12:00:00"


def _project(conn: sqlite3.Connection, slug: str) -> str:
    return items.create_item(conn, kind="project", title=f"{slug} project",
                             project_slug=slug, at=NOW).key


def _epic(conn: sqlite3.Connection, project: str) -> str:
    return items.create_item(conn, kind="epic", title="v1", parent_key=project, at=NOW).key


def _story(conn: sqlite3.Connection, epic: str, title: str) -> str:
    return items.create_item(conn, kind="story", title=title, parent_key=epic, at=NOW).key


def _touch(conn: sqlite3.Connection, key: str, updated_at: str) -> None:
    conn.execute("UPDATE item SET updated_at = ? WHERE key = ?", (updated_at, key))
    conn.commit()


@pytest.fixture
def auth(conn: sqlite3.Connection) -> str:
    """AUTH's v1 epic key."""
    return _epic(conn, _project(conn, "AUTH"))


def test_recall_finds_epics_stories_and_notes_in_project(conn, auth) -> None:
    story = _story(conn, auth, "godot login screen")
    note = docs.create_note(conn, title="godot decision", body="use godot", kind="decision", at=NOW)
    links.create_link(conn, note.slug, "documents", story, src_type="note", dst_type="item", at=NOW)
    result = recall.recall(conn, "AUTH", "godot")
    assert {(r.kind, r.ident) for r in result.hits} == {("story", story), ("note", note.slug)}
    assert next(r for r in result.hits if r.kind == "note").status is None
    assert next(r for r in result.hits if r.kind == "story").status == "backlog"


def test_recall_excludes_tasks_from_matches(conn, auth) -> None:
    story = _story(conn, auth, "login screen")
    items.create_item(conn, kind="task", title="godot", parent_key=story, at=NOW)
    assert recall.recall(conn, "AUTH", "godot").hits == []


def test_recall_excludes_other_projects(conn, auth) -> None:
    _story(conn, auth, "godot auth")
    _story(conn, _epic(conn, _project(conn, "BILL")), "godot billing")
    result = recall.recall(conn, "AUTH", "godot")
    assert [r.title for r in result.hits] == ["godot auth"]
    assert all(r.title != "godot billing" for r in result.recent)


def test_recent_lists_latest_epics_and_stories_excluding_dropped(conn, auth) -> None:
    old = _story(conn, auth, "old")
    done = _story(conn, auth, "done one")
    dropped = _story(conn, auth, "dropped one")
    _touch(conn, auth, "2026-08-01T00:00:00")
    _touch(conn, old, "2026-08-02T00:00:00")
    _touch(conn, done, "2026-08-04T00:00:00")
    _touch(conn, dropped, "2026-08-05T00:00:00")
    conn.execute("UPDATE item SET status='done' WHERE key = ?", (done,))
    conn.execute("UPDATE item SET status='dropped' WHERE key = ?", (dropped,))
    conn.commit()
    recent = recall.recall(conn, "AUTH").recent
    assert [r.ident for r in recent] == [done, old, auth]
    assert [r.kind for r in recent] == ["story", "story", "epic"]
    assert recent[0].status == "done" and recent[0].updated_at == "2026-08-04T00:00:00"
    assert all(r.snippet == "" for r in recent)


def test_recall_without_query_returns_recent_only(conn, auth) -> None:
    _story(conn, auth, "something")
    result = recall.recall(conn, "AUTH")
    assert result.hits == [] and result.terms == () and result.query is None
    assert result.recent


def test_query_without_words_reports_no_terms(conn, auth) -> None:
    result = recall.recall(conn, "AUTH", "!!!")
    assert result.terms == () and result.hits == []
    assert "No searchable words in query." in recall.render(result)


def test_hit_and_recent_limits_mark_truncation(conn, auth) -> None:
    for n in range(9):
        _story(conn, auth, f"godot {n}")
    many = recall.recall(conn, "AUTH", "godot")
    assert len(many.hits) == 8 and many.hits_truncated
    assert many.more[0].startswith("oni search")
    assert len(many.recent) == 5 and many.recent_truncated and "oni tree AUTH" in many.more

    fewer = recall.recall(conn, "AUTH", "godot", hit_limit=20, recent_limit=20)
    assert len(fewer.hits) == 9 and not fewer.hits_truncated
    assert not fewer.recent_truncated and fewer.more == []


def test_recent_alone_marks_truncation(conn, auth) -> None:
    for n in range(5):  # plus the epic: 6 rows
        _story(conn, auth, f"story {n}")
    result = recall.recall(conn, "AUTH")
    assert len(result.recent) == 5 and result.recent_truncated
    assert result.more == ["oni tree AUTH"]


def test_more_command_quotes_the_query(conn, auth) -> None:
    for n in range(9):
        _story(conn, auth, f"it's godot {n}")
    result = recall.recall(conn, "AUTH", "it's godot")
    assert result.more[0] == "oni search 'it'\"'\"'s godot' --project AUTH --kind epic,story"


def test_char_ceiling_drops_rows_and_marks_truncation(conn, auth) -> None:
    for n in range(8):
        _story(conn, auth, f"godot {n} " + "x" * 1000)
    result = recall.recall(conn, "AUTH", "godot")
    rows = [*result.hits, *result.recent]
    assert sum(len(r.title) + len(r.snippet) for r in rows) <= recall.CHAR_LIMIT
    assert result.hits_truncated or result.recent_truncated
    assert result.recent == [] and result.recent_truncated  # recent goes first
    assert result.hits_truncated and result.more[0].startswith("oni search")


def test_unknown_or_non_project_key_raises(conn, auth) -> None:
    with pytest.raises(KeyError):
        recall.recall(conn, "NOPE")
    with pytest.raises(ValueError, match="not a project"):
        recall.recall(conn, auth)


def test_render_sections(conn, auth) -> None:
    story = _story(conn, auth, "godot login")
    text = recall.render(recall.recall(conn, "AUTH", "godot"))
    assert "Matches" in text and "Recent work" in text
    assert f"story {story:<14} backlog  godot login — " in text
    assert "No matches." in recall.render(recall.recall(conn, "AUTH", "zzzz"))
    assert "Matches" not in recall.render(recall.recall(conn, "AUTH"))
    empty = recall.render(recall.recall(conn, _project(conn, "BILL")))
    assert "No recent work." in empty
