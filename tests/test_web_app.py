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
    assets = ("app.css", "app.js", "workspace.css", "workspace.js", "pocket-friend.png")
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


# --- Mutation guard: shared by `oni serve` and the desktop window -------------


def _save_note(client: TestClient, **kwargs: object):
    """POST a note body edit; kwargs go straight to ``client.post``."""
    return client.post("/api/notes/plan", **kwargs)


@pytest.fixture()
def note(client: TestClient, tmp_path: Path) -> str:
    conn = db.connect(tmp_path / "onigiri.db")
    from onigiri import docs

    slug = docs.create_note(conn, title="Plan", body="v1").slug
    conn.close()
    assert slug == "plan"
    return slug


def _body(tmp_path: Path) -> str:
    conn = db.connect(tmp_path / "onigiri.db", read_only=True)
    try:
        return conn.execute("SELECT body FROM note WHERE slug = 'plan'").fetchone()[0]
    finally:
        conn.close()


def test_a_same_origin_json_write_is_accepted(
    client: TestClient, note: str, tmp_path: Path
) -> None:
    response = _save_note(client, json={"body": "v2"},
                          headers={"Origin": "http://127.0.0.1:8766"})
    assert response.status_code == 200
    assert _body(tmp_path) == "v2"


def test_a_json_write_without_origin_is_accepted_in_server_mode(
    client: TestClient, note: str, tmp_path: Path
) -> None:
    # Machine callers (curl, scripts) send no Origin. Browsers always attach
    # one to a POST, so this does not reopen cross-site writes.
    assert _save_note(client, json={"body": "v2"}).status_code == 200
    assert _body(tmp_path) == "v2"


@pytest.mark.parametrize("origin", [
    "https://evil.example.com",
    "null",
    "http://127.0.0.1:9999",      # another local server's page
    "http://localhost:8766",      # same machine, different origin
    "https://127.0.0.1:8766",
])
def test_a_write_from_another_origin_is_refused(
    client: TestClient, note: str, tmp_path: Path, origin: str
) -> None:
    response = _save_note(client, json={"body": "pwned"}, headers={"Origin": origin})
    assert response.status_code == 403
    assert _body(tmp_path) == "v1"


@pytest.mark.parametrize("headers", [
    {},                                              # no Content-Type at all
    {"Content-Type": "text/plain"},
    {"Content-Type": "application/x-www-form-urlencoded"},
    {"Content-Type": "multipart/form-data; boundary=x"},
])
def test_a_write_that_is_not_json_is_refused_before_the_route(
    client: TestClient, note: str, tmp_path: Path, headers: dict[str, str]
) -> None:
    # Enforced by Onigiri, not inherited from FastAPI's version-dependent
    # body parsing: these are the shapes a cross-site form or no-cors fetch
    # can send without a preflight.
    response = _save_note(client, content=b'{"body": "pwned"}', headers=headers)
    assert response.status_code == 415
    assert _body(tmp_path) == "v1"


def test_a_json_suffix_media_type_is_accepted(
    client: TestClient, note: str, tmp_path: Path
) -> None:
    response = _save_note(client, content=b'{"body": "v2"}',
                          headers={"Content-Type": "application/merge-patch+json"})
    assert response.status_code == 200


# --- Schema compatibility is checked on every request -------------------------


def _bump_schema(tmp_path: Path) -> None:
    """What a newer `oni` does to the store while this server keeps running."""
    raw = sqlite3.connect(tmp_path / "onigiri.db")
    raw.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
    raw.commit()
    raw.close()


def test_a_page_refuses_a_store_migrated_under_the_running_server(
    client: TestClient, tmp_path: Path
) -> None:
    assert client.get("/").status_code == 200
    _bump_schema(tmp_path)
    response = client.get("/")
    assert response.status_code == 503
    assert "newer" in response.text


def test_a_write_refuses_a_store_migrated_under_the_running_server(
    client: TestClient, note: str, tmp_path: Path
) -> None:
    _bump_schema(tmp_path)
    response = _save_note(client, json={"body": "v2"})
    assert response.status_code == 503
    assert "newer" in response.json()["error"]
    raw = sqlite3.connect(tmp_path / "onigiri.db")
    assert raw.execute("SELECT body FROM note WHERE slug = 'plan'").fetchone()[0] == "v1"
    raw.close()
