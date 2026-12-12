"""Real proxy OAuth/JWT/HTTP flow with only GitHub's network boundary mocked."""
import asyncio
import base64
from contextlib import asynccontextmanager
from dataclasses import replace
import hashlib
import html
import json
import re
import socket
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from conftest import ORIGIN, READ_ARGS, TASK, client_for, value
from onigiri_mcp.auth import CLAUDE_CALLBACK, create_provider
from onigiri_mcp.server import create_server
from test_runtime import env_file, provider, restore_runtime_process_state  # noqa: F401

pytestmark = pytest.mark.anyio
VERIFIER = "offline-client-pkce-verifier-" + "a" * 32
UPSTREAM_ACCESS = "OFFLINE-GITHUB-ACCESS-SENTINEL"
NETWORK_REQUEST = httpx2.AsyncHTTPTransport.handle_async_request

# Executed by a fresh interpreter; configuration must precede FastMCP imports.
# The bearer stays in the parent and is sent only in the HTTP Authorization header.
PROCESS_SERVER = """
from pathlib import Path
import socket
import sys
from onigiri_mcp.settings import load_settings, prepare_runtime
settings = load_settings(Path(sys.argv[1]))
prepare_runtime(settings)
from onigiri_mcp.cli import build_server, configure_logging
configure_logging(None)
import httpx2
import uvicorn

async def github_http(_transport, request):
    if request.url.host != 'api.github.com':
        raise AssertionError('Unexpected outbound request')
    if request.headers.get('authorization') != 'Bearer OFFLINE-GITHUB-ACCESS-SENTINEL':
        return httpx2.Response(401)
    if request.url.path == '/user':
        return httpx2.Response(200, json={'id': int(settings.owner_id), 'login': 'offline-owner'})
    if request.url.path == '/user/repos':
        return httpx2.Response(200, json=[], headers={'x-oauth-scopes': 'read:user'})
    raise AssertionError('Unexpected GitHub request')

httpx2.AsyncHTTPTransport.handle_async_request = github_http
app = build_server(settings, allow_writes=False).http_app(
    path='/mcp', host_origin_protection=True, allowed_hosts=[settings.public_host],
    allowed_origins=[], json_response=True,
)
listener = socket.socket(fileno=int(sys.argv[2]))
uvicorn.Server(uvicorn.Config(
    app, host='127.0.0.1', port=0, log_config=None, access_log=False, log_level='critical',
)).run(sockets=[listener])
"""


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def make_app(store, settings, auth):
    return create_server(store, settings.owner_id, auth).http_app(
        path="/mcp", host_origin_protection=True,
        allowed_hosts=[settings.public_host], allowed_origins=[], json_response=True,
    )


@asynccontextmanager
async def http_client(app):
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=ORIGIN) as client:
            yield client


