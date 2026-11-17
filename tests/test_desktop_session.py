"""The desktop window's per-launch session, exercised through TestClient.

Only the desktop app passes a ``DesktopSession`` to ``create_app``; plain
``create_app()`` (what ``oni serve`` runs) must stay cookie-free, which the
existing web tests already cover by never bootstrapping.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from onigiri import db, docs, items
from onigiri.web import app as web_app

ORIGIN = "http://127.0.0.1:8766"


@pytest.fixture()
def store(tmp_path: Path) -> Path:
    path = tmp_path / "onigiri.db"
    conn = db.connect(path)
    db.init_schema(conn)
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    docs.create_note(conn, title="Plan", body="v1")
    conn.close()
    return path


@pytest.fixture()
def session() -> web_app.DesktopSession:
    return web_app.DesktopSession()


@pytest.fixture()
def client(store: Path, session: web_app.DesktopSession) -> TestClient:
    return TestClient(
        web_app.create_app(desktop=session), base_url=ORIGIN, follow_redirects=False
    )


def _signed_in(client: TestClient, session: web_app.DesktopSession) -> TestClient:
    assert client.get(session.bootstrap_path()).status_code == 303
    return client


@pytest.mark.parametrize("path", ["/", "/table", "/static/app.css", "/api/docs"])
def test_every_route_and_asset_is_closed_without_the_session(
    client: TestClient, path: str
) -> None:
    assert client.get(path).status_code == 403


def test_a_write_is_closed_without_the_session(client: TestClient) -> None:
    response = client.post("/api/notes/plan", json={"body": "x"},
                           headers={"Origin": ORIGIN})
    assert response.status_code == 403


def test_bootstrap_sets_a_strict_http_only_cookie_and_drops_the_nonce(
    client: TestClient, session: web_app.DesktopSession
) -> None:
    response = client.get(session.bootstrap_path())
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    cookie = response.headers["set-cookie"].lower()
    assert cookie.startswith(f"{web_app.DesktopSession.COOKIE}=")
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert "path=/" in cookie


def test_the_session_opens_pages_and_assets(
    client: TestClient, session: web_app.DesktopSession
) -> None:
    _signed_in(client, session)
    assert client.get("/").status_code == 200
    assert client.get("/static/app.css").status_code == 200


def test_a_bootstrap_nonce_works_once(
    client: TestClient, session: web_app.DesktopSession
) -> None:
    path = session.bootstrap_path()
    assert client.get(path).status_code == 303
    fresh = TestClient(client.app, base_url=ORIGIN, follow_redirects=False)
    assert fresh.get(path).status_code == 403


@pytest.mark.parametrize("query", ["", "?nonce=", "?nonce=guess"])
def test_an_unknown_nonce_is_refused(client: TestClient, query: str) -> None:
    response = client.get(web_app.DesktopSession.BOOTSTRAP_PATH + query)
    assert response.status_code == 403
    assert "set-cookie" not in response.headers


def test_a_forged_cookie_is_refused(client: TestClient) -> None:
    client.cookies.set(web_app.DesktopSession.COOKIE, "forged")
    assert client.get("/").status_code == 403


def test_a_previous_launch_cookie_does_not_open_this_launch(
    store: Path, client: TestClient, session: web_app.DesktopSession
) -> None:
    _signed_in(client, session)
    old = client.cookies[web_app.DesktopSession.COOKIE]
    relaunched = TestClient(
        web_app.create_app(desktop=web_app.DesktopSession()), base_url=ORIGIN
    )
    relaunched.cookies.set(web_app.DesktopSession.COOKIE, old)
    assert relaunched.get("/").status_code == 403


def test_a_desktop_write_needs_its_own_origin(
    client: TestClient, session: web_app.DesktopSession, store: Path
) -> None:
    _signed_in(client, session)
    # Server mode lets a machine caller omit Origin; the desktop has no
    # machine callers, so a write without one is refused.
    assert client.post("/api/notes/plan", json={"body": "x"}).status_code == 403
    response = client.post("/api/notes/plan", json={"body": "v2"},
                           headers={"Origin": ORIGIN})
    assert response.status_code == 200


def test_the_host_guard_still_runs_first(
    client: TestClient, session: web_app.DesktopSession
) -> None:
    path = session.bootstrap_path()
    assert client.get(path, headers={"Host": "evil.example.com"}).status_code == 421
    # The refused request must not have spent the nonce.
    assert client.get(path).status_code == 303


def test_only_a_get_can_spend_a_nonce(
    client: TestClient, session: web_app.DesktopSession
) -> None:
    path = session.bootstrap_path()
    response = client.post(path, json={}, headers={"Origin": ORIGIN})
    assert response.status_code == 403
    assert "set-cookie" not in response.headers
    assert client.get(path).status_code == 303


@pytest.mark.parametrize("path", ["/", "/notes/plan", "/static/app.css"])
def test_desktop_responses_keep_every_resource_local(
    client: TestClient, session: web_app.DesktopSession, path: str
) -> None:
    # The navigation hook never sees an <img> or stylesheet fetch, including
    # one inside the note preview's srcdoc frame, which inherits this policy.
    _signed_in(client, session)
    policy = client.get(path).headers["content-security-policy"]
    directives = {d.split()[0]: d.split()[1:] for d in policy.split("; ")}
    assert directives["default-src"] == ["'self'"]
    assert directives["img-src"] == ["'self'", "data:"]
    assert directives["style-src"] == ["'self'", "'unsafe-inline'"]
    assert directives["object-src"] == ["'none'"]
    assert directives["base-uri"] == ["'none'"]


def test_server_mode_sends_no_desktop_policy(store: Path) -> None:
    plain = TestClient(web_app.create_app(), base_url=ORIGIN)
    assert "content-security-policy" not in plain.get("/").headers
