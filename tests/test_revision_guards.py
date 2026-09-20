"""CAS and lease checks for existing-item writers."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from onigiri import cli, config, db, items, runner
from onigiri.web import app as web_app


NOW = "2026-09-19T12:00:00"


def _project(conn: sqlite3.Connection) -> str:
    return items.create_item(
        conn, kind="project", title="Auth", project_slug="AUTH", at=NOW
    ).key


def _state(conn: sqlite3.Connection, key: str) -> tuple[tuple[object, ...], list[tuple[object, ...]]]:
    row = conn.execute(
        "SELECT revision,title,claim_owner,claim_session,claim_token,claim_expires_at "
        "FROM item WHERE key = ?", (key,)
    ).fetchone()
    events = conn.execute(
        "SELECT field,old,new,actor FROM event WHERE item_key = ? ORDER BY id", (key,)
    ).fetchall()
    return tuple(row), [tuple(event) for event in events]


def test_update_requires_observed_revision_without_writing(conn: sqlite3.Connection) -> None:
    key = _project(conn)
    before = _state(conn, key)

    with pytest.raises(items.RevisionConflict, match="expected_revision"):
        items.update_item(conn, key, title="New")

    assert _state(conn, key) == before


def test_stale_update_leaves_item_and_events_unchanged(conn: sqlite3.Connection) -> None:
    key = _project(conn)
    observed = items.require_item(conn, key).revision
    items.update_item(conn, key, title="First", expected_revision=observed, at=NOW)
    before = _state(conn, key)

    with pytest.raises(items.RevisionConflict, match="stale"):
        items.update_item(conn, key, title="Second", expected_revision=observed, at=NOW)

    assert _state(conn, key) == before


def test_claimed_write_requires_current_credentials_even_when_noop(
    conn: sqlite3.Connection,
) -> None:
    key = _project(conn)
    acquired = items.claim(
        conn, key, owner="agent:one", session="run-1", expected_revision=1, at=NOW
    )
    before = _state(conn, key)

    with pytest.raises(items.ClaimError, match="credentials"):
        items.update_item(
            conn, key, title="Auth", expected_revision=acquired.item.revision, at=NOW
        )

    assert _state(conn, key) == before


def test_test_result_rejects_a_stale_observation_without_events(
    conn: sqlite3.Connection,
) -> None:
    key = _project(conn)
    observed = items.require_item(conn, key).revision
    items.update_item(conn, key, title="Changed", expected_revision=observed, at=NOW)
    before = _state(conn, key)
    run = runner.TestRun("green", (), 0, "", "", False, 0.1)

    with pytest.raises(items.RevisionConflict, match="stale"):
        items.record_test_result(conn, key, run, expected_revision=observed, at=NOW)

    assert _state(conn, key) == before


def test_web_move_requires_revision_and_returns_conflict(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    conn = db.connect(tmp_path / "onigiri.db")
    db.init_schema(conn)
    key = _project(conn)
    try:
        client = TestClient(web_app.create_app(), base_url="http://127.0.0.1:8766")
        assert client.post(f"/api/items/{key}/move", json={"status": "working"}).status_code == 422
        response = client.post(
            f"/api/items/{key}/move", json={"status": "working", "expected_revision": 1}
        )
        assert response.status_code == 200
        stale = client.post(
            f"/api/items/{key}/move", json={"status": "waiting", "expected_revision": 1}
        )
        assert stale.status_code == 409
    finally:
        conn.close()


def test_cli_rejects_a_stale_revision_without_overwriting(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    assert cli.main(["add", "--kind", "project", "--title", "Auth", "--slug", "AUTH"]) == 0
    assert cli.main([
        "set", "AUTH", "--title", "First", "--expected-revision", "1",
    ]) == 0
    assert cli.main([
        "set", "AUTH", "--title", "Second", "--expected-revision", "1",
    ]) == 2
    conn = db.connect(config.db_path())
    try:
        assert items.require_item(conn, "AUTH").title == "First"
    finally:
        conn.close()


def test_renew_rejects_a_stale_revision_without_writing(conn: sqlite3.Connection) -> None:
    key = _project(conn)
    acquired = items.claim(
        conn, key, owner="agent:one", session="run-1", expected_revision=1, at=NOW
    )
    before = _state(conn, key)

    with pytest.raises(items.RevisionConflict, match="stale"):
        items.renew(
            conn, key, owner="agent:one", session="run-1", token=acquired.claim_token,
            expected_revision=1, at=NOW,
        )

    assert _state(conn, key) == before


def test_move_rejects_a_reclaimed_same_owner_descendant(conn: sqlite3.Connection) -> None:
    project = _project(conn)
    first_epic = items.create_item(conn, kind="epic", title="One", parent_key=project, at=NOW)
    second_epic = items.create_item(conn, kind="epic", title="Two", parent_key=project, at=NOW)
    story = items.create_item(conn, kind="story", title="Story", parent_key=first_epic.key, at=NOW)
    task = items.create_item(conn, kind="task", title="Task", parent_key=story.key, at=NOW)
    root = items.claim(
        conn, story.key, owner="agent:one", session="run-1", expected_revision=1, at=NOW
    )
    first = items.claim(
        conn, task.key, owner="agent:one", session="run-1", expected_revision=1,
        lease_seconds=1, at=NOW,
    )
    items.claim(
        conn, task.key, owner="agent:one", session="run-1", expected_revision=2,
        takeover=True, at="2026-09-19T12:00:02",
    )
    before = _state(conn, story.key), _state(conn, task.key)

    with pytest.raises(items.ClaimError, match="claimed descendant"):
        items.move_item(
            conn, story.key, second_epic.key, expected_revision=root.item.revision,
            actor="agent:one", session="run-1", claim_token=root.claim_token, at=NOW,
        )

    assert first.claim_token
    assert (_state(conn, story.key), _state(conn, task.key)) == before


def test_move_override_revokes_claimed_descendant_and_audits_it(conn: sqlite3.Connection) -> None:
    project = _project(conn)
    first_epic = items.create_item(conn, kind="epic", title="One", parent_key=project, at=NOW)
    second_epic = items.create_item(conn, kind="epic", title="Two", parent_key=project, at=NOW)
    story = items.create_item(conn, kind="story", title="Story", parent_key=first_epic.key, at=NOW)
    task = items.create_item(conn, kind="task", title="Task", parent_key=story.key, at=NOW)
    items.claim(conn, task.key, owner="agent:one", session="run-1", expected_revision=1, at=NOW)

    moved = items.move_item(
        conn, story.key, second_epic.key, expected_revision=1, override_claim=True,
        reason="moving the worktree", at=NOW,
    )

    descendant = items.require_item(conn, task.key)
    assert moved.revision == 2 and descendant.revision == 3
    assert descendant.claim_owner is None
    audit = conn.execute(
        "SELECT new, actor FROM event WHERE item_key = ? AND field = 'claim_overridden'",
        (task.key,),
    ).fetchone()
    assert audit is not None and audit["actor"] == "human"
    assert "agent:one" in audit["new"] and "moving the worktree" in audit["new"]


def test_event_failure_rolls_back_a_cas_update(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = _project(conn)
    before = _state(conn, key)

    def fail_event(*args: object, **kwargs: object) -> None:
        raise RuntimeError("event sink failed")

    monkeypatch.setattr(items.events, "record", fail_event)
    with pytest.raises(RuntimeError, match="event sink failed"):
        items.update_item(conn, key, title="Changed", expected_revision=1, at=NOW)

    assert _state(conn, key) == before
