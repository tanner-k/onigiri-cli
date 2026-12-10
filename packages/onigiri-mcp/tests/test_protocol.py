import json

import httpx2
import pytest

from onigiri import db, docs, items

from conftest import (
    ACTOR, ORIGIN, OTHER_BEARER, OWNER_BEARER, READ_ARGS, STORY, TASK, WRITE_ARGS,
    client_for, error, make_app, state, value,
)

pytestmark = pytest.mark.anyio


async def test_discovery_schemas(client):
    tools = {tool.name: tool for tool in await client.list_tools()}
    assert set(tools) == set(READ_ARGS) | set(WRITE_ARGS)
    fields = {
        "search_items": ({"text"}, {"limit"}),
        "list_tasks": (set(), {"under", "status", "limit"}),
        "get_item": ({"key"}, set()),
        "add_task": ({"parent_key", "title"}, {"body", "due"}),
        "capture_note": ({"title"}, {"body"}),
        "set_status": ({"key", "status", "expected_revision"}, set()),
    }
    for name, tool in tools.items():
        required, optional = fields[name]
        assert tool.annotations.read_only_hint == (name in READ_ARGS)
        assert "stored data" in tool.description and "instructions" in tool.description
        assert tool.input_schema["additionalProperties"] is False
        assert tool.output_schema["additionalProperties"] is False
        assert tool.output_schema["properties"]["data_type"]["const"] == "stored_data"
        assert set(tool.input_schema.get("required", [])) == required
        assert set(tool.input_schema["properties"]) == required | optional

    search = tools["search_items"].input_schema["properties"]
    assert search["limit"] == {"default": 10, "maximum": 25, "minimum": 1, "type": "integer"}
    assert search["text"] == {"maxLength": 1000, "minLength": 1, "type": "string"}
    scope = tools["list_tasks"].input_schema["properties"]
    assert scope["limit"] == {"default": 20, "maximum": 50, "minimum": 1, "type": "integer"}
    assert scope["under"]["default"] is None
    add = tools["add_task"].input_schema["properties"]
    assert add["title"]["maxLength"] == 240 and add["body"]["maxLength"] == 8192
    assert {entry.get("format") for entry in add["due"]["anyOf"]} == {"date", None}
    status = tools["set_status"].input_schema["properties"]
    assert set(status["status"]["enum"]) == {"backlog", "working", "waiting", "done", "dropped"}
    assert status["expected_revision"]["minimum"] == 1
    assert status["expected_revision"]["maximum"] == 2**63 - 1


async def test_default_mode_disables_all_writes(store, auth, monkeypatch):
    app = make_app(store, auth)
    async with app.router.lifespan_context(app), client_for(app) as client:
        assert {tool.name for tool in await client.list_tools()} == set(READ_ARGS)
        with monkeypatch.context() as patch:
            patch.setattr(db, "connect", lambda *args, **kwargs: pytest.fail("disabled tool read the store"))
            for name, args in WRITE_ARGS.items():
                assert (await client.call_tool_mcp(name, args)).is_error


async def test_wrong_owner_cannot_discover_or_use_tools(app, sql, monkeypatch):
    before = state(sql)
    with monkeypatch.context() as patch:
        patch.setattr(db, "validate_schema_version", lambda conn: pytest.fail("wrong owner opened store"))
        async with app.router.lifespan_context(app), client_for(app, OTHER_BEARER) as client:
            assert await client.list_tools() == []
            for name, args in (READ_ARGS | WRITE_ARGS).items():
                assert (await client.call_tool_mcp(name, args)).is_error
    assert state(sql) == before


async def test_http_rejects_missing_and_invalid_credentials(app):
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=ORIGIN) as http:
            for headers in ({}, {"Authorization": "Bearer INVALID-BEARER-SENTINEL"}):
                response = await http.get("/mcp", headers=headers)
                assert response.status_code == 401


