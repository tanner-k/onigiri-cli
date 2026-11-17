"""The desktop's in-process server, over real loopback sockets.

These tests own every server they start and stop it in ``finally``; nothing
here binds a fixed port or touches another process's server.
"""

from __future__ import annotations

import http.client
import logging
import socket
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from onigiri import db
from onigiri.desktop.server import ManagedServer, ServerError
from onigiri.web import app as web_app


@pytest.fixture(autouse=True)
def store(tmp_path: Path) -> Path:
    path = tmp_path / "onigiri.db"
    conn = db.connect(path)
    db.init_schema(conn)
    conn.close()
    return path


@pytest.fixture()
def session() -> web_app.DesktopSession:
    return web_app.DesktopSession()


@pytest.fixture()
def server(session: web_app.DesktopSession) -> Iterator[ManagedServer]:
    managed = ManagedServer(web_app.create_app(desktop=session))
    try:
        yield managed
    finally:
        managed.stop()


def _get(port: int, path: str, headers: dict[str, str] | None = None) -> http.client.HTTPResponse:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
    response = conn.getresponse()
    response.read()
    conn.close()
    return response


def test_the_port_is_bound_on_loopback_before_the_server_starts(server: ManagedServer) -> None:
    # Bind-and-keep, never probe-then-reopen: the OS-assigned port is ours
    # from construction, so nothing can take it between choosing and serving.
    assert server.url == f"http://127.0.0.1:{server.port}"
    assert server.port > 0
    with socket.create_connection(("127.0.0.1", server.port), timeout=2):
        pass


def test_it_serves_the_desktop_app_over_a_real_socket(
    server: ManagedServer, session: web_app.DesktopSession
) -> None:
    server.start()
    server.wait_ready(timeout=10)

    assert _get(server.port, "/").status == 403
    signed_in = _get(server.port, session.bootstrap_path())
    assert signed_in.status == 303
    cookie = signed_in.getheader("set-cookie").split(";", 1)[0]
    assert _get(server.port, "/", {"Cookie": cookie}).status == 200


def test_stop_closes_the_port_and_ends_the_thread(server: ManagedServer) -> None:
    server.start()
    server.wait_ready(timeout=10)
    server.stop()

    assert not server.running
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", server.port), timeout=2)


def test_stop_is_idempotent_and_safe_before_start(session: web_app.DesktopSession) -> None:
    never_started = ManagedServer(web_app.create_app(desktop=session))
    never_started.stop()
    never_started.stop()
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", never_started.port), timeout=2)


def test_stopping_the_desktop_server_leaves_another_server_running(
    server: ManagedServer,
) -> None:
    # Stand-in for a separately started `oni serve`: the desktop must only
    # ever stop the server it owns.
    other = ManagedServer(web_app.create_app())
    try:
        other.start()
        server.start()
        other.wait_ready(timeout=10)
        server.wait_ready(timeout=10)
        server.stop()
        assert _get(other.port, "/").status == 200
    finally:
        other.stop()


def test_a_server_that_dies_on_startup_reports_why(
    server: ManagedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(self: uvicorn.Server, sockets: list[socket.socket] | None = None) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(uvicorn.Server, "run", explode)
    server.start()
    with pytest.raises(ServerError, match="boom"):
        server.wait_ready(timeout=10)


def test_a_server_that_never_becomes_ready_times_out(
    server: ManagedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()

    def hang(self: uvicorn.Server, sockets: list[socket.socket] | None = None) -> None:
        release.wait(10)

    monkeypatch.setattr(uvicorn.Server, "run", hang)
    server.start()
    try:
        with pytest.raises(ServerError, match="did not start"):
            server.wait_ready(timeout=0.2)
    finally:
        release.set()


def test_requests_and_sign_in_links_are_not_logged(
    server: ManagedServer, session: web_app.DesktopSession, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    server.start()
    server.wait_ready(timeout=10)
    path = session.bootstrap_path()
    _get(server.port, path)
    _get(server.port, "/")
    nonce = path.partition("nonce=")[2]
    assert nonce not in caplog.text
    assert not [r for r in caplog.records if r.name == "uvicorn.access"]
