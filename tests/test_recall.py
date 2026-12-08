import sqlite3

import pytest

from onigiri import docs, items, links, memory, recall, search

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
    assert result.more[0] == "oni search --project AUTH --kind epic,story -- 'it'\"'\"'s godot'"


def test_more_command_survives_a_dash_leading_query(conn, auth) -> None:
    for n in range(9):
        _story(conn, auth, f"foo {n}")
    result = recall.recall(conn, "AUTH", "-foo")
    assert result.more[0] == "oni search --project AUTH --kind epic,story -- -foo"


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


def _decision(conn: sqlite3.Connection, title: str) -> memory.Memory:
    """A live, chat-approved decision in AUTH."""
    return memory.record(conn, project="AUTH", kind="decision", title=title,
                         excerpt="agreed in chat", session="s1", at=NOW)


def _proposal(conn: sqlite3.Connection, source: str, title: str) -> memory.Memory:
    """A proposed decision in AUTH, quoting ``source``'s title."""
    return memory.propose(conn, project="AUTH", kind="decision", title=title,
                          source_type="item", source=source,
                          excerpt=items.require_item(conn, source).title, at=NOW)


def test_recall_hits_exclude_superseded_and_proposed_memory_notes(conn, auth) -> None:
    source = _story(conn, auth, "login flow")
    plain = docs.create_note(conn, title="godot plain note", kind="decision", at=NOW)
    links.create_link(conn, plain.slug, "documents", "AUTH", src_type="note", dst_type="item",
                      at=NOW)
    old = _decision(conn, "godot old rule")
    current = memory.replace(conn, old.slug, expected_revision=old.revision,
                             title="godot new rule", excerpt="changed our mind", session="s2",
                             at=NOW)
    proposed = _proposal(conn, source, "godot proposed rule")

    hits = {r.ident for r in recall.recall(conn, "AUTH", "godot").hits}
    everything = {h.ident for h in search.search_text(conn, "godot", project="AUTH")}

    assert hits == {plain.slug, current.slug}
    assert everything == {plain.slug, old.slug, current.slug, proposed.slug}


def test_live_memory_filter_applies_before_limit(conn, auth) -> None:
    previous = _decision(conn, "godot")
    for _ in range(8):
        previous = memory.replace(conn, previous.slug, expected_revision=previous.revision,
                                  title="godot", excerpt="again", session="s2", at=NOW)
    live = memory.replace(conn, previous.slug, expected_revision=previous.revision,
                          title="a much longer statement that mentions godot only once",
                          excerpt="again", session="s2", at=NOW)
    # Without the filter the retired notes outrank the live one and fill the page.
    top = search.search_text(conn, "godot", project="AUTH", limit=2)
    assert live.slug not in {h.ident for h in top}

    assert [r.ident for r in recall.recall(conn, "AUTH", "godot", hit_limit=1).hits] == [live.slug]


def _notes_with_retired_and_proposed_memories(conn, auth) -> dict[str, str]:
    """Slugs of a plain note and four "godot" memory notes, by role."""
    source = _story(conn, auth, "login flow")
    plain = docs.create_note(conn, title="godot plain note", kind="decision", at=NOW)
    old = _decision(conn, "godot old rule")
    current = memory.replace(conn, old.slug, expected_revision=old.revision,
                             title="godot new rule", excerpt="changed our mind", session="s2",
                             at=NOW)
    proposed = _proposal(conn, source, "godot proposed rule")
    return {"plain": plain.slug, "old": old.slug, "current": current.slug,
            "proposed": proposed.slug}


def test_live_memory_filter_without_a_project_excludes_retired_notes(conn, auth) -> None:
    slugs = _notes_with_retired_and_proposed_memories(conn, auth)

    hits = {h.ident for h in search.search_text(conn, "godot", live_memory_only=True)}

    assert hits == {slugs["plain"], slugs["current"]}


def test_live_memory_filter_survives_a_store_without_memory(conn, auth) -> None:
    slugs = _notes_with_retired_and_proposed_memories(conn, auth)
    conn.execute("DROP TABLE memory")

    hits = {h.ident for h in search.search_text(conn, "godot", live_memory_only=True)}

    assert hits == set(slugs.values())