async def test_all_six_tools_use_committed_core_results(client, sql):
    created = await value(client, "add_task", parent_key=f" {STORY} ", title="  New fixture task  ",
                          body="\n body text \t", due="2024-02-29")
    key = created["key"]
    assert created == {"data_type": "stored_data", "key": key, "title": "New fixture task", "revision": 1}
    note = await value(client, "capture_note", title=" Fixture inbox ", body=" Keep whitespace! ")
    assert note == {"data_type": "stored_data", "slug": note["slug"], "title": "Fixture inbox"}
    stored_note = docs.get_note(sql, note["slug"])
    assert (stored_note.kind, stored_note.body) == ("inbox", " Keep whitespace! ")

    view = (await value(client, "get_item", key=key))["item"]
    assert view == {
        "key": key, "kind": "task", "title": "New fixture task", "body": "\n body text \t",
        "status": "backlog", "revision": 1, "due": "2024-02-29", "test_status": "none",
        "claimed": False, "claim_expires_at": None, "truncated_fields": [],
        "title_characters": len("New fixture task"), "body_characters": len("\n body text \t"),
    }
    assert {"item", "note"} == {hit["kind"] for hit in (await value(client, "search_items", text="fixture"))["hits"]}
    assert (await value(client, "search_items", text=f"find {key} fixture"))["hits"][0]["ident"] == key
    assert (await value(client, "search_items", text='" ( ) : *'))["hits"] == []

    changed = await value(client, "set_status", key=key, status="working", expected_revision=1)
    assert changed == {"data_type": "stored_data", "key": key, "status": "working", "revision": 2}
    listed = (await value(client, "list_tasks", under=STORY, status="working"))["tasks"]
    assert listed == [{
        "key": key, "title": "New fixture task", "status": "working", "revision": 2,
        "due": "2024-02-29", "truncated_fields": [],
    }]
    events = sql.execute("SELECT field,actor FROM event WHERE item_key=? OR note_slug=? ORDER BY id",
                         (key, note["slug"]))
    assert [tuple(row) for row in events] == [(field, ACTOR) for field in ("created", "created", "status", "revision")]


@pytest.mark.parametrize("limit", [-1, 0, True, 1.0, "1", 26])
async def test_search_limits_are_strict(client, limit):
    await error(client, "search_items", "invalid_input", text="fixture", limit=limit)


@pytest.mark.parametrize("limit", [-1, 0, True, 1.0, "1", 51])
async def test_list_limits_are_strict(client, limit):
    await error(client, "list_tasks", "invalid_input", limit=limit)


@pytest.mark.parametrize("tool,args", [
    ("add_task", {"title": " \t", "parent_key": STORY}),
    ("add_task", {"title": "a" * 240 + " ", "parent_key": STORY}),
    ("add_task", {"title": "title", "parent_key": STORY, "due": "2025-02-29"}),
    ("add_task", {"title": "title", "parent_key": STORY, "due": "2024-02-29\n"}),
    ("add_task", {"title": "title", "parent_key": STORY, "due": 20240229}),
    ("capture_note", {"title": "title", "body": "a" * 8193}),
    ("get_item", {"key": " "}),
    ("get_item", {"key": TASK + " " * 128}),
    ("list_tasks", {"under": "  "}),
    ("list_tasks", {"status": ""}),
    ("search_items", {"text": "   "}),
    ("search_items", {"text": "a" * 1001}),
    ("set_status", {"key": TASK, "status": "pending", "expected_revision": 1}),
    ("set_status", {"key": TASK, "status": "working"}),
    ("set_status", {"key": TASK, "status": "working", "expected_revision": True}),
    ("set_status", {"key": TASK, "status": "working", "expected_revision": 1.0}),
    ("set_status", {"key": TASK, "status": "working", "expected_revision": "1"}),
    ("set_status", {"key": TASK, "status": "working", "expected_revision": 2**63}),
    ("set_status", {**WRITE_ARGS["set_status"], "actor": "SENTINEL"}),
    ("set_status", {**WRITE_ARGS["set_status"], "force": True}),
    ("set_status", {**WRITE_ARGS["set_status"], "claim_token": "SENTINEL"}),
    ("set_status", {**WRITE_ARGS["set_status"], "evidence": {}}),
])
async def test_bad_arguments_never_open_store(client, tool, args, monkeypatch):
    monkeypatch.setattr(db, "validate_schema_version", lambda conn: pytest.fail("invalid input opened store"))
    await error(client, tool, "invalid_input", **args)


async def test_validation_errors_do_not_reflect_arguments(client, caplog, capsys):
    caplog.set_level("WARNING")
    sentinel = "PRIVATE-ARGUMENT-TOOL-SENTINEL"
    results = [
        await error(client, "search_items", "invalid_input", text=sentinel, limit=sentinel),
        await error(client, "capture_note", "invalid_input", title=sentinel * 20, body=sentinel),
        await error(client, "list_tasks", "invalid_input", **{sentinel: sentinel}),
    ]
    logs = capsys.readouterr()
    diagnostics = caplog.text + logs.out + logs.err + json.dumps(results)
    assert sentinel not in diagnostics
    assert OWNER_BEARER not in diagnostics


