import importlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest


@pytest.fixture(autouse=True)
def restore_runtime_process_state(monkeypatch):
    for key in ("FASTMCP_HOME", "FASTMCP_DEBUG", "FASTMCP_LOG_LEVEL", "FASTMCP_LOG_ENABLED",
                "FASTMCP_ENABLE_RICH_TRACEBACKS", "FASTMCP_SHOW_SERVER_BANNER"):
        monkeypatch.setenv(key, os.environ.get(key, ""))
    names = list(logging.root.manager.loggerDict) + [""]
    original = {name: (logging.getLogger(name).handlers[:], logging.getLogger(name).level,
                       logging.getLogger(name).propagate) for name in names}
    previous_umask = os.umask(0o077)
    os.umask(previous_umask)
    yield
    os.umask(previous_umask)
    for name in list(logging.root.manager.loggerDict) + [""]:
        logger = logging.getLogger(name)
        handlers, level, propagate = original.get(name, ([], logging.NOTSET, True))
        for handler in logger.handlers:
            if handler not in handlers:
                handler.close()
        logger.handlers, logger.level, logger.propagate = handlers, level, propagate


def runtime():
    assert importlib.util.find_spec("onigiri_mcp.settings"), "Runtime settings are not implemented"
    return importlib.import_module("onigiri_mcp.settings")


@pytest.fixture
def env_file(tmp_path, store):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    home = tmp_path / "store"
    home.mkdir()
    shutil.copyfile(store, home / "onigiri.db")
    values = {
        "ONIGIRI_MCP_GITHUB_CLIENT_ID": "fixture-client-id",
        "ONIGIRI_MCP_GITHUB_CLIENT_SECRET": "CLIENT-SECRET-SENTINEL",
        "ONIGIRI_MCP_OWNER_ID": "314159",
        "ONIGIRI_MCP_PUBLIC_HOST": "onigiri.invalid",
        "ONIGIRI_MCP_JWT_SIGNING_KEY": "a1" * 32,
        "ONIGIRI_HOME": str(home),
        "FASTMCP_HOME": str(tmp_path / "auth-state"),
    }
    path = private / "env"
    path.write_text("\n".join(f"{key}={value}" for key, value in values.items()) + "\n")
    path.chmod(0o600)
    return path, values


def test_settings_are_explicit_and_secrets_have_safe_repr(env_file, monkeypatch):
    module = runtime()
    path, values = env_file
    monkeypatch.setenv("ONIGIRI_MCP_GITHUB_CLIENT_SECRET", "AMBIENT-SECRET-SENTINEL")
    settings = module.load_settings(path)
    assert settings.store_path == Path(values["ONIGIRI_HOME"]) / "onigiri.db"
    assert settings.auth_home == Path(values["FASTMCP_HOME"])
    assert settings.owner_id == "314159"
    assert settings.public_host == "onigiri.invalid"
    assert settings.client_secret == values["ONIGIRI_MCP_GITHUB_CLIENT_SECRET"]
    assert values["ONIGIRI_MCP_GITHUB_CLIENT_SECRET"] not in repr(settings)
    assert values["ONIGIRI_MCP_JWT_SIGNING_KEY"] not in repr(settings)


@pytest.mark.parametrize("extra", [
    "UNKNOWN=PRIVATE-VALUE-SENTINEL", "ONIGIRI_MCP_OWNER_ID=271828",
    "export EXTRA=PRIVATE-VALUE-SENTINEL", "NOT_AN_ASSIGNMENT",
    'ONIGIRI_MCP_JWT_SIGNING_KEY="$(touch /tmp/DO-NOT-CREATE-MCP)"',
])
def test_strict_env_file_rejects_unknown_duplicate_and_shell_syntax(env_file, extra):
    module = runtime()
    path, _ = env_file
    path.write_text(path.read_text() + extra + "\n")
    with pytest.raises(module.ConfigurationError) as error:
        module.load_settings(path)
    assert "PRIVATE-VALUE-SENTINEL" not in str(error.value)
    assert "$(" not in str(error.value)


@pytest.mark.parametrize("target,mode", [("file", 0o644), ("file", 0o400), ("parent", 0o755)])
def test_env_file_permissions_are_required(env_file, target, mode):
    module = runtime()
    path, _ = env_file
    (path if target == "file" else path.parent).chmod(mode)
    with pytest.raises(module.ConfigurationError):
        module.load_settings(path)