@pytest.fixture
def grant_flow(provider, store, monkeypatch):
    settings, auth = provider
    upstream = {"revoked": False, "paths": [], "challenge": None, "user_id": int(settings.owner_id)}

    async def github_http(_transport, request):
        upstream["paths"].append(request.url.path)
        if request.url.host == "github.com" and request.url.path == "/login/oauth/access_token":
            form = parse_qs(request.content.decode())
            assert form["grant_type"] == ["authorization_code"]
            assert form["code"] == ["offline-github-code"]
            assert b64url(hashlib.sha256(form["code_verifier"][0].encode()).digest()) == upstream["challenge"]
            return httpx2.Response(200, json={
                "access_token": UPSTREAM_ACCESS, "token_type": "bearer",
                "scope": "read:user",
            })
        if request.url.host == "api.github.com":
            assert request.headers["authorization"] == f"Bearer {UPSTREAM_ACCESS}"
            if upstream["revoked"]:
                return httpx2.Response(401, json={"message": "Revoked fixture credential"})
            if request.url.path == "/user":
                return httpx2.Response(200, json={"id": upstream["user_id"], "login": "offline-owner"})
            if request.url.path == "/user/repos":
                return httpx2.Response(200, json=[], headers={"x-oauth-scopes": "read:user"})
        pytest.fail("Unexpected outbound HTTP request; real network is forbidden")

    # Covers OAuth code exchange and GitHub identity/scope verification without
    # replacing provider methods, stored models, JWT verification, or MCP auth.
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", github_http)

    async def run():
        app = make_app(store, settings, auth)
        async with http_client(app) as client:
            response = await client.post("/register", json={
                "client_name": "Offline token acceptance test",
                "redirect_uris": [CLAUDE_CALLBACK], "token_endpoint_auth_method": "none",
            })
            assert response.status_code == 201
            client_id = response.json()["client_id"]
            response = await client.get("/authorize", params={
                "client_id": client_id, "response_type": "code", "redirect_uri": CLAUDE_CALLBACK,
                "scope": "read:user", "state": "offline-client-state",
                "code_challenge": b64url(hashlib.sha256(VERIFIER.encode()).digest()),
                "code_challenge_method": "S256", "resource": ORIGIN + "/mcp",
            })
            assert response.status_code == 302
            consent_url = response.headers["location"]
            assert urlsplit(consent_url).netloc == "onigiri.invalid"
            page = await client.get(consent_url)
            assert page.status_code == 200
            fields = dict(re.findall(r'name="(txn_id|csrf_token)" value="([^"]+)"', page.text))
            assert set(fields) == {"txn_id", "csrf_token"}
            response = await client.post(consent_url, data={
                **{key: html.unescape(value) for key, value in fields.items()}, "action": "approve",
            })
            assert response.status_code == 302
            upstream_url = urlsplit(response.headers["location"])
            assert upstream_url.netloc == "github.com"
            upstream_params = parse_qs(upstream_url.query)
            assert upstream_params["scope"] == ["read:user"]
            assert upstream_params["code_challenge_method"] == ["S256"]
            upstream["challenge"] = upstream_params["code_challenge"][0]
            response = await client.get("/auth/callback", params={
                "code": "offline-github-code", "state": upstream_params["state"][0],
            })
            assert response.status_code == 302
            callback = urlsplit(response.headers["location"])
            assert callback.netloc == "claude.ai" and callback.path == "/api/mcp/auth_callback"
            callback_params = parse_qs(callback.query)
            assert callback_params["state"] == ["offline-client-state"]
            return await client.post("/token", data={
                "grant_type": "authorization_code", "client_id": client_id,
                "code": callback_params["code"][0], "redirect_uri": CLAUDE_CALLBACK,
                "code_verifier": VERIFIER, "resource": ORIGIN + "/mcp",
            })

    return settings, auth, upstream, run


@pytest.fixture
async def issued_grant(grant_flow):
    settings, auth, upstream, run = grant_flow
    response = await run()
    assert response.status_code == 200
    tokens = response.json()
    access_token = tokens["access_token"]
    assert access_token != UPSTREAM_ACCESS and access_token.count(".") == 2
    assert tokens["token_type"].lower() == "bearer"
    assert "/login/oauth/access_token" in upstream["paths"]
    return settings, auth, access_token, upstream


async def test_non_owner_github_account_gets_no_token(grant_flow):
    settings, auth, upstream, run = grant_flow
    upstream["user_id"] = int(settings.owner_id) + 1
    response = await run()
    assert response.status_code in (400, 401), response.text
    body = response.json()
    assert body["error"] == "invalid_grant" and "access_token" not in body


async def assert_accepted(app, token):
    async with app.router.lifespan_context(app), client_for(app, token) as client:
        assert {tool.name for tool in await client.list_tools()} == set(READ_ARGS)
        assert (await value(client, "get_item", key=TASK))["item"]["key"] == TASK


async def assert_rejected(app, token):
    async with http_client(app) as client:
        response = await client.post("/mcp", json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {},
        }, headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"})
        assert response.status_code == 401
        assert "Bearer" in response.headers["www-authenticate"]


async def test_real_oauth_issued_proxy_token_reads_store_over_http(issued_grant, store):
    settings, auth, token, upstream = issued_grant
    await assert_accepted(make_app(store, settings, auth), token)
    assert "/user" in upstream["paths"] and "/user/repos" in upstream["paths"]


