"""Labels are flat and user-defined. The hierarchy already provides structure."""

from __future__ import annotations

import sqlite3

import pytest

from onigiri import docs, items, labels, query


def _task(conn: sqlite3.Connection, title: str = "log in") -> str:
    project = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    epic = items.create_item(conn, kind="epic", title="v1", parent_key=project.key)
    story = items.create_item(conn, kind="story", title="Login", parent_key=epic.key)
    return items.create_item(conn, kind="task", title=title, parent_key=story.key).key


def test_create_returns_a_label(conn: sqlite3.Connection) -> None:
    label = labels.create(conn, "bug", color="#c00")
    assert label.name == "bug"
    assert label.color == "#c00"


def test_create_is_idempotent_on_name(conn: sqlite3.Connection) -> None:
    first = labels.create(conn, "bug")
    assert labels.create(conn, "bug").id == first.id


def test_attach_creates_the_label_on_demand(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.attach(conn, key, "wip", actor="agent:claude")
    assert [lb.name for lb in labels.for_ident(conn, key)] == ["wip"]


def test_attach_writes_an_event(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.attach(conn, key, "wip", actor="agent:claude")
    row = conn.execute(
        "SELECT field, new, actor FROM event WHERE item_key = ? AND field = 'label'",
        (key,),
    ).fetchone()
    assert (row["new"], row["actor"]) == ("+wip", "agent:claude")


def test_attaching_twice_is_a_no_op(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.attach(conn, key, "wip")
    labels.attach(conn, key, "wip")
    assert len(labels.for_ident(conn, key)) == 1
    # Verify no-op writes no event.
    count = conn.execute(
        "SELECT COUNT(*) c FROM event WHERE item_key = ? AND field = 'label'",
        (key,),
    ).fetchone()["c"]
    assert count == 1


def test_detach_removes_it_and_writes_an_event(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.attach(conn, key, "wip")
    labels.detach(conn, key, "wip", actor="human")
    assert labels.for_ident(conn, key) == []
    row = conn.execute(
        "SELECT new FROM event WHERE item_key = ? AND new = '-wip'", (key,)
    ).fetchone()
    assert row is not None


def test_detaching_what_is_not_attached_is_a_no_op(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.detach(conn, key, "wip")  # must not raise
    # Verify no-op writes no event.
    count = conn.execute(
        "SELECT COUNT(*) c FROM event WHERE item_key = ? AND field = 'label'",
        (key,),
    ).fetchone()["c"]
    assert count == 0


def test_labels_work_on_notes_too(conn: sqlite3.Connection) -> None:
    note = docs.create_note(conn, title="Session expiry")
    labels.attach(conn, note.slug, "decision")
    assert [lb.name for lb in labels.for_ident(conn, note.slug)] == ["decision"]


def test_an_unknown_identifier_raises(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        labels.attach(conn, "NOPE-1", "wip")


def test_a_goal_cannot_be_labelled(conn: sqlite3.Connection) -> None:
    # Spec 4.4 defines two join tables. A goal is reached through `link`.
    goal = docs.create_goal(conn, title="Ship v1")
    with pytest.raises(labels.LabelError, match="goal"):
        labels.attach(conn, goal.slug, "wip")


def test_a_blank_name_is_refused(conn: sqlite3.Connection) -> None:
    with pytest.raises(labels.LabelError, match="empty"):
        labels.create(conn, "   ")


def test_deleting_an_item_removes_its_label_rows(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.attach(conn, key, "wip")
    conn.execute("DELETE FROM item WHERE key = ?", (key,))
    conn.commit()
    assert conn.execute("SELECT COUNT(*) c FROM item_label").fetchone()["c"] == 0


def test_list_items_filters_by_label(conn: sqlite3.Connection) -> None:
    project = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    epic = items.create_item(conn, kind="epic", title="v1", parent_key=project.key)
    story = items.create_item(conn, kind="story", title="Login", parent_key=epic.key)
    tagged = items.create_item(conn, kind="task", title="a", parent_key=story.key)
    items.create_item(conn, kind="task", title="b", parent_key=story.key)
    labels.attach(conn, tagged.key, "bug")
    assert [i.key for i in query.list_items(conn, label="bug")] == [tagged.key]


def test_the_label_filter_composes_with_the_others(conn: sqlite3.Connection) -> None:
    project = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    epic = items.create_item(conn, kind="epic", title="v1", parent_key=project.key)
    story = items.create_item(conn, kind="story", title="Login", parent_key=epic.key)
    one = items.create_item(conn, kind="task", title="a", parent_key=story.key)
    two = items.create_item(conn, kind="task", title="b", parent_key=story.key)
    labels.attach(conn, one.key, "bug")
    labels.attach(conn, two.key, "bug")
    items.update_item(conn, two.key, status="working")
    assert [i.key for i in query.list_items(conn, label="bug", status="working")] == [
        two.key
    ]


def test_a_note_and_a_goal_may_share_a_slug(conn: sqlite3.Connection) -> None:
    # unique_slug only looks within one table, so this is reachable in normal
    # use — and links.resolve checks goals before notes.
    goal = docs.create_goal(conn, title="Exercise every day")
    note = docs.create_note(conn, title="Exercise every day")
    assert goal.slug == note.slug


def test_labels_on_a_note_shadowed_by_a_goal(conn: sqlite3.Connection) -> None:
    """The 500 on the notes page: a goal of the same slug hijacked the lookup.

    Without `type_` this raises LabelError — links.resolve hands back the goal
    and the note, which is perfectly labellable, gets refused.
    """
    docs.create_goal(conn, title="Exercise every day")
    note = docs.create_note(conn, title="Exercise every day")
    labels.attach(conn, note.slug, "health", type_="note")
    assert [lb.name for lb in labels.for_ident(conn, note.slug, type_="note")] == [
        "health"
    ]


def test_an_untyped_lookup_still_refuses_a_goal(conn: sqlite3.Connection) -> None:
    goal = docs.create_goal(conn, title="Ship v1")
    with pytest.raises(labels.LabelError, match="goal"):
        labels.for_ident(conn, goal.slug)


def test_a_typed_lookup_reports_a_missing_row(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        labels.for_ident(conn, "no-such-note", type_="note")
