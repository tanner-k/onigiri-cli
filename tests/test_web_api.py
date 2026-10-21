"""Tests for the board's move endpoint — the Done gate enforced over HTTP.

Mirrors the fixture pattern in test_web_views.py: `store` is a writable
handle to the same file the app's read-only routes serve, `client` drives the
app itself. The move endpoint uses the app's writable connection, so `client`
alone is enough to mutate — `store` is here for the assertions that must
outlive the response (event rows, position, status unchanged on a refusal).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from onigiri import db, docs, events, items, memory
from onigiri.web import app as web_app

NOW = "2026-08-03T12:00:00"


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    """Writable handle to the same database the app's connections open."""
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    conn = db.connect(tmp_path / "onigiri.db")
    db.init_schema(conn)
    yield conn
    conn.close()


@pytest.fixture()
def client(store: sqlite3.Connection) -> TestClient:
    """A TestClient against the app backed by ``store``.

    ``base_url`` must be loopback — TestClient otherwise sends ``Host:
    testserver``, which the app's DNS-rebinding guard correctly refuses (421).
    """
    return TestClient(web_app.create_app(), base_url="http://127.0.0.1:8766")


def _tree(conn: sqlite3.Connection) -> dict[str, str]:
    """A project -> epic -> story -> three tasks chain, satisfying the
    hierarchy triggers (a task's parent must be a story, not a project
    directly)."""
    p = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW).key
    e = items.create_item(conn, kind="epic", title="v1", parent_key=p, at=NOW).key
    s = items.create_item(conn, kind="story", title="Login", parent_key=e, at=NOW).key
    t1 = items.create_item(conn, kind="task", title="Write tests", parent_key=s, at=NOW).key
    t2 = items.create_item(conn, kind="task", title="Implement", parent_key=s, at=NOW).key
    t3 = items.create_item(conn, kind="task", title="Review", parent_key=s, at=NOW).key
    return {"p": p, "e": e, "s": s, "t1": t1, "t2": t2, "t3": t3}


def _move(
    client: TestClient, conn: sqlite3.Connection, key: str, **payload: object
):
    return client.post(
        f"/api/items/{key}/move",
        json={
            **payload,
            "expected_revision": items.require_item(conn, key).revision,
        },
    )


def test_dragging_a_card_moves_it(client: TestClient, store: sqlite3.Connection) -> None:
    k = _tree(store)
    response = _move(client, store, k["t1"], status="working")
    assert response.status_code == 200
    body = response.json()
    assert body["key"] == k["t1"]
    assert body["status"] == "working"
    assert items.get_item(store, k["t1"]).status == "working"


