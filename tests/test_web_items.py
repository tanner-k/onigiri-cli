"""Fixture-backed create and edit flows used by the browser and desktop window."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from onigiri import db, items
from onigiri.web import app as web_app


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    conn = db.connect(tmp_path / "onigiri.db")
    db.init_schema(conn)
    yield conn
    conn.close()


@pytest.fixture()
def client(store: sqlite3.Connection) -> TestClient:
    return TestClient(web_app.create_app(), base_url="http://127.0.0.1:8766")


def tree(store: sqlite3.Connection) -> tuple[str, str, str, str]:
    project = items.create_item(store, kind="project", title="Auth", project_slug="AUTH")
    epic = items.create_item(store, kind="epic", title="Release", parent_key=project.key)
    story = items.create_item(store, kind="story", title="Login", parent_key=epic.key)
    task = items.create_item(store, kind="task", title="Build", parent_key=story.key)
    return project.key, epic.key, story.key, task.key


def test_api_creates_full_hierarchy_with_backlog_default(client: TestClient, store: sqlite3.Connection) -> None:
    project = client.post("/api/items", json={"kind": "project", "title": "Billing", "project_slug": "BILL"})
    assert project.status_code == 201
    parent = project.json()["key"]
    assert parent == "BILL"
    for kind in ("epic", "story", "task"):
        response = client.post("/api/items", json={"kind": kind, "title": kind.title(), "parent_key": parent})
        assert response.status_code == 201
        item = items.require_item(store, response.json()["key"])
        assert item.status == "backlog" and item.parent_id == items.require_item(store, parent).id
        parent = item.key


def test_api_edits_fields_and_clears_body_and_due(client: TestClient, store: sqlite3.Connection) -> None:
    task = tree(store)[-1]
    first = client.post(f"/api/items/{task}", json={
        "expected_revision": 1, "title": "Ship", "body": "Details", "status": "working",
        "priority": 4, "due": "2026-10-30",
    })
    assert first.status_code == 200
    assert first.json()["due"] == "2026-10-30"
    second = client.post(f"/api/items/{task}", json={
        "expected_revision": first.json()["revision"], "title": "Ship", "body": "",
        "status": "working", "priority": 4, "due": None,
    })
    assert second.status_code == 200
    current = items.require_item(store, task)
    assert (current.body, current.due, current.priority) == ("", None, 4)
    assert store.execute("SELECT COUNT(*) FROM event WHERE item_key = ? AND field = 'due'", (task,)).fetchone()[0] == 2


def test_api_rejects_invalid_parent_and_unknown_fields(client: TestClient, store: sqlite3.Connection) -> None:
    project, _, _, task = tree(store)
    assert client.post("/api/items", json={"kind": "task", "title": "Bad", "parent_key": project}).status_code == 422
    assert client.post("/api/items", json={"kind": "project", "title": "Bad", "surprise": 1}).status_code == 422
    assert client.post(f"/api/items/{task}", json={"expected_revision": 1, "title": "x", "body": "", "status": "working", "priority": 0, "due": None, "surprise": 1}).status_code == 422
    assert client.post(f"/api/items/{task}/move", json={"expected_revision": 1, "status": "working", "surprise": 1}).status_code == 422


def test_create_normalizes_blank_optional_fields(client: TestClient) -> None:
    project = client.post("/api/items", json={
        "kind": "project", "title": "Release Reports", "project_slug": "", "parent_key": "",
        "body": "", "due": None,
    })
    assert project.status_code == 201
    assert project.json()["key"] == "RELEASEREPORTS"
    assert client.post("/api/items", json={
        "kind": "epic", "title": "First epic", "parent_key": project.json()["key"],
    }).status_code == 201
    assert client.post("/api/items", json={
        "kind": "epic", "title": "No parent", "parent_key": "",
    }).status_code == 422


def test_api_refuses_stale_edit_and_claimed_item(client: TestClient, store: sqlite3.Connection) -> None:
    task = tree(store)[-1]
    payload = {"expected_revision": 1, "title": "Changed", "body": "", "status": "backlog", "priority": 0, "due": None}
    items.update_item(store, task, expected_revision=1, title="Someone else's change")
    stale = client.post(f"/api/items/{task}", json=payload)
    assert stale.status_code == 409 and "revision" in stale.json()["error"].lower()
    claimed = items.claim(store, task, expected_revision=2, owner="agent:test", session="s1")
    payload["expected_revision"] = claimed.item.revision
    refusal = client.post(f"/api/items/{task}", json=payload)
    assert refusal.status_code == 409 and "claim" in refusal.json()["error"].lower()
    assert items.require_item(store, task).title == "Someone else's change"


def test_api_done_gate_requires_real_evidence(client: TestClient, store: sqlite3.Connection) -> None:
    task = tree(store)[-1]
    response = client.post(f"/api/items/{task}", json={
        "expected_revision": 1, "title": "Build", "body": "", "status": "done", "priority": 0, "due": None,
    })
    assert response.status_code == 409
    assert items.require_item(store, task).status == "backlog"


def test_editor_routes_escape_content_and_offer_valid_parents(client: TestClient, store: sqlite3.Connection) -> None:
    project, epic, story, task = tree(store)
    items.update_item(store, task, expected_revision=1, title="<script>unsafe</script>", body="<img src=x>")
    edit = client.get(f"/item/{task}/edit")
    assert edit.status_code == 200
    assert "&lt;script&gt;unsafe&lt;/script&gt;" in edit.text
    assert "&lt;img src=x&gt;" in edit.text
    assert "<script>unsafe</script>" not in edit.text
    create = client.get("/items/new", params={"kind": "task", "parent": story})
    assert create.status_code == 200
    parent_select = create.text.split('<select id="item-parent"', 1)[1].split("</select>", 1)[0]
    assert f'value="{story}" selected' in parent_select
    assert f'value="{project}"' not in parent_select
    assert f'value="{epic}"' not in parent_select
    assert f'href="/item/{task}/edit"' in client.get(f"/item/{task}").text
    assert 'href="/items/new"' in client.get("/").text


def test_update_item_explicit_clear_due_preserves_omitted_semantics(store: sqlite3.Connection) -> None:
    task = tree(store)[-1]
    dated = items.update_item(store, task, expected_revision=1, due="2026-10-30")
    unchanged = items.update_item(store, task, expected_revision=dated.revision, title="Renamed")
    assert unchanged.due == "2026-10-30"
    cleared = items.update_item(store, task, expected_revision=unchanged.revision, clear_due=True)
    assert cleared.due is None
