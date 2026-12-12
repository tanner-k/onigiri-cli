"""The OAuth endpoint guard bounds what anonymous callers can write to disk."""
from collections import namedtuple

import httpx2
import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from onigiri_mcp import guard

pytestmark = pytest.mark.anyio
Usage = namedtuple("Usage", "total used free")


@pytest.fixture(autouse=True)
def plenty_of_disk(monkeypatch):
    monkeypatch.setattr(guard.shutil, "disk_usage", lambda path: Usage(0, 0, 100 * guard.MIN_FREE_BYTES))


def make_app(tmp_path):
    async def ok(request):
        return PlainTextResponse("ok")

    routes = [Route(path, ok, methods=["GET", "POST"]) for path in ("/register", "/authorize", "/token", "/mcp")]
    return Starlette(routes=routes, middleware=[Middleware(guard.OAuthEndpointGuard, auth_home=tmp_path)])


async def call(app, method, path):
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url="https://onigiri.invalid") as client:
        return await client.request(method, path)


async def test_dynamic_client_registration_is_refused(tmp_path):
    response = await call(make_app(tmp_path), "POST", "/register")
    assert response.status_code == 403


async def test_authorize_is_rate_limited_but_tokens_and_tools_are_not(tmp_path):
    app = make_app(tmp_path)
    for _ in range(guard.AUTHORIZE_LIMIT):
        assert (await call(app, "GET", "/authorize")).status_code == 200
    refused = await call(app, "GET", "/authorize")
    assert refused.status_code == 429 and refused.headers["retry-after"]
    assert (await call(app, "POST", "/token")).status_code == 200
    assert (await call(app, "POST", "/mcp")).status_code == 200


async def test_authorize_limit_resets_after_the_window(tmp_path, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(guard.time, "monotonic", lambda: now[0])
    app = make_app(tmp_path)
    for _ in range(guard.AUTHORIZE_LIMIT):
        await call(app, "GET", "/authorize")
    assert (await call(app, "GET", "/authorize")).status_code == 429
    now[0] += guard.AUTHORIZE_WINDOW_SECONDS + 1
    assert (await call(app, "GET", "/authorize")).status_code == 200


async def test_sign_in_pauses_when_disk_is_low(tmp_path, monkeypatch):
    monkeypatch.setattr(guard.shutil, "disk_usage", lambda path: Usage(0, 0, guard.MIN_FREE_BYTES - 1))
    app = make_app(tmp_path)
    assert (await call(app, "GET", "/authorize")).status_code == 503
    assert (await call(app, "POST", "/mcp")).status_code == 200
