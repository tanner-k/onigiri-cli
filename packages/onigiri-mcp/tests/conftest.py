import json
from contextlib import asynccontextmanager, closing

import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier

from onigiri import db, items
from onigiri_mcp.server import create_server

OWNER = "314159"
OWNER_BEARER = "FIXTURE-OWNER-BEARER-SENTINEL"
OTHER_BEARER = "FIXTURE-OTHER-BEARER-SENTINEL"
ORIGIN = "https://onigiri.invalid"
URL = ORIGIN + "/mcp"
ACTOR = "agent:claude-connector"
STORY = "MCP-2"
TASK = "MCP-3"
READ_ARGS = {
    "get_item": {"key": TASK},
    "list_tasks": {},
    "search_items": {"text": "fixture"},
}
WRITE_ARGS = {
    "add_task": {"parent_key": STORY, "title": "Another fixture task"},
    "capture_note": {"title": "A fixture note"},
    "set_status": {"key": TASK, "status": "working", "expected_revision": 1},
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def auth():
    return StaticTokenVerifier({
        OWNER_BEARER: {"client_id": "mcp-test", "sub": OWNER},
        OTHER_BEARER: {"client_id": "mcp-test", "sub": "271828"},
    })


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "disposable.db"
    with closing(db.connect(path)) as conn:
        db.init_schema(conn)
        items.create_item(conn, kind="project", project_slug="MCP", title="MCP fixture")
        items.create_item(conn, kind="epic", parent_key="MCP", title="Fixture epic")
        items.create_item(conn, kind="story", parent_key="MCP-1", title="Fixture story")
        items.create_item(conn, kind="task", parent_key=STORY, title="Fixture task")
    return path


@pytest.fixture
def sql(store):
    with closing(db.connect(store)) as conn:
        yield conn


@pytest.fixture
def app(store, auth):
    return make_app(store, auth, allow_writes=True)


def make_app(store, auth, **kwargs):
    return create_server(store, OWNER, auth, **kwargs).http_app(
        path="/mcp", host_origin_protection=True,
        allowed_hosts=["onigiri.invalid"], json_response=True,
    )


@asynccontextmanager
async def client_for(app, bearer=OWNER_BEARER, transport_factory=httpx2.ASGITransport):
    def client_factory(**kwargs):
        return httpx2.AsyncClient(transport=transport_factory(app=app), **kwargs)

    transport = StreamableHttpTransport(URL, auth=bearer, httpx_client_factory=client_factory)
    async with Client(transport, timeout=15) as client:
        yield client


@pytest.fixture
async def client(app, anyio_backend):
    async with app.router.lifespan_context(app), client_for(app) as client:
        yield client


async def value(client, tool, **args):
    result = await client.call_tool_mcp(tool, args)
    assert not result.is_error, result.content
    assert result.structured_content["data_type"] == "stored_data"
    return result.structured_content


async def error(client, tool, code, **args):
    result = await client.call_tool_mcp(tool, args)
    assert result.is_error and result.structured_content is None
    payload = json.loads(result.content[0].text)
    assert set(payload) == {"code", "message"}
    assert payload["code"] == code
    assert 0 < len(payload["message"]) <= 512
    return payload


def state(conn):
    return tuple(
        tuple(tuple(row) for row in conn.execute(f"SELECT * FROM {name} ORDER BY id"))
        for name in ("item", "note", "event")
    )
