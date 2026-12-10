#!/usr/bin/env python3
"""Offline compatibility probe; no Onigiri import, production adapter, or OAuth login."""
from __future__ import annotations

import asyncio
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import logging
import os
from pathlib import Path
import secrets
import sys
import tempfile
from unittest.mock import patch


RESULT_PATH = Path(__file__).with_name("probe-result.json")
report: dict = {
    "probe": "onigiri-mcp-framework-contract",
    "status": "running",
    "scope": "offline framework compatibility; no Onigiri import or real OAuth",
    "checks": [],
}
stage = "startup"
private_values: list[str] = []


def checked(name: str, **details: object) -> None:
    report["checks"].append({"name": name, "status": "passed", **details})


async def run() -> None:
    global stage
    # FASTMCP_HOME is assigned by main before any FastMCP import.
    from importlib.metadata import version
    import httpx2
    from fastmcp import FastMCP
    from fastmcp.exceptions import NotFoundError
    from fastmcp.server.auth import AccessToken, AuthContext
    from fastmcp.server.auth.providers.github import GitHubProvider, GitHubTokenVerifier
    from fastmcp.server.dependencies import get_access_token
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

    stage = "pinned_versions"
    versions = {name: version(name) for name in ("fastmcp", "mcp", "httpx2")}
    assert versions["fastmcp"] == "4.2.8"
    assert versions["mcp"] == "2.3.0"
    report["versions"] = versions
    checked(stage)

    async def forbid_network(*args, **kwargs):
        raise AssertionError("External HTTP transport is forbidden in this probe")

    with patch.object(httpx2.AsyncHTTPTransport, "handle_async_request", forbid_network):
        stage = "github_provider_and_disposable_home"
        dummy_client_secret = secrets.token_urlsafe(36)
        dummy_signing_key = secrets.token_hex(32)
        dummy_bearer = secrets.token_urlsafe(24)
        private_values.extend([dummy_client_secret, dummy_signing_key, dummy_bearer])
        auth = GitHubProvider(
            client_id="offline-contract-client",
            client_secret=dummy_client_secret,
            base_url="https://probe.invalid",
            jwt_signing_key=dummy_signing_key,
            required_scopes=["read:user"],
            allowed_client_redirect_uris=["https://claude.ai/api/mcp/auth_callback"],
            require_authorization_consent=True,
            enable_cimd=True,
        )
        home = Path(os.environ["FASTMCP_HOME"])
        namespaces = list((home / "oauth-proxy").iterdir())
        assert len(namespaces) == 1 and namespaces[0].is_dir()
        checked(stage, storage="disposable FASTMCP_HOME/oauth-proxy/<fingerprint>")

        stage = "http_auth_metadata_and_guards"
        http_server = FastMCP("Offline contract HTTP", auth=auth, mask_error_details=True)
        app = http_server.http_app(
            path="/mcp", host_origin_protection=True, allowed_hosts=["probe.invalid"]
        )
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url="https://probe.invalid"
            ) as client:
                unauthorized = await client.get("/mcp")
                assert unauthorized.status_code == 401
                challenge = unauthorized.headers.get("www-authenticate", "")
                assert "resource_metadata=" in challenge
                assert "https://probe.invalid/.well-known/oauth-protected-resource/mcp" in challenge
                protected = await client.get("/.well-known/oauth-protected-resource/mcp")
                assert protected.status_code == 200
                prm = protected.json()
                assert prm["resource"] == "https://probe.invalid/mcp"
                assert [url.rstrip("/") for url in prm["authorization_servers"]] == ["https://probe.invalid"]
                metadata = await client.get("/.well-known/oauth-authorization-server")
                assert metadata.status_code == 200
                asm = metadata.json()
                assert asm["registration_endpoint"] == "https://probe.invalid/register"
                assert asm["code_challenge_methods_supported"] == ["S256"]
                assert asm["client_id_metadata_document_supported"] is True
                assert "none" in asm["token_endpoint_auth_methods_supported"]
                bad_host = await client.get("/mcp", headers={"Host": "untrusted.invalid"})
                assert bad_host.status_code == 421
                bad_origin = await client.get("/mcp", headers={"Origin": "https://untrusted.invalid"})
                assert bad_origin.status_code == 403
                same_origin = await client.get("/mcp", headers={"Origin": "https://probe.invalid"})
                assert same_origin.status_code == 401
        checked(stage, unauthenticated=401, bad_host=421, bad_origin=403,
                same_origin_reaches_auth=401, resource=prm["resource"],
                pkce=asm["code_challenge_methods_supported"], cimd=True,
                token_auth_methods=asm["token_endpoint_auth_methods_supported"])

        stage = "github_numeric_subject_and_scopes"
        paths: list[str] = []

        def github_mock(request):
            assert request.url.host == "api.github.com"
            assert request.headers["authorization"] == f"Bearer {dummy_bearer}"
            paths.append(request.url.path)
            if request.url.path == "/user":
                return httpx2.Response(200, json={"id": 314159, "login": "offline-owner"})
            if request.url.path == "/user/repos":
                return httpx2.Response(200, json=[], headers={"x-oauth-scopes": "read:user"})
            raise AssertionError("Unexpected mocked GitHub path")

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(github_mock)) as client:
            verifier = GitHubTokenVerifier(required_scopes=["read:user"], http_client=client)
            token = await verifier.verify_token(dummy_bearer)
        assert token is not None
        assert token.subject == "314159" and token.claims["sub"] == "314159"
        assert token.scopes == ["read:user"]
        assert paths == ["/user", "/user/repos"]
        checked(stage, subject_type=type(token.subject).__name__, scopes=token.scopes,
                mocked_paths=paths)

        stage = "github_missing_scope_rejection"
        def scopeless_mock(request):
            if request.url.path == "/user":
                return httpx2.Response(200, json={"id": 314159, "login": "offline-owner"})
            return httpx2.Response(200, json=[], headers={"x-oauth-scopes": "read:org"})
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(scopeless_mock)) as client:
            verifier = GitHubTokenVerifier(required_scopes=["read:user"], http_client=client)
            assert await verifier.verify_token(dummy_bearer) is None
        checked(stage)

        stage = "six_tool_registration_and_owner_guards"
        owner_id = "314159"
        calls: list[str] = []
        observed_auth_contexts: list[bool] = []
        names = {"search_items", "list_tasks", "get_item", "add_task", "capture_note", "set_status"}
        writes = {"add_task", "capture_note", "set_status"}

        def owner_check(ctx: AuthContext) -> bool:
            observed_auth_contexts.append(isinstance(ctx, AuthContext))
            return ctx.token is not None and ctx.token.subject == owner_id

        tool_server = FastMCP("Offline contract tools", mask_error_details=True)
        def make_tool(name: str):
            def tool() -> dict[str, str]:
                active = get_access_token()
                assert active is not None and active.subject == owner_id
                calls.append(name)
                return {"tool": name}
            return tool
        for name in sorted(names):
            tool_server.tool(make_tool(name), name=name, title=name,
                             annotations={"readOnlyHint": name not in writes}, auth=owner_check)

        owner = AccessToken(token=dummy_bearer, client_id="offline-client", scopes=["read:user"], subject=owner_id)
        wrong_owner = AccessToken(token=dummy_bearer, client_id="offline-client", scopes=["read:user"], subject="271828")
        for identity in (None, wrong_owner):
            context_token = auth_context_var.set(AuthenticatedUser(identity) if identity else None)
            try:
                assert list(await tool_server.list_tools()) == []
                for name in sorted(names):
                    try:
                        await tool_server.call_tool(name, {})
                    except NotFoundError:
                        pass
                    else:
                        raise AssertionError("Unauthorized tool executed")
                assert not calls
            finally:
                auth_context_var.reset(context_token)

        context_token = auth_context_var.set(AuthenticatedUser(owner))
        try:
            exposed = await tool_server.list_tools()
            assert {tool.name for tool in exposed} == names
            assert all(tool.annotations.readOnlyHint == (tool.name not in writes) for tool in exposed)
            for name in sorted(names):
                await tool_server.call_tool(name, {})
            assert set(calls) == names and len(calls) == 6
            checked(stage, tools=sorted(names), unauthorized_discovery_count=0,
                    unauthorized_calls_denied=12, owner_calls=6,
                    auth_context="SDK auth_context_var with AuthenticatedUser; in-process dispatch")

            stage = "read_only_disable_and_direct_call_denial"
            tool_server.disable(names=writes, components={"tool"})
            assert {tool.name for tool in await tool_server.list_tools()} == names - writes
            before = len(calls)
            for name in sorted(writes):
                try:
                    await tool_server.call_tool(name, {})
                except NotFoundError:
                    pass
                else:
                    raise AssertionError("Disabled write executed")
            assert len(calls) == before
            for name in sorted(names - writes):
                await tool_server.call_tool(name, {})
            assert len(calls) == before + 3
            checked(stage, visible=sorted(names - writes), disabled_calls_denied=3)
        finally:
            auth_context_var.reset(context_token)
        assert observed_auth_contexts and all(observed_auth_contexts)
        checked("no_external_http", transport="ASGITransport and MockTransport only; default async HTTP transport blocked")