def test_symlink_and_other_owner_env_are_rejected(env_file, monkeypatch):
    module = runtime()
    path, _ = env_file
    link = path.with_name("link")
    link.symlink_to(path)
    with pytest.raises(module.ConfigurationError):
        module.load_settings(link)
    monkeypatch.setattr(module.os, "getuid", lambda: -1)
    with pytest.raises(module.ConfigurationError):
        module.load_settings(path)


@pytest.mark.parametrize("key,value", [
    ("ONIGIRI_MCP_OWNER_ID", "-1"), ("ONIGIRI_MCP_OWNER_ID", "0"),
    ("ONIGIRI_MCP_OWNER_ID", "１２"), ("ONIGIRI_MCP_PUBLIC_HOST", "https://onigiri.invalid"),
    ("ONIGIRI_MCP_PUBLIC_HOST", "*.invalid"), ("ONIGIRI_MCP_PUBLIC_HOST", "localhost"),
    ("ONIGIRI_MCP_PUBLIC_HOST", "127.0.0.1"), ("ONIGIRI_MCP_PUBLIC_HOST", "example.invalid:443"),
    ("ONIGIRI_MCP_PUBLIC_HOST", "example.invalid/path"),
    ("ONIGIRI_MCP_GITHUB_CLIENT_SECRET", ""), ("ONIGIRI_MCP_JWT_SIGNING_KEY", "short"),
    ("ONIGIRI_HOME", "relative"), ("FASTMCP_HOME", "~/state"),
])
def test_invalid_config_is_safe_and_does_not_create_store(env_file, key, value):
    module = runtime()
    path, values = env_file
    values[key] = value
    path.write_text("\n".join(f"{k}={v}" for k, v in values.items()))
    with pytest.raises(module.ConfigurationError) as error:
        module.load_settings(path)
    assert "CLIENT-SECRET-SENTINEL" not in str(error.value)


def test_missing_store_is_not_created(env_file):
    module = runtime()
    path, values = env_file
    database = Path(values["ONIGIRI_HOME"]) / "onigiri.db"
    database.unlink()
    with pytest.raises(module.ConfigurationError):
        module.load_settings(path)
    assert not database.exists()


def test_auth_home_is_private_dedicated_and_environment_is_fixed(env_file, monkeypatch):
    module = runtime()
    path, values = env_file
    settings = module.load_settings(path)
    monkeypatch.setenv("FASTMCP_DEBUG", "true")
    module.prepare_runtime(settings)
    assert settings.auth_home.stat().st_mode & 0o777 == 0o700
    assert os.environ["FASTMCP_HOME"] == values["FASTMCP_HOME"]
    assert os.environ["FASTMCP_DEBUG"] == "false"
    settings.auth_home.chmod(0o755)
    with pytest.raises(module.ConfigurationError):
        module.prepare_runtime(settings)


def test_auth_home_cannot_be_store_or_symlink(env_file):
    module = runtime()
    path, values = env_file
    auth_home = Path(values["FASTMCP_HOME"])
    auth_home.symlink_to(Path(values["ONIGIRI_HOME"]), target_is_directory=True)
    with pytest.raises(module.ConfigurationError):
        module.prepare_runtime(module.load_settings(path))


