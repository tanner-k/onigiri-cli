"""The desktop's own Uvicorn server, run on a thread inside the app process.

The socket is bound at construction and handed to Uvicorn, never closed and
reopened: probing for a free port and binding it later leaves a window in
which something else can take it. Being in-process is also the orphan
guarantee — when the app process ends, so does its server.
"""

from __future__ import annotations

import socket
import threading
import time

import uvicorn

HOST = "127.0.0.1"


class ServerError(RuntimeError):
    """The server died or never became ready."""


class ManagedServer:
    """One Uvicorn server on an OS-assigned loopback port, owned by the caller."""

    def __init__(self, app: object) -> None:
        self._socket = socket.create_server((HOST, 0))
        self.port: int = self._socket.getsockname()[1]
        # log_config=None: an embedded server must not reconfigure the host
        # process's logging. access_log=False: request lines would carry the
        # one-use sign-in nonce.
        config = uvicorn.Config(
            app, lifespan="off", log_config=None, log_level="warning", access_log=False
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(
            target=self._run, name="onigiri-desktop-server", daemon=True
        )
        self._error: BaseException | None = None

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}"

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        try:
            self._server.run(sockets=[self._socket])
        except BaseException as exc:  # SystemExit too: uvicorn exits on startup failure
            self._error = exc

    def wait_ready(self, timeout: float) -> None:
        """Block until the server accepts requests.

        Raises:
            ServerError: the server thread ended, or ``timeout`` passed first.
        """
        deadline = time.monotonic() + timeout
        while not self._server.started:
            if not self._thread.is_alive():
                raise ServerError(f"the Onigiri server stopped during startup: {self._error!r}")
            if time.monotonic() >= deadline:
                raise ServerError(f"the Onigiri server did not start within {timeout:g}s")
            time.sleep(0.02)

    def stop(self, timeout: float = 5.0) -> None:
        """Stop this server and release its port. Safe to call repeatedly."""
        self._server.should_exit = True
        if self._thread.is_alive():
            self._thread.join(timeout)
        self._socket.close()
