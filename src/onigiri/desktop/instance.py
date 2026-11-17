"""One desktop instance per data directory, and second-launch focus.

LaunchServices already reuses a running Onigiri.app on a double-click; this
covers ``open -n``, ``oni-desktop`` from a terminal, and a second copy of the
app. The lock is ``flock(2)``, which the kernel drops when the process dies,
so a crash never leaves a stale lock. The focus request is one line over a
Unix socket beside it.
"""

from __future__ import annotations

import fcntl
import logging
import socket
import threading
from collections.abc import Callable
from pathlib import Path
from typing import IO

log = logging.getLogger(__name__)

FOCUS = b"focus\n"


class SingleInstance:
    """The desktop instance lock for ``directory`` (normally ``config.home()``)."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory
        self._lock: IO[str] | None = None
        self._listener: socket.socket | None = None
        self._stopped = threading.Event()

    @property
    def _socket_path(self) -> Path:
        return self._dir / "desktop.sock"

    def acquire(self) -> bool:
        """Take the lock. False when another live instance holds it."""
        self._dir.mkdir(parents=True, exist_ok=True)
        handle = (self._dir / "desktop.lock").open("a")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return False
        self._lock = handle
        return True

    def listen(self, on_focus: Callable[[], None]) -> bool:
        """Call ``on_focus`` whenever a later launch asks. Needs :meth:`acquire`.

        Returns False, with the lock still held, when the socket cannot be
        bound (an ``ONIGIRI_HOME`` path past the ~104-byte Unix socket limit).
        """
        path = self._socket_path
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            # We hold the lock, so any socket file here is a crash leftover.
            path.unlink(missing_ok=True)
            listener.bind(str(path))
            path.chmod(0o600)
            listener.listen()
        except OSError as exc:
            listener.close()
            log.warning("second-launch focus is unavailable: %s", exc)
            return False
        # ponytail: poll accept() every 0.5s rather than rely on close()
        # waking a blocked accept, which Linux does not do.
        listener.settimeout(0.5)
        self._listener = listener
        threading.Thread(
            target=self._serve, args=(listener, on_focus),
            name="onigiri-desktop-focus", daemon=True,
        ).start()
        return True

    def _serve(self, listener: socket.socket, on_focus: Callable[[], None]) -> None:
        while not self._stopped.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with conn:
                conn.settimeout(1)
                try:
                    request = conn.recv(len(FOCUS))
                except OSError:
                    continue
            if request == FOCUS:
                on_focus()

    def notify(self) -> bool:
        """Ask the running instance to focus. False when none answers."""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(2)
                client.connect(str(self._socket_path))
                client.sendall(FOCUS)
        except OSError:
            return False
        return True

    def release(self) -> None:
        """Stop listening and drop the lock. Safe to call repeatedly."""
        self._stopped.set()
        if self._listener is not None:
            self._listener.close()
            self._listener = None
            self._socket_path.unlink(missing_ok=True)
        if self._lock is not None:
            self._lock.close()  # closing the descriptor drops the flock
            self._lock = None