def main() -> int:
    logging.disable(logging.CRITICAL)
    captured = io.StringIO()
    try:
        with tempfile.TemporaryDirectory(prefix="onigiri-mcp-framework-home-") as home:
            os.environ["FASTMCP_HOME"] = home
            os.environ["FASTMCP_LOG_LEVEL"] = "ERROR"
            os.environ["FASTMCP_ENABLE_RICH_TRACEBACKS"] = "0"
            with redirect_stdout(captured), redirect_stderr(captured):
                asyncio.run(run())
        report["status"] = "passed"
    except Exception as exc:
        # Never serialize exception text or framework logs: they can contain credentials.
        report["status"] = "failed"
        report["error"] = {"stage": stage, "type": type(exc).__name__}
    report["disposable_home_removed"] = not Path(os.environ["FASTMCP_HOME"]).exists()
    report["limitations"] = [
        "No real GitHub OAuth, Claude, Funnel, restart persistence, or Onigiri data operations tested.",
        "Owner enforcement uses real framework auth contexts and dispatch, not end-to-end HTTP bearer exchange.",
    ]
    serialized = json.dumps(report, indent=2, sort_keys=True) + "\n"
    assert not any(value in serialized for value in private_values)
    RESULT_PATH.write_text(serialized, encoding="utf-8")
    sys.stdout.write(serialized)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
