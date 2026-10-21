import dataclasses
import sqlite3
from pathlib import Path

import pytest

from onigiri import brief, config, db, docs, events, items, memory, notify


def _seed(conn: sqlite3.Connection) -> None:
    """One project with a spread of due dates, statuses, and test states.

    The full chain is required, not decoration: the schema's hierarchy trigger
    only lets a task hang off a story, so project → epic → story comes first.
    That fixes the keys — AUTH is the project, AUTH-1 the epic, AUTH-2 the
    story, and the four tasks are AUTH-3 through AUTH-6.
    """
    made = "2026-08-04T06:00:00"  # pinned, or the seed writes events at the wall clock
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=made)
    epic = items.create_item(
        conn, kind="epic", title="v1", parent_key="AUTH", at=made
    ).key
    story = items.create_item(
        conn, kind="story", title="Login", parent_key=epic, at=made
    ).key
    items.create_item(
        conn, kind="task", title="Overdue thing", parent_key=story,
        due="2026-08-01", at=made,
    )
    items.create_item(
        conn, kind="task", title="Due today", parent_key=story, due="2026-08-04",
        at=made,
    )
    items.create_item(
        conn, kind="task", title="Due next week", parent_key=story,
        due="2026-08-11", at=made,
    )
    items.create_item(
        conn, kind="task", title="No due date", parent_key=story, at=made
    )


def test_due_includes_today_and_overdue_but_not_the_future(
    conn: sqlite3.Connection,
) -> None:
    _seed(conn)
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    titles = {i.title for i in result.due}
    assert titles == {"Overdue thing", "Due today"}


def test_date_is_derived_from_the_injected_clock(conn: sqlite3.Connection) -> None:
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert result.date == "2026-08-04"
    assert result.at == "2026-08-04T07:00:00"


def test_closed_items_are_not_in_the_brief(conn: sqlite3.Connection) -> None:
    _seed(conn)
    # This fixture is about brief filtering, so record the explicit override.
    items.update_item(conn, "AUTH-3", expected_revision=items.require_item(conn, "AUTH-3").revision, test_status="green")
    items.update_item(conn, "AUTH-3", expected_revision=items.require_item(conn, "AUTH-3").revision, status="done", force=True, reason="brief fixture")
    items.update_item(conn, "AUTH-4", expected_revision=items.require_item(conn, "AUTH-4").revision, status="dropped")
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert result.due == ()


def test_working_items_are_listed(conn: sqlite3.Connection) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-6", expected_revision=items.require_item(conn, "AUTH-6").revision, status="working")
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert [i.key for i in result.working] == ["AUTH-6"]


def test_red_tests_are_listed_and_closed_ones_are_not(
    conn: sqlite3.Connection,
) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-3", expected_revision=items.require_item(conn, "AUTH-3").revision, test_status="red")
    items.update_item(conn, "AUTH-4", expected_revision=items.require_item(conn, "AUTH-4").revision, test_status="red")
    # Closing a red task is possible, but only on the record.
    items.update_item(
        conn, "AUTH-4", expected_revision=items.require_item(conn, "AUTH-4").revision, status="done", force=True, reason="verified by hand"
    )
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert [i.key for i in result.red] == ["AUTH-3"]


def test_brief_is_frozen(conn: sqlite3.Connection) -> None:
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.date = "1999-01-01"  # type: ignore[misc]


def test_render_names_every_section_even_when_empty(
    conn: sqlite3.Connection,
) -> None:
    text = brief.render_brief(brief.build_brief(conn, at="2026-08-04T07:00:00"))
    assert "Brief 2026-08-04" in text
    assert "Due (0)" in text
    assert "In progress (0)" in text
    assert "Red tests (0)" in text
    assert "Unfiled" not in text
    assert "none" in text


def test_brief_renders_pending_decisions(conn: sqlite3.Connection) -> None:
    _seed(conn)
    quiet = brief.render_brief(brief.build_brief(conn, at="2026-08-04T07:00:00"))
    for title in ("First guess", "Second guess"):
        memory.propose(conn, project="AUTH", kind="decision", title=title, source_type="item",
                       source="AUTH-2", excerpt="Login", at="2026-08-04T06:00:00")

    result = brief.build_brief(conn, at="2026-08-04T07:00:00")

    assert quiet.splitlines()[-1] == "Pending decisions: 0"
    assert result.pending_memories == 2
    assert brief.render_brief(result).splitlines()[-1] == (
        "Pending decisions: 2 — oni memory ls --state pending")