def test_dropping_into_an_empty_column_lands_at_zero(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    response = _move(client, store, k["t1"], status="waiting")
    assert response.status_code == 200
    assert response.json()["position"] == 0


def test_dropping_between_two_cards_lands_between_them(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    # Two cards already in "working" with distinct positions.
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", position=1.0, at=NOW)
    items.update_item(store, k["t2"], expected_revision=items.require_item(store, k["t2"]).revision, status="working", position=2.0, at=NOW)

    response = _move(client, store, k["t3"], status="working", after=k["t1"], before=k["t2"])
    assert response.status_code == 200
    position = response.json()["position"]
    assert 1.0 < position < 2.0


def test_dropping_at_the_top_of_a_column(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", position=5.0, at=NOW)

    response = _move(client, store, k["t2"], status="working", before=k["t1"])
    assert response.status_code == 200
    assert response.json()["position"] < 5.0


def test_dropping_at_the_bottom_of_a_column(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", position=5.0, at=NOW)

    response = _move(client, store, k["t2"], status="working", after=k["t1"])
    assert response.status_code == 200
    assert response.json()["position"] > 5.0


def test_the_done_gate_refuses_a_red_task_with_409(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, test_target="tests/t.py::x", at=NOW)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, test_status="red", at=NOW)

    response = _move(client, store, k["t1"], status="done")
    assert response.status_code == 409
    assert "test" in response.json()["error"].lower()
    assert items.get_item(store, k["t1"]).status != "done"


def test_an_unknown_key_is_404(client: TestClient, store: sqlite3.Connection) -> None:
    response = client.post(
        "/api/items/NOPE-9/move", json={"status": "working", "expected_revision": 1}
    )
    assert response.status_code == 404


def test_an_unknown_status_is_422(client: TestClient, store: sqlite3.Connection) -> None:
    k = _tree(store)
    response = _move(client, store, k["t1"], status="bogus")
    assert response.status_code == 422


def test_a_move_writes_an_event_attributed_to_the_browser(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    _move(client, store, k["t1"], status="working")
    history = events.for_item(store, k["t1"])
    status_events = [e for e in history if e.field == "status"]
    assert len(status_events) == 1
    assert status_events[0].new == "working"
    assert status_events[0].actor == "human"


def test_a_neighbor_key_that_does_not_exist_is_ignored(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    response = _move(client, store, k["t1"], status="working", after="NOPE-9")
    assert response.status_code == 200
    assert response.json()["position"] == 0.0


def test_a_neighbor_key_naming_the_moved_card_itself_is_ignored(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", position=5.0, at=NOW)

    response = _move(client, store, k["t1"], status="working", after=k["t1"])
    assert response.status_code == 200
    assert response.json()["position"] == 0.0


def test_a_neighbor_in_a_different_column_is_ignored(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    # t1 sits in "waiting", not the "working" column the drop targets.
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="waiting", position=5.0, at=NOW)

    response = _move(client, store, k["t2"], status="working", after=k["t1"])
    assert response.status_code == 200
    assert response.json()["position"] == 0.0


def test_equal_neighbor_positions_land_strictly_after_the_after_card(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", position=3.0, at=NOW)
    items.update_item(store, k["t2"], expected_revision=items.require_item(store, k["t2"]).revision, status="working", position=3.0, at=NOW)

    response = _move(client, store, k["t3"], status="working", after=k["t1"], before=k["t2"])
    assert response.status_code == 200
    assert response.json()["position"] == 4.0


def test_saving_a_note_persists_the_body(
    client: TestClient, store: sqlite3.Connection
) -> None:
    note = docs.create_note(store, title="Draft", body="v1", at=NOW)
    response = client.post(f"/api/notes/{note.slug}", json={"body": "v2"})
    assert response.status_code == 200
    assert response.json()["body"] == "v2"
    assert docs.get_note(store, note.slug).body == "v2"


def test_saving_a_note_writes_an_event(
    client: TestClient, store: sqlite3.Connection
) -> None:
    # events.for_item only reads item_key; a note's history lives under
    # note_slug, so this reads the event table directly rather than through
    # a helper that does not cover notes.
    note = docs.create_note(store, title="Draft", body="v1", at=NOW)
    client.post(f"/api/notes/{note.slug}", json={"body": "v2"})
    rows = store.execute(
        "SELECT * FROM event WHERE note_slug = ? AND field = 'body'", (note.slug,)
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["new"] == "v2"
    assert rows[0]["actor"] == "human"


def test_web_note_save_refuses_current_memory(
    client: TestClient, store: sqlite3.Connection
) -> None:
    items.create_item(store, kind="project", title="Auth", project_slug="AUTH", at=NOW)
    note = memory.record(
        store, project="AUTH", kind="decision", title="Rotate tokens", body="v1",
        excerpt="ship it", session="S1", at=NOW,
    )

    response = client.post(f"/api/notes/{note.slug}", json={"body": "v2"})

    assert response.status_code == 409
    assert "oni memory replace" in response.json()["error"]
    assert docs.get_note(store, note.slug).body == "v1"


def test_saving_an_unknown_note_slug_is_404(
    client: TestClient, store: sqlite3.Connection
) -> None:
    response = client.post("/api/notes/NOPE-9", json={"body": "v2"})
    assert response.status_code == 404


def test_a_form_encoded_move_is_rejected_and_does_not_mutate(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """The third, accidental layer of `docs/web.md`'s security model: a
    cross-origin form POST arrives as `application/x-www-form-urlencoded`,
    which Pydantic cannot parse as the `Move` model, so it never reaches
    `items.update_item`."""
    k = _tree(store)
    response = client.post(f"/api/items/{k['t1']}/move", data={"status": "working"})
    assert response.status_code == 422
    assert items.get_item(store, k["t1"]).status == "backlog"


def test_a_text_plain_move_is_rejected_and_does_not_mutate(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """Same defence, the other shape a form submission can take: valid JSON
    text, but a Content-Type FastAPI does not parse as JSON."""
    k = _tree(store)
    response = client.post(
        f"/api/items/{k['t1']}/move",
        content=b'{"status": "working"}',
        headers={"Content-Type": "text/plain"},
    )
    assert response.status_code == 422
    assert items.get_item(store, k["t1"]).status == "backlog"


def _goal_edit(**changes: object) -> dict[str, object]:
    return {
        "title": "Updated goal",
        "body": "Updated body",
        "status": "met",
        "measure": "Revenue",
        "target": "$1m",
        "accountability": "Pat",
        "checkin_cadence": "weekly",
        **changes,
    }


def test_saving_a_goal_persists_every_field_and_writes_a_goal_event(
    client: TestClient, store: sqlite3.Connection
) -> None:
    goal = docs.create_goal(store, title="Draft", body="v1", at=NOW)
    response = client.post(
        f"/api/goals/{goal.slug}",
        json=_goal_edit(accountability="  ", checkin_cadence="\t"),
    )

    assert response.status_code == 200
    assert response.json() == {
        **_goal_edit(accountability=None, checkin_cadence=None),
        "id": goal.id,
        "slug": goal.slug,
        "created_at": NOW,
        "updated_at": response.json()["updated_at"],
    }
    saved = docs.get_goal(store, goal.slug)
    assert saved is not None
    assert saved.accountability is None and saved.checkin_cadence is None
    event = store.execute(
        "SELECT goal_slug, note_slug FROM event WHERE goal_slug = ? AND field = 'title'",
        (goal.slug,),
    ).fetchone()
    assert event["goal_slug"] == goal.slug
    assert event["note_slug"] is None


def test_saving_a_goal_rejects_unknown_fields_and_invalid_status(
    client: TestClient, store: sqlite3.Connection
) -> None:
    goal = docs.create_goal(store, title="Draft", at=NOW)
    assert client.post(f"/api/goals/{goal.slug}", json=_goal_edit(extra="no")).status_code == 422
    assert client.post(f"/api/goals/{goal.slug}", json=_goal_edit(status="bogus")).status_code == 422


def test_saving_an_unknown_goal_is_404(
    client: TestClient, store: sqlite3.Connection
) -> None:
    assert client.post("/api/goals/nope", json=_goal_edit()).status_code == 404
