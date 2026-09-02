"""The app is exercised through fastapi's TestClient, which needs no socket."""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from onigiri import db, items
from onigiri.web import app as web_app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    conn = db.connect(tmp_path / "onigiri.db")
    db.init_schema(conn)
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    conn.close()
    # TestClient defaults to `http://testserver`, which the Host guard refuses
    # — correctly. Every test that is not about the guard needs a loopback
    # base_url so it exercises the route rather than the middleware.
    return TestClient(web_app.create_app(), base_url="http://127.0.0.1:8766")


def test_the_index_renders(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "AUTH" in response.text


def test_static_assets_are_served(client: TestClient) -> None:
    assert client.get("/static/vendor/sortable.min.js").status_code == 200


def test_rendered_page_fingerprints_first_party_assets(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A running server must point browsers at changed app assets."""
    static = tmp_path / "static"
    static.mkdir()
    assets = ("app.css", "app.js")
    for name in assets:
        (static / name).write_text(name, encoding="utf-8")
    monkeypatch.setattr(web_app, "STATIC", static)

    before = client.get("/").text
    old_versions = {name: (static / name).stat().st_mtime_ns for name in assets}
    for name, version in old_versions.items():
        assert f'"/static/{name}?v={version}"' in before

    for name in assets:
        path = static / name
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1))

    after = client.get("/").text
    for name, old_version in old_versions.items():
        new_version = (static / name).stat().st_mtime_ns
        assert f'"/static/{name}?v={old_version}"' not in after
        assert f'"/static/{name}?v={new_version}"' in after


def test_a_non_loopback_host_header_is_refused(client: TestClient) -> None:
    # DNS rebinding: an attacker's page re-resolves its own hostname to
    # 127.0.0.1, so the request arrives with their Host header.
    response = client.get("/", headers={"Host": "evil.example.com"})
    assert response.status_code == 421


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "127.0.0.1:8766",
                                  "localhost:8766", "[::1]:8766"])
def test_loopback_host_headers_are_accepted(client: TestClient, host: str) -> None:
    assert client.get("/", headers={"Host": host}).status_code == 200


def test_serve_refuses_a_routable_bind(tmp_path: Path) -> None:
    # Same stance as ics.serve: a routable bind publishes your task titles at
    # a guessable address.
    with pytest.raises(ValueError, match="loopback"):
        web_app.serve(host="0.0.0.0", port=0)


def test_each_request_gets_its_own_connection(client: TestClient) -> None:
    # A sqlite3 connection belongs to its creating thread and FastAPI runs sync
    # endpoints in a threadpool, so a shared one is a latent ProgrammingError.
    assert client.get("/").status_code == 200
    assert client.get("/").status_code == 200


# --- Findings from the task review -------------------------------------------


@pytest.mark.parametrize(
    "host",
    [
        "",                          # absent or empty Host must not fail open
        "evil.example.com",
        "evil.com:8766",
        "127.0.0.1.evil.com",
        "localhost:8766@evil.com",   # naive rsplit(":") read this as "localhost"
        "127.0.0.1:8766@evil.com",
        "[::1]:8766@evil.com",
        "[::1]junk",
    ],
)
def test_a_host_that_is_not_this_machine_is_refused(
    client: TestClient, host: str
) -> None:
    # This check is the whole security model, so it fails closed on anything it
    # does not positively recognise — including a missing header.
    assert client.get("/", headers={"Host": host}).status_code == 421


def test_the_page_shell_references_only_assets_that_exist() -> None:
    # base.html loading a 404 on every page view is the kind of thing nobody
    # notices until they are debugging something else.
    from onigiri.web import app as module

    shell = (module.TEMPLATES / "base.html").read_text(encoding="utf-8")
    for reference in re.findall(r'(?:src|href)="/static/([^"]+)"', shell):
        path = reference.partition("?")[0]
        assert (module.STATIC / path).is_file(), f"missing /static/{path}"
