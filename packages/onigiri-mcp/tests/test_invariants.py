import asyncio
import json
import sqlite3
from contextlib import closing
from threading import Barrier
from time import monotonic

import httpx2
import pytest
from mcp import MCPError

from onigiri import db, events, items, keys, links, repos, runner
from onigiri_mcp.server import create_server
from onigiri_mcp.store import StoreUnavailable

from conftest import (
    OWNER, OWNER_BEARER, STORY, TASK, WRITE_ARGS, client_for, error, state, value,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def closed_connections(monkeypatch):
    closed = set()
    original_connect = sqlite3.connect

    class TrackedConnection(sqlite3.Connection):
        def close(self):
            super().close()
            closed.add(self)

    def connect(*args, **kwargs):
        return original_connect(*args, **kwargs, factory=TrackedConnection)

    monkeypatch.setattr(sqlite3, "connect", connect)
    return closed


async def test_revision_conflict_and_noop_do_not_change_state(client, sql):
    changed = await value(client, "set_status", **WRITE_ARGS["set_status"])
    after = state(sql)
    await error(client, "set_status", "revision_conflict", **WRITE_ARGS["set_status"])
    assert await value(client, "set_status", key=TASK, status="working", expected_revision=2) == changed
    assert state(sql) == after


@pytest.mark.parametrize("at", [None, "2000-01-01T00:00:00"])
async def test_active_and_retained_expired_claims_refuse_even_noops(client, sql, at):
    claim = items.claim(sql, TASK, expected_revision=1, owner="fixture-owner",
                        session="fixture-session", lease_seconds=60, at=at)
    before = state(sql)
    for status in ("working", claim.item.status):
        await error(client, "set_status", "item_claimed", key=TASK, status=status,
                    expected_revision=claim.item.revision)
    assert state(sql) == before


def record_evidence(conn, key, source="not_applicable", repository=None):
    item = items.require_item(conn, key)
    na = source == "not_applicable"
    return items.record_test_result(
        conn, key, runner.TestRun("none" if na else "green", (), None, "", "", False, 0.1),
        expected_revision=item.revision,
        evidence={
            "source": source, "outcome": "not_applicable" if na else "green",
            "target": item.test_target, "argv": ["pytest"] if source == "local" else None,
            "started_at": None, "finished_at": None, "duration_s": None,
            "repository": repository.identity if repository else None,
            "worktree": repository.path if source == "local" else None,
            "commit": "fixture-commit" if repository else None, "dirty": False if repository else None,
            "source_fingerprint_before": "fixture-digest" if source == "local" else None,
            "source_fingerprint_after": "fixture-digest" if source == "local" else None,
            "reason": "fixture documentation only" if na else None,
            "ci_run_url": "https://ci.invalid/run/1" if source == "ci" else None,
            "ci_run_id": "1" if source == "ci" else None,
        },
    )


async def test_done_gate_and_already_done_noop(client, sql):
    before = state(sql)
    await error(client, "set_status", "completion_refused", key=TASK, status="done", expected_revision=1)
    assert state(sql) == before

    green = items.update_item(sql, TASK, expected_revision=1, test_status="green")
    before = state(sql)
    await error(client, "set_status", "completion_refused", key=TASK, status="done", expected_revision=green.revision)
    assert state(sql) == before

    checked = record_evidence(sql, TASK)
    done = await value(client, "set_status", key=TASK, status="done", expected_revision=checked.revision)
    changed = items.update_item(sql, TASK, expected_revision=done["revision"], test_target="tests/test_scope.py")
    assert items.assess_completion_evidence(sql, changed).state == "stale"
    before = state(sql)
    assert await value(client, "set_status", key=TASK, status="done", expected_revision=changed.revision) == {
        "data_type": "stored_data", "key": TASK, "status": "done", "revision": changed.revision,
    }
    assert state(sql) == before


@pytest.mark.parametrize("source", ["local", "ci"])
async def test_done_gate_uses_current_local_or_ci_evidence(client, sql, tmp_path, source, monkeypatch):
    repository = repos.add_repo(sql, tmp_path)
    items.update_item(sql, TASK, expected_revision=1, repo_id=repository.id, test_target="tests/test_fixture.py")
    recorded = record_evidence(sql, TASK, source, repository)
    identity = {"worktree": repository.path, "commit": "other-commit", "dirty": False,
                "fingerprint": "fixture-digest"}
    monkeypatch.setattr(runner, "capture_source_identity", lambda path: identity)
    before = state(sql)
    await error(client, "set_status", "completion_refused", key=TASK, status="done",
                expected_revision=recorded.revision)
    assert state(sql) == before
    identity["commit"] = "fixture-commit"
    assert (await value(client, "set_status", key=TASK, status="done",
                        expected_revision=recorded.revision))["status"] == "done"


@pytest.mark.parametrize("blocker", ["waiting ancestor", "dependency"])
async def test_done_blockers_still_apply_with_matching_evidence(client, sql, blocker):
    checked = record_evidence(sql, TASK)
    if blocker == "waiting ancestor":
        items.update_item(sql, STORY, expected_revision=1, status="waiting")
    else:
        blocked_by = items.create_item(sql, kind="task", parent_key=STORY, title="Blocker fixture")
        links.create_link(sql, blocked_by.key, "blocks", TASK, src_type="item", dst_type="item")
    before = state(sql)
    await error(client, "set_status", "completion_refused", key=TASK, status="done",
                expected_revision=checked.revision)
    assert state(sql) == before


async def test_dropping_is_ungated_and_reversible(client):
    dropped = await value(client, "set_status", key=TASK, status="dropped", expected_revision=1)
    assert dropped["status"] == "dropped"
    backlog = await value(client, "set_status", key=TASK, status="backlog", expected_revision=dropped["revision"])
    assert backlog["status"] == "backlog"


@pytest.mark.parametrize("tool", ["add_task", "capture_note"])
async def test_failed_create_rolls_back_and_does_not_log_exception(client, sql, tool, monkeypatch, caplog, capsys, closed_connections):
    caplog.set_level("INFO", logger="onigiri_mcp")
    before = state(sql)
    sentinel = "PRIVATE-SQL-PATH-BODY-SENTINEL"
    failed_connections = []

    def fail_event(conn, **kwargs):
        failed_connections.append(conn)
        raise RuntimeError(sentinel)

    monkeypatch.setattr(events, "record", fail_event)
    payload = await error(client, tool, "internal_error", **(WRITE_ARGS[tool] | {"title": sentinel, "body": sentinel}))
    assert state(sql) == before
    assert len(failed_connections) == 1
    assert failed_connections[0] in closed_connections
    out = capsys.readouterr()
    assert sentinel not in (json.dumps(payload) + caplog.text + out.out + out.err)
    assert OWNER_BEARER not in caplog.text
    assert "internal_error" in caplog.text and "RuntimeError" in caplog.text


async def test_concurrent_key_allocation_conflict_does_not_retry(app, sql, monkeypatch):
    next_key = keys.next_key
    barrier = Barrier(2)
    observed_keys = []

    def allocate(conn, slug):
        key = next_key(conn, slug)
        observed_keys.append(key)
        barrier.wait(timeout=5)
        return key

    monkeypatch.setattr(keys, "next_key", allocate)
    async with (app.router.lifespan_context(app), client_for(app) as first,
                client_for(app) as second):
        calls = await asyncio.gather(
            first.call_tool_mcp("add_task", {"parent_key": STORY, "title": "Concurrent fixture one"}),
            second.call_tool_mcp("add_task", {"parent_key": STORY, "title": "Concurrent fixture two"}),
        )
    assert len(observed_keys) == 2 and len(set(observed_keys)) == 1
    committed, = [call.structured_content for call in calls if not call.is_error]
    rejected, = [call for call in calls if call.is_error]
    assert json.loads(rejected.content[0].text)["code"] == "create_conflict"
    assert items.require_item(sql, committed["key"]).title == committed["title"]
    assert sql.execute("SELECT count(*) FROM item WHERE title LIKE 'Concurrent fixture %'").fetchone()[0] == 1


async def test_post_commit_response_loss_reconciles_without_second_create(app, sql):
    class DroppedCreateResponse(httpx2.ASGITransport):
        async def handle_async_request(self, request):
            response = await super().handle_async_request(request)
            if request.method == "POST" and b'"capture_note"' in request.content:
                await response.aclose()
                raise httpx2.ReadError("Fixture response lost after server finished", request=request)
            return response

    async with app.router.lifespan_context(app):
        with pytest.raises(httpx2.ReadError, match="Fixture response lost after server finished"):
            async with client_for(app, transport_factory=DroppedCreateResponse) as first:
                with pytest.raises(MCPError, match="Connection closed"):
                    await first.call_tool_mcp("capture_note", {"title": "Unconfirmed capture fixture"})
        async with client_for(app) as second:
            hits = (await value(second, "search_items", text="Unconfirmed capture fixture"))["hits"]
            assert len(hits) == 1 and hits[0]["kind"] == "note"
    assert sql.execute("SELECT count(*) FROM note").fetchone()[0] == 1
    assert sql.execute("SELECT count(*) FROM event WHERE note_slug IS NOT NULL").fetchone()[0] == 1


async def test_read_connection_is_read_only_and_closed_on_success_and_refusal(client, monkeypatch, closed_connections):
    connect = db.connect
    used = []

    def observe(path, *, read_only):
        assert read_only
        conn = connect(path, read_only=read_only)
        used.append(conn)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM event")
        return conn

    monkeypatch.setattr(db, "connect", observe)
    await value(client, "get_item", key=TASK)
    await error(client, "get_item", "not_found", key="MCP-9999")
    assert len(used) == 2
    assert set(used).issubset(closed_connections)


async def test_successful_write_closes_its_connection(client, monkeypatch, closed_connections):
    record = events.record
    used = []

    def observe(conn, **kwargs):
        used.append(conn)
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        return record(conn, **kwargs)

    monkeypatch.setattr(events, "record", observe)
    await value(client, "add_task", **WRITE_ARGS["add_task"])
    assert len(used) == 1
    assert used[0] in closed_connections


async def test_missing_store_does_not_get_created(tmp_path, auth):
    path = tmp_path / "missing.db"
    with pytest.raises(StoreUnavailable):
        create_server(path, OWNER, auth)
    assert not path.exists()


async def test_startup_requires_explicit_auth_and_numeric_identity(store, auth):
    with pytest.raises((ValueError, TypeError)):
        create_server(store, OWNER, None)
    for owner in ("", "1\n", "username", "01", "１２", 123):
        with pytest.raises((ValueError, TypeError)):
            create_server(store, owner, auth)


@pytest.mark.parametrize("version", [0, db.SCHEMA_VERSION - 1, db.SCHEMA_VERSION + 1])
async def test_incompatible_store_does_not_get_migrated(tmp_path, auth, version):
    path = tmp_path / "incompatible.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(f"PRAGMA user_version={version}")
        with pytest.raises(StoreUnavailable):
            create_server(path, OWNER, auth, allow_writes=True)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == version
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"


async def test_schema_change_after_startup_is_refused_without_enabling_wal(client, sql):
    sql.execute(f"PRAGMA user_version={db.SCHEMA_VERSION + 1}")
    sql.execute("PRAGMA journal_mode=DELETE")
    before = state(sql)
    await error(client, "get_item", "store_unavailable", key=TASK)
    await error(client, "add_task", "store_unavailable", **WRITE_ARGS["add_task"])
    assert sql.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert sql.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION + 1
    assert state(sql) == before


async def test_deleted_store_is_never_recreated_between_requests(client, store):
    await value(client, "get_item", key=TASK)
    store.unlink()
    await error(client, "get_item", "store_unavailable", key=TASK)
    await error(client, "add_task", "store_unavailable", **WRITE_ARGS["add_task"])
    assert not store.exists()


async def test_write_lock_contention_is_bounded_and_does_not_retry(client, sql):
    before = state(sql)
    sql.execute("BEGIN IMMEDIATE")
    started = monotonic()
    await error(client, "add_task", "store_busy", **WRITE_ARGS["add_task"])
    assert 4.5 <= monotonic() - started < 9.5
    sql.rollback()
    assert state(sql) == before
