import dataclasses
import sqlite3
from pathlib import Path

import pytest

from onigiri import brief, config, db, docs, items, notify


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
    # Green first, then done: the Done gate reads the item as it was *before*
    # the call, so a green submitted alongside `done` is not evidence.
    items.update_item(conn, "AUTH-3", test_status="green")
    items.update_item(conn, "AUTH-3", status="done")
    items.update_item(conn, "AUTH-4", status="dropped")
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert result.due == ()


def test_working_items_are_listed(conn: sqlite3.Connection) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-6", status="working")
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert [i.key for i in result.working] == ["AUTH-6"]


def test_red_tests_are_listed_and_closed_ones_are_not(
    conn: sqlite3.Connection,
) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-3", test_status="red")
    items.update_item(conn, "AUTH-4", test_status="red")
    # Closing a red task is possible, but only on the record.
    items.update_item(
        conn, "AUTH-4", status="done", force=True, reason="verified by hand"
    )
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert [i.key for i in result.red] == ["AUTH-3"]


def test_unfiled_counts_cover_all_three_types(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="task", title="Loose task", project_slug="INBOX")
    docs.create_note(conn, title="Loose note")
    docs.create_goal(conn, title="Loose goal")
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert result.unfiled_items == 1
    assert result.unfiled_notes == 1
    assert result.unfiled_goals == 1
    assert result.unfiled_total == 3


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
    assert "Unfiled: 0 items, 0 notes, 0 goals" in text
    assert "none" in text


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
    path = tmp_path / "brief.db"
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
