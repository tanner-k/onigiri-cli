"""The app is exercised through fastapi's TestClient, which needs no socket."""

from __future__ import annotations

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