def test_recall_counts_and_memory_line(conn, auth) -> None:
    empty = recall.render(recall.recall(conn, "AUTH"))
    assert empty.splitlines()[-1] == "Memory: 0 current, 0 pending"

    for n in range(6):
        _story(conn, auth, f"story {n}")
    _decision(conn, "keep sqlite")
    _proposal(conn, auth, "first guess")
    _proposal(conn, auth, "second guess")
    result = recall.recall(conn, "AUTH")
    lines = recall.render(result).splitlines()

    assert (result.live_memories, result.pending_memories) == (1, 2)
    memory_line = "Memory: 1 current, 2 pending — oni memory ls --project AUTH"
    assert lines.index(memory_line) == lines.index("More: oni tree AUTH") - 1
    assert lines.index(memory_line) > lines.index("Recent work")


def _task(conn: sqlite3.Connection, story: str, title: str = "a task") -> str:
    return items.create_item(conn, kind="task", title=title, parent_key=story, at=NOW).key


def _rows(result: recall.Expansion) -> list[tuple[str, str, str, str]]:
    return [(n.relation, n.direction, n.kind, n.ident) for n in result.neighbors]


def test_expand_story_lists_tasks_and_linked_notes(conn, auth) -> None:
    story = _story(conn, auth, "login")
    t1, t2 = _task(conn, story), _task(conn, story)
    note = docs.create_note(conn, title="why login", at=NOW)
    links.create_link(conn, note.slug, "documents", story, src_type="note", dst_type="item", at=NOW)
    result = recall.expand(conn, story)
    assert (result.anchor, result.anchor_kind, result.project) == (story, "story", "AUTH")
    assert _rows(result) == [("child", "down", "task", t1), ("child", "down", "task", t2),
                             ("documents", "in", "note", note.slug)]
    assert result.neighbors[0].title == "a task" and result.neighbors[0].status == "backlog"
    assert result.neighbors[2].status is None
    assert not result.truncated and result.omitted_other_projects == 0
    assert result.more == [f"oni tree {story}", f"oni links {story}"]


def test_expand_is_one_hop(conn, auth) -> None:
    story = _story(conn, auth, "login")
    _task(conn, story)
    assert _rows(recall.expand(conn, auth)) == [("child", "down", "story", story)]


def test_expand_omits_and_counts_other_project_links(conn, auth) -> None:
    mine = _task(conn, _story(conn, auth, "login"))
    peer = _task(conn, _story(conn, auth, "logout"))
    theirs = _task(conn, _story(conn, _epic(conn, _project(conn, "BILL")), "invoice"))
    links.create_link(conn, mine, "blocks", peer, src_type="item", dst_type="item", at=NOW)
    links.create_link(conn, mine, "blocks", theirs, src_type="item", dst_type="item", at=NOW)
    result = recall.expand(conn, mine)
    assert _rows(result) == [("blocks", "out", "task", peer)]
    assert result.omitted_other_projects == 1


def test_expand_task_shows_incoming_links_and_goals(conn, auth) -> None:
    task = _task(conn, _story(conn, auth, "login"))
    peer = _task(conn, _story(conn, auth, "logout"))
    goal = docs.create_goal(conn, title="ship auth", at=NOW)
    links.create_link(conn, peer, "blocks", task, src_type="item", dst_type="item", at=NOW)
    links.create_link(conn, task, "advances", goal.slug, src_type="item", dst_type="goal", at=NOW)
    result = recall.expand(conn, task)
    assert _rows(result) == [("blocks", "in", "task", peer), ("advances", "out", "goal", goal.slug)]
    assert result.neighbors[1].status == goal.status
    assert result.omitted_other_projects == 0


def test_expand_note_lists_linked_items_across_projects(conn, auth) -> None:
    mine = _story(conn, auth, "login")
    theirs = _story(conn, _epic(conn, _project(conn, "BILL")), "invoice")
    note = docs.create_note(conn, title="shared decision", at=NOW)
    links.create_link(conn, note.slug, "documents", mine, src_type="note", dst_type="item", at=NOW)
    links.create_link(conn, theirs, "relates_to", note.slug, src_type="item", dst_type="note",
                      at=NOW)
    result = recall.expand(conn, note.slug)
    assert (result.anchor_kind, result.project) == ("note", None)
    assert _rows(result) == [("documents", "out", "story", mine),
                             ("relates_to", "in", "story", theirs)]
    assert result.omitted_other_projects == 0
    assert result.more == [f"oni links {note.slug}"]