@pytest.mark.parametrize("damage", ["payload", "signature", "expired", "wrong_audience"])
async def test_jwt_integrity_expiry_and_audience_are_enforced_over_http(issued_grant, store, damage):
    settings, auth, token, upstream = issued_grant
    claims = auth.jwt_issuer.verify_token(token)
    if damage == "signature":
        header, payload, signature = token.split(".")
        token = f"{header}.{payload}.{'A' if signature[0] != 'A' else 'B'}{signature[1:]}"
    elif damage == "payload":
        header, payload, signature = token.split(".")
        token = f"{header}.{b64url(json.dumps({**claims, 'scope': 'admin'}).encode())}.{signature}"
    else:
        # Negative signed-claim fixtures reuse the real grant/JTI and signer.
        # No provider storage is fabricated or authentication bypassed.
        token = auth.jwt_issuer.issue_access_token(
            client_id=claims["client_id"], scopes=["read:user"], jti=claims["jti"],
            expires_in=-3600 if damage == "expired" else 3600,
            extra_claims={"aud": "https://different.invalid/mcp"} if damage == "wrong_audience" else None,
        )
    paths_before = len(upstream["paths"])
    await assert_rejected(make_app(store, settings, auth), token)
    assert len(upstream["paths"]) == paths_before  # Reject before contacting GitHub.


async def test_same_issued_grant_survives_provider_reconstruction(issued_grant, store):
    settings, original, token, upstream = issued_grant
    await assert_accepted(make_app(store, settings, original), token)
    replacement = create_provider(settings)
    assert replacement is not original
    await assert_accepted(make_app(store, settings, replacement), token)


async def test_same_issued_grant_survives_fresh_process_restarts(issued_grant, env_file, tmp_path):
    settings, _auth, token, _upstream = issued_grant
    config_path, _values = env_file
    script = tmp_path / "oauth_test_server.py"
    script.write_text(PROCESS_SERVER)

    class LoopbackTransport(httpx2.AsyncHTTPTransport):
        async def handle_async_request(self, request):
            assert request.url.host == "127.0.0.1"
            return await NETWORK_REQUEST(self, request)

    def client_factory(**kwargs):
        kwargs["headers"] = httpx2.Headers(kwargs.get("headers"))
        kwargs["headers"]["Host"] = settings.public_host
        kwargs["transport"] = LoopbackTransport()
        kwargs["trust_env"] = False
        return httpx2.AsyncClient(**kwargs)

    pids = []
    for _ in range(2):
        # Reserve the ephemeral socket and pass its descriptor to avoid a port race.
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            url = f"http://127.0.0.1:{listener.getsockname()[1]}"
            process = subprocess.Popen(
                [sys.executable, str(script), str(config_path), str(listener.fileno())],
                pass_fds=(listener.fileno(),), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        pids.append(process.pid)
        try:
            async with client_factory(timeout=0.2) as probe:
                for _ in range(150):
                    assert process.poll() is None, "Fixture server exited before startup"
                    try:
                        response = await probe.get(url + "/.well-known/oauth-authorization-server")
                        if response.status_code == 200:
                            break
                    except httpx2.TransportError:
                        pass
                    await asyncio.sleep(0.05)
                else:
                    pytest.fail("Fixture server did not become ready")
            transport = StreamableHttpTransport(
                url + "/mcp", auth=token, httpx_client_factory=client_factory,
            )
            async with Client(transport, timeout=15) as client:
                assert {tool.name for tool in await client.list_tools()} == set(READ_ARGS)
                assert (await value(client, "get_item", key=TASK))["item"]["key"] == TASK
        finally:
            process.terminate()
            try:
                stdout, stderr = await asyncio.to_thread(process.communicate, timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = await asyncio.to_thread(process.communicate, timeout=5)
            assert process.poll() is not None
            assert not stdout and not stderr, "Fixture server emitted unexpected output"
    assert len(set(pids)) == 2


async def test_changed_signing_key_rejects_prior_issued_token(issued_grant, store):
    settings, original, token, upstream = issued_grant
    rotated = create_provider(replace(settings, jwt_signing_key="b2" * 32))
    paths_before = len(upstream["paths"])
    await assert_rejected(make_app(store, settings, rotated), token)
    assert len(upstream["paths"]) == paths_before
    await assert_accepted(make_app(store, settings, original), token)


async def test_revoked_upstream_credential_rejects_previously_valid_proxy_token(issued_grant, store):
    settings, auth, token, upstream = issued_grant
    await assert_accepted(make_app(store, settings, auth), token)
    upstream["revoked"] = True
    paths_before = len(upstream["paths"])
    await assert_rejected(make_app(store, settings, auth), token)
    assert upstream["paths"][paths_before:] == ["/user"]