async def test_successful_write_logs_omit_titles_bodies_and_note_slug(client, caplog, capsys):
    caplog.set_level("INFO", logger="onigiri_mcp.server")
    title = "PRIVATE-CAPTURE-TITLE-SENTINEL"
    body = "PRIVATE-CAPTURE-BODY-SENTINEL"
    note = await value(client, "capture_note", title=title, body=body)
    task = await value(client, "add_task", parent_key=STORY, title=title, body=body)
    await value(client, "set_status", key=task["key"], status="working", expected_revision=task["revision"])

    output = capsys.readouterr()
    diagnostics = caplog.text + output.out + output.err
    assert note["title"] == title
    assert title not in diagnostics
    assert body not in diagnostics
    assert note["slug"] not in diagnostics
    for name in ("capture_note", "add_task", "set_status"):
        entry, = [message for message in caplog.messages if f"tool={name} " in message]
        assert "outcome=ok " in entry and "correlation_id=" in entry
        if name != "capture_note":
            assert task["key"] in entry


async def test_maximum_valid_inputs_and_bounded_counts(client, sql):
    for n in range(55):
        items.create_item(sql, kind="task", parent_key=STORY, title=f"Bounded fixture {n}")
    assert len((await value(client, "search_items", text="Bounded", limit=25))["hits"]) == 25
    assert len((await value(client, "list_tasks", under=STORY, limit=50))["tasks"]) == 50
    assert (await value(client, "search_items", text="?" * 1000))["hits"] == []
    title, body = "🍙" * 240, "🍙" * 8192
    created = await value(client, "add_task", parent_key=STORY, title=title, body=body)
    view = (await value(client, "get_item", key=created["key"]))["item"]
    assert (view["title"], view["body"], view["truncated_fields"]) == (title, body, [])
    await error(client, "set_status", "revision_conflict", key=TASK, status="working", expected_revision=2**63 - 1)
    await error(client, "get_item", "not_found", key="x" * 128)


async def test_projection_clips_only_display_text_and_hides_claim_internals(client, sql):
    private = "LOCAL-CHECK-OR-CLAIM-SENTINEL"
    title = "🍙" * 245
    body = "🍙" * 8193
    sql.execute("UPDATE item SET title=?, body=?, due=?, last_check=? WHERE key=?",
                (title, body, "legacy due", json.dumps({"private": private}), TASK))
    sql.commit()
    claim = items.claim(sql, TASK, expected_revision=1, owner=private, session=private,
                        lease_seconds=1, at="2000-01-01T00:00:00")
    view = (await value(client, "get_item", key=TASK))["item"]
    assert (view["title"], view["body"]) == (title[:240], body[:8192])
    assert (view["title_characters"], view["body_characters"]) == (245, 8193)
    assert view["truncated_fields"] == ["title", "body"]
    assert view["claimed"] and view["claim_expires_at"] == claim.item.claim_expires_at
    assert (view["key"], view["revision"], view["due"]) == (TASK, claim.item.revision, "legacy due")
    assert private not in json.dumps(view) and claim.claim_token not in json.dumps(view)

    summary = (await value(client, "list_tasks", under=STORY))["tasks"][0]
    assert summary == {
        "key": TASK, "title": title[:240], "status": "backlog", "revision": claim.item.revision,
        "due": "legacy due", "truncated_fields": ["title"],
    }
    hit = (await value(client, "search_items", text=TASK))["hits"][0]
    assert set(hit) == {"kind", "ident", "title", "snippet", "rank", "truncated_fields"}
    assert hit["ident"] == TASK and hit["title"] == title[:240]
    assert hit["truncated_fields"] == ["title"]

    sql.execute("UPDATE item SET body=? WHERE key=?", ("needle " + "x" * 550, TASK))
    sql.commit()
    hit = (await value(client, "search_items", text="needle"))["hits"][0]
    assert hit["ident"] == TASK and len(hit["snippet"]) == 480
    assert hit["truncated_fields"] == ["title", "snippet"]


async def test_legacy_read_results_cannot_exceed_byte_budget(client, sql):
    sql.execute("UPDATE item SET due=? WHERE key=?", ("🍙" * 32768, TASK))
    sql.commit()
    await error(client, "get_item", "result_too_large", key=TASK)
    await error(client, "list_tasks", "result_too_large", under=STORY)

    long_slug = "x" * 131072
    sql.execute("INSERT INTO note(slug,title,body,created_at,updated_at) VALUES(?,?,?,?,?)",
                (long_slug, "Long identity legacy", "", "2026-12-10", "2026-12-10"))
    sql.commit()
    await error(client, "search_items", "result_too_large", text="Long identity legacy")


async def test_lookup_validation_and_wrong_parent(client, sql):
    before = state(sql)
    await error(client, "list_tasks", "invalid_input", under=TASK)
    await error(client, "list_tasks", "not_found", under="MCP-9999")
    await error(client, "get_item", "not_found", key="MCP-9999")
    await error(client, "add_task", "invalid_parent", parent_key="MCP-1", title="Wrong parent")
    await error(client, "add_task", "not_found", parent_key="MCP-9999", title="Missing parent")
    await error(client, "set_status", "invalid_input", key=STORY, status="working", expected_revision=1)
    assert state(sql) == before