def test_render_shows_key_status_title_and_due(conn: sqlite3.Connection) -> None:
    _seed(conn)
    text = brief.render_brief(brief.build_brief(conn, at="2026-08-04T07:00:00"))
    assert "AUTH-3" in text
    assert "Overdue thing" in text
    assert "due 2026-08-01" in text


def test_publish_persists_without_pushing(conn: sqlite3.Connection) -> None:
    note, result = brief.publish(
        conn, title="Brief 2026-08-04", body="the body", kind="brief",
        at="2026-08-04T07:00:00",
    )
    assert result is None
    stored = docs.get_note(conn, note.slug)
    assert stored is not None
    assert stored.body == "the body"
    assert stored.kind == "brief"


def test_publish_does_not_read_config_when_not_pushing(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A broken config.toml must not stop you reading your own brief.
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("[ntfy\n", encoding="utf-8")
    note, result = brief.publish(
        conn, title="Brief", body="b", kind="brief", at="2026-08-04T07:00:00"
    )
    assert result is None
    assert docs.get_note(conn, note.slug) is not None


def test_publish_pushes_after_persisting(conn: sqlite3.Connection) -> None:
    seen: list[tuple[str, str | None]] = []

    def pusher(text: str, *, settings: config.Settings, title: str | None = None):
        seen.append((text, title))
        return notify.PushResult(ok=True, status=200)

    note, result = brief.publish(
        conn, title="Brief 2026-08-04", body="the body", kind="brief",
        push=True, settings=config.Settings(ntfy_topic="t"), pusher=pusher,
        at="2026-08-04T07:00:00",
    )
    assert seen == [("the body", "Brief 2026-08-04")]
    assert result is not None and result.ok is True
    assert docs.get_note(conn, note.slug) is not None


def test_the_note_is_on_disk_before_the_push_is_attempted(tmp_path: Path) -> None:
    """The spec invariant, tested the only way that actually proves ordering:
    the pusher reads the database on a second connection and finds the row."""
    path = tmp_path / "brief#?%literal.db"
    conn = db.connect(path)
    db.init_schema(conn)
    seen: list[str] = []

    def peeking(text: str, *, settings: config.Settings, title: str | None = None):
        other = db.connect(path, read_only=True)
        try:
            seen.extend(r["slug"] for r in other.execute("SELECT slug FROM note"))
        finally:
            other.close()
        raise RuntimeError("ntfy is on fire")

    try:
        note, result = brief.publish(
            conn, title="Brief 2026-08-04", body="body", kind="brief",
            push=True, settings=config.Settings(ntfy_topic="t"), pusher=peeking,
            at="2026-08-04T07:00:00",
        )
        assert seen == [note.slug]
        assert result is not None and result.ok is False
        assert docs.get_note(conn, note.slug) is not None
    finally:
        conn.close()


def test_a_raising_pusher_does_not_lose_the_brief(conn: sqlite3.Connection) -> None:
    def exploding(text: str, *, settings: config.Settings, title: str | None = None):
        raise RuntimeError("ntfy is on fire")

    note, result = brief.publish(
        conn, title="Brief 2026-08-04", body="body", kind="brief",
        push=True, settings=config.Settings(ntfy_topic="t"), pusher=exploding,
        at="2026-08-04T07:00:00",
    )
    assert result is not None
    assert result.ok is False
    assert result.error is not None and "ntfy is on fire" in result.error
    stored = docs.get_note(conn, note.slug)
    assert stored is not None and stored.body == "body"


def test_a_failed_push_is_recorded_as_an_event(conn: sqlite3.Connection) -> None:
    def failing(text: str, *, settings: config.Settings, title: str | None = None):
        return notify.PushResult(ok=False, error="URLError: no route to host")

    note, _ = brief.publish(
        conn, title="Brief 2026-08-04", body="body", kind="brief",
        push=True, settings=config.Settings(ntfy_topic="t"), pusher=failing,
        at="2026-08-04T07:00:00",
    )
    rows = conn.execute(
        "SELECT field, new FROM event WHERE note_slug = ? AND field = 'push'",
        (note.slug,),
    ).fetchall()
    assert len(rows) == 1
    assert "no route to host" in rows[0]["new"]


def test_a_successful_push_is_recorded_too(conn: sqlite3.Connection) -> None:
    def ok(text: str, *, settings: config.Settings, title: str | None = None):
        return notify.PushResult(ok=True, status=200)

    note, _ = brief.publish(
        conn, title="Brief 2026-08-04", body="body", kind="brief",
        push=True, settings=config.Settings(ntfy_topic="t"), pusher=ok,
        at="2026-08-04T07:00:00",
    )
    row = conn.execute(
        "SELECT new FROM event WHERE note_slug = ? AND field = 'push'", (note.slug,)
    ).fetchone()
    assert row["new"] == "ok"


def _close(conn: sqlite3.Connection, key: str, *, at: str) -> None:
    """Close a fixture task without making fake test status into evidence."""
    items.update_item(conn, key, expected_revision=items.require_item(conn, key).revision, test_status="green", at=at)
    items.update_item(conn, key, expected_revision=items.require_item(conn, key).revision, status="done", force=True, reason="digest fixture", at=at)


def test_digest_lists_what_closed_that_day(conn: sqlite3.Connection) -> None:
    _seed(conn)
    _close(conn, "AUTH-3", at="2026-08-04T15:00:00")
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert [i.key for i in result.done] == ["AUTH-3"]


def test_digest_ignores_what_closed_on_another_day(conn: sqlite3.Connection) -> None:
    _seed(conn)
    _close(conn, "AUTH-3", at="2026-08-03T15:00:00")
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert result.done == ()


def test_digest_carries_the_still_red_tests(conn: sqlite3.Connection) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-4", expected_revision=items.require_item(conn, "AUTH-4").revision, test_status="red", at="2026-08-04T15:00:00")
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert [i.key for i in result.red] == ["AUTH-4"]


def test_a_forced_done_needs_attention(conn: sqlite3.Connection) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-3", expected_revision=items.require_item(conn, "AUTH-3").revision, test_status="red", at="2026-08-04T14:00:00")
    items.update_item(
        conn, "AUTH-3", expected_revision=items.require_item(conn, "AUTH-3").revision, status="done", force=True,
        reason="flaky runner, verified by hand", at="2026-08-04T15:00:00",
    )
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert [e.field for e in result.attention] == ["done_forced"]
    assert result.attention[0].new == "flaky runner, verified by hand"


def test_a_failed_push_needs_attention(conn: sqlite3.Connection) -> None:
    def failing(text: str, *, settings: config.Settings, title: str | None = None):
        return notify.PushResult(ok=False, error="URLError: no route to host")

    brief.publish(
        conn, title="Brief 2026-08-04", body="body", kind="brief", push=True,
        settings=config.Settings(ntfy_topic="t"), pusher=failing,
        at="2026-08-04T07:00:00",
    )
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert [e.field for e in result.attention] == ["push"]


def test_a_successful_push_does_not_need_attention(conn: sqlite3.Connection) -> None:
    def ok(text: str, *, settings: config.Settings, title: str | None = None):
        return notify.PushResult(ok=True, status=200)

    brief.publish(
        conn, title="Brief 2026-08-04", body="body", kind="brief", push=True,
        settings=config.Settings(ntfy_topic="t"), pusher=ok,
        at="2026-08-04T07:00:00",
    )
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert result.attention == ()


def test_activity_splits_human_from_agent(conn: sqlite3.Connection) -> None:
    docs.create_note(conn, title="Mine", at="2026-08-04T09:00:00")
    docs.create_note(conn, title="Theirs", actor="agent:claude", at="2026-08-04T10:00:00")
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert (result.human_events, result.agent_events) == (1, 1)
    assert result.total_events == 2


def test_activity_counts_only_that_day(conn: sqlite3.Connection) -> None:
    docs.create_note(conn, title="Old", at="2026-08-03T09:00:00")
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert result.total_events == 0


def test_digest_identifies_attention_events_on_goals(conn: sqlite3.Connection) -> None:
    goal = docs.create_goal(conn, title="Ship", at="2026-08-04T09:00:00")
    events.record(
        conn, field="push", new="failed", goal_slug=goal.slug,
        at="2026-08-04T10:00:00",
    )
    conn.commit()

    text = brief.render_digest(brief.build_digest(conn, at="2026-08-04T18:00:00"))

    assert goal.slug in text


def test_render_digest_names_every_section_even_when_empty(
    conn: sqlite3.Connection,
) -> None:
    text = brief.render_digest(brief.build_digest(conn, at="2026-08-04T18:00:00"))
    assert "Digest 2026-08-04" in text
    assert "Closed (0)" in text
    assert "Red tests (0)" in text
    assert "Needs attention (0)" in text
    assert "Activity: 0 events (0 human, 0 agent)" in text


def test_digest_publishes_under_its_own_kind(conn: sqlite3.Connection) -> None:
    digest = brief.build_digest(conn, at="2026-08-04T18:00:00")
    note, result = brief.publish(
        conn, title=f"Digest {digest.date}", body=brief.render_digest(digest),
        kind="digest", at=digest.at,
    )
    assert result is None
    stored = docs.get_note(conn, note.slug)
    assert stored is not None and stored.kind == "digest"