def test_cli_check_config_does_not_import_fastmcp_or_start_server(env_file):
    runtime()
    path, values = env_file
    code = "from onigiri_mcp.cli import main; import sys; code=main(); assert 'fastmcp' not in sys.modules; sys.exit(code)"
    result = subprocess.run([sys.executable, "-c", code, "--env-file", str(path), "--check-config"],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "Configuration valid" in result.stdout
    assert "CLIENT-SECRET-SENTINEL" not in result.stdout + result.stderr
    assert not (Path(values["FASTMCP_HOME"]) / "oauth-proxy").exists()


def test_cli_missing_config_and_secret_failures_are_safe(env_file):
    runtime()
    path, values = env_file
    path.write_text(path.read_text().replace(values["ONIGIRI_MCP_GITHUB_CLIENT_SECRET"], ""))
    for args in ([], ["--env-file", str(path), "--check-config"]):
        result = subprocess.run([sys.executable, "-m", "onigiri_mcp.cli", *args], capture_output=True, text=True)
        assert result.returncode == 2
        assert "Traceback" not in result.stderr
        assert "CLIENT-SECRET-SENTINEL" not in result.stderr + result.stdout


def test_fresh_process_keeps_framework_logging_disabled_during_run(env_file):
    runtime()
    code = """
from pathlib import Path
import sys, logging
from onigiri_mcp.settings import load_settings, prepare_runtime
from onigiri_mcp.cli import configure_logging
prepare_runtime(load_settings(Path(sys.argv[1])))
import fastmcp
from fastmcp.utilities.logging import temporary_log_level
assert fastmcp.settings.log_enabled is False
configure_logging(None)
with temporary_log_level('critical'):
    logging.getLogger('fastmcp.server.auth.oauth_proxy.proxy').critical('CALLBACK-SECRET-SENTINEL')
"""
    result = subprocess.run([sys.executable, "-c", code, str(env_file[0])], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "CALLBACK-SECRET-SENTINEL" not in result.stdout + result.stderr


def test_cli_secure_run_options_and_bounded_logging(env_file, monkeypatch):
    runtime()
    from onigiri_mcp import cli
    path, _ = env_file
    calls = {}
    class Server:
        def run(self, **kwargs):
            calls.update(kwargs)
    monkeypatch.setattr(cli, "build_server", lambda settings, *, allow_writes: calls.update(allow_writes=allow_writes) or Server())
    log_file = path.parent / "service.log"
    assert cli.main(["--env-file", str(path), "--log-file", str(log_file)]) == 0
    assert calls["allow_writes"] is False
    assert calls["host"] == "127.0.0.1" and calls["port"] == 8767 and calls["path"] == "/mcp"
    assert calls["host_origin_protection"] is True and calls["allowed_hosts"] == ["onigiri.invalid"]
    assert calls["allowed_origins"] == []
    assert calls["show_banner"] is False
    assert calls["uvicorn_config"]["access_log"] is False
    assert calls["uvicorn_config"]["forwarded_allow_ips"] == "127.0.0.1"
    from onigiri_mcp.guard import OAuthEndpointGuard
    guard_middleware, = calls["middleware"]
    assert guard_middleware.cls is OAuthEndpointGuard
    logger = logging.getLogger("onigiri_mcp.server")
    handler, = logger.handlers
    assert handler.maxBytes == 1024 * 1024 and handler.backupCount == 3
    logging.getLogger("httpx2").warning("CLIENT-SECRET-SENTINEL")
    logging.getLogger("fastmcp.server.auth.providers.github").warning("CLIENT-SECRET-SENTINEL")
    logger.info("tool=get_item outcome=ok")
    handler.flush()
    assert "CLIENT-SECRET-SENTINEL" not in log_file.read_text()
    assert "tool=get_item" in log_file.read_text()
    assert log_file.stat().st_mode & 0o777 == 0o600
    os.umask(0o022)
    handler.doRollover()
    assert log_file.stat().st_mode & 0o777 == 0o600
    cli.configure_logging(log_file)
    assert cli.main(["--env-file", str(path), "--allow-writes"]) == 0
    assert calls["allow_writes"] is True


def test_log_write_failure_has_fixed_stderr(env_file, capsys):
    runtime()
    from onigiri_mcp.cli import configure_logging
    configure_logging(env_file[0].parent / "outcome.log")
    logger = logging.getLogger("onigiri_mcp.server")
    logger.handlers[0].stream.close()
    logger.info("PRIVATE-LOG-ERROR-SENTINEL")
    logger.handlers[0].stream = None
    captured = capsys.readouterr()
    assert captured.err == "oni-mcp: outcome log unavailable.\n"
    assert "SENTINEL" not in captured.out


@pytest.fixture
def provider(env_file, monkeypatch):
    module = runtime()
    import fastmcp
    from onigiri_mcp.auth import create_provider
    settings = module.load_settings(env_file[0])
    module.prepare_runtime(settings)
    monkeypatch.setattr(fastmcp.settings, "home", settings.auth_home)
    return settings, create_provider(settings)


@pytest.mark.anyio
async def test_runtime_metadata_guards_and_redirect_pkce(provider, store):
    from onigiri_mcp.server import create_server
    settings, auth = provider
    app = create_server(store, settings.owner_id, auth).http_app(
        path="/mcp", host_origin_protection=True, allowed_hosts=[settings.public_host])
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url="https://onigiri.invalid") as client:
            for headers in ({}, {"Authorization": "Bearer INVALID-TOKEN-SENTINEL"}):
                response = await client.get("/mcp", headers=headers)
                assert response.status_code == 401
                assert "resource_metadata=" in response.headers["www-authenticate"]
            assert (await client.get("/mcp", headers={"Host": "other.invalid"})).status_code == 421
            assert (await client.get("/mcp", headers={"Origin": "https://other.invalid"})).status_code == 403
            metadata = (await client.get("/.well-known/oauth-protected-resource/mcp")).json()
            assert metadata["resource"] == "https://onigiri.invalid/mcp"
            metadata = (await client.get("/.well-known/oauth-authorization-server")).json()
            assert metadata["code_challenge_methods_supported"] == ["S256"]
            assert metadata["client_id_metadata_document_supported"] is True
            assert "none" in metadata["token_endpoint_auth_methods_supported"]
            rejected = await client.post("/register", json={"redirect_uris": ["https://other.invalid/callback"]})
            assert rejected.status_code == 400
            registered = await client.post("/register", json={"redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]})
            assert registered.status_code == 201
            params = {"client_id": registered.json()["client_id"], "response_type": "code",
                      "redirect_uri": "https://claude.ai/api/mcp/auth_callback", "scope": "read:user"}
            rejected = await client.get("/authorize", params=params)
            assert rejected.status_code == 302
            assert urlsplit(rejected.headers["location"]).netloc == "claude.ai"
            assert parse_qs(urlsplit(rejected.headers["location"]).query)["error"] == ["invalid_request"]
            rejected = await client.get("/authorize", params={**params, "code_challenge": "x" * 43, "code_challenge_method": "plain"})
            assert rejected.status_code == 302
            assert parse_qs(urlsplit(rejected.headers["location"]).query)["error"] == ["invalid_request"]


@pytest.mark.anyio
async def test_callback_errors_do_not_echo_provider_details(provider, store, capsys):
    from onigiri_mcp.cli import configure_logging
    from onigiri_mcp.server import create_server
    settings, auth = provider
    configure_logging(None)
    app = create_server(store, settings.owner_id, auth).http_app()
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url="https://onigiri.invalid") as client:
            response = await client.get("/auth/callback", params={"error": "PROVIDER-ERROR-SENTINEL", "error_description": "CALLBACK-SECRET-SENTINEL"})
            assert response.status_code == 400
            assert "SENTINEL" not in response.text
    captured = capsys.readouterr()
    assert "SENTINEL" not in captured.out + captured.err


@pytest.mark.anyio
async def test_mocked_github_subject_and_persistent_registration(provider, monkeypatch):
    from dataclasses import replace
    from fastmcp.server.auth.providers.github import GitHubTokenVerifier
    from onigiri_mcp.auth import create_provider
    settings, first = provider
    assert first._client_registration_ttl_seconds == 604800
    calls = []
    def mock(request):
        calls.append(request.url.path)
        if request.headers["authorization"] == "Bearer REVOKED-SENTINEL":
            return httpx2.Response(401, json={"message": "invalid"})
        if request.url.path == "/user":
            return httpx2.Response(200, json={"id": 314159, "login": "fixture"})
        return httpx2.Response(200, json=[], headers={"x-oauth-scopes": "read:user"})
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(mock)) as client:
        verifier = GitHubTokenVerifier(required_scopes=["read:user"], http_client=client)
        token = await verifier.verify_token("FIXTURE-TOKEN-SENTINEL")
        assert token.subject == settings.owner_id
        assert token.scopes == ["read:user"]
        assert await verifier.verify_token("REVOKED-SENTINEL") is None
    from mcp.shared.auth import OAuthClientInformationFull
    await first.register_client(OAuthClientInformationFull(client_id="fixture-registration",
                                redirect_uris=["https://claude.ai/api/mcp/auth_callback"]))
    assert (await create_provider(settings).get_client("fixture-registration")).client_id == "fixture-registration"
    assert await create_provider(replace(settings, jwt_signing_key="b2" * 32)).get_client("fixture-registration") is None
    assert len(list((settings.auth_home / "oauth-proxy").iterdir())) == 2