def test_expand_row_limit_marks_truncation(conn, auth) -> None:
    story = _story(conn, auth, "login")
    for n in range(25):
        _task(conn, story, f"task {n}")
    result = recall.expand(conn, story)
    assert len(result.neighbors) == recall.EXPAND_ROW_LIMIT == 20 and result.truncated
    assert result.neighbors[0].title == "task 0" and result.neighbors[-1].title == "task 19"
    exact = recall.expand(conn, story, row_limit=25)
    assert len(exact.neighbors) == 25 and not exact.truncated


def test_expand_char_limit_marks_truncation(conn, auth) -> None:
    story = _story(conn, auth, "login")
    for n in range(5):
        _task(conn, story, "x" * 10)
    result = recall.expand(conn, story, char_limit=25)
    assert len(result.neighbors) == 2 and result.truncated
    assert sum(len(n.title) for n in result.neighbors) <= 25
    assert not recall.expand(conn, story, char_limit=50).truncated


def test_expand_unknown_ident_raises_keyerror(conn, auth) -> None:
    with pytest.raises(KeyError, match="no item or note 'NOPE-9'"):
        recall.expand(conn, "NOPE-9")


def test_render_expansion(conn, auth) -> None:
    story = _story(conn, auth, "login")
    task = _task(conn, story, "build form")
    theirs = _task(conn, _story(conn, _epic(conn, _project(conn, "BILL")), "invoice"))
    links.create_link(conn, task, "blocks", theirs, src_type="item", dst_type="item", at=NOW)
    text = recall.render_expansion(recall.expand(conn, task))
    assert "No connected records." in text
    assert "1 linked record in other projects omitted." in text
    assert f"More: oni links {task}" in text and f"More: oni tree {task}" in text
    full = recall.render_expansion(recall.expand(conn, story))
    assert f"child      down task    {task:<14} backlog  build form" in full
    assert "omitted" not in full and "Truncated" not in full
    for n in range(20):
        _task(conn, story, f"t{n}")
    assert "Truncated" in recall.render_expansion(recall.expand(conn, story))


def test_log_call_round_trips_newest_first(conn) -> None:
    for n, mode in enumerate(["recall", "expand", "recall"]):
        recall.log_call(conn, mode=mode, actor="human",
                        project="AUTH" if mode == "recall" else None,
                        anchor="AUTH-2" if mode == "expand" else None, query=None,
                        returned=[f"AUTH-{n}", "x"], chars=n + 1, at=f"2026-08-03T12:00:0{n}")
    log = recall.read_log(conn)
    assert [e.chars for e in log] == [3, 2, 1]
    assert log[0] == recall.RecallLogEntry(
        id=3, ts="2026-08-03T12:00:02", actor="human", mode="recall", project="AUTH",
        anchor=None, query=None, returned=["AUTH-2", "x"], chars=3)
    assert [e.chars for e in recall.read_log(conn, limit=2)] == [3, 2]
    assert conn.execute("SELECT returned FROM recall_log WHERE id = 1").fetchone()[0] \
        == '["AUTH-0", "x"]'


def test_log_call_defaults_ts_to_now(conn) -> None:
    recall.log_call(conn, mode="recall", actor="human", project="AUTH", anchor=None,
                    query="q", returned=[], chars=1)
    (entry,) = recall.read_log(conn)
    assert entry.ts[:4].isdigit() and entry.returned == []


def test_log_call_rejects_unknown_mode(conn) -> None:
    with pytest.raises(ValueError, match="mode must be"):
        recall.log_call(conn, mode="peek", actor="human", project=None, anchor=None,
                        query=None, returned=[], chars=1)
    assert recall.read_log(conn) == []


@pytest.mark.parametrize("limit", [0, -1])
def test_read_log_rejects_non_positive_limit(conn, limit) -> None:
    with pytest.raises(ValueError, match="limit"):
        recall.read_log(conn, limit=limit)


def test_recall_puts_an_exact_key_first(conn, auth) -> None:
    for n in range(3):
        _story(conn, auth, f"auth {n} story")
    target = _story(conn, auth, "Unrelated title")
    assert recall.recall(conn, "AUTH", target.lower()).hits[0].ident == target
