"""``onigiri.desktop.main`` with a fake ``webview`` module in ``sys.modules``.

No test here opens a native window. Each points ``ONIGIRI_HOME`` at a short
temporary directory, because the focus socket lives there and a Unix socket
path is limited to ~104 bytes on macOS.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from test_desktop_runtime import FakeWindow

import onigiri.desktop as desktop_pkg
from onigiri.desktop import runtime
from onigiri.desktop.instance import SingleInstance


class FakeEvent:
    def __init__(self) -> None:
        self.handlers: list[Callable[[], object]] = []

    def __iadd__(self, handler: Callable[[], object]) -> FakeEvent:
        self.handlers.append(handler)
        return self


class NativeWindow(FakeWindow):
    def __init__(self, title: str, options: dict[str, object]) -> None:
        super().__init__()
        self.title = title
        self.options = options
        self.events = types.SimpleNamespace(closing=FakeEvent(), loaded=FakeEvent())
        self.became_visible = threading.Event()

    def show(self) -> None:
        super().show()
        self.became_visible.set()


class FakeWebview:
    """Records what ``main`` asks of pywebview; ``during_start`` plays the GUI loop."""

    def __init__(self) -> None:
        self.windows: list[NativeWindow] = []
        self.start_options: dict[str, object] = {}
        self.during_start: Callable[[Callable[[], None]], None] = lambda boot: boot()
        self.module = types.ModuleType("webview")
        self.menu = types.ModuleType("webview.menu")
        self.menu.Menu = lambda title, items=(): ("menu", title, list(items))
        self.menu.MenuAction = lambda title, function: ("action", title, function)
        self.module.menu = self.menu
        self.module.settings = {"ALLOW_FILE_URLS": True}
        self.module.create_window = self._create_window
        self.module.start = self._start

    def _create_window(self, title: str, **options: object) -> NativeWindow:
        window = NativeWindow(title, options)
        self.windows.append(window)
        return window

    def _start(self, func: Callable[[], None], **options: object) -> None:
        self.start_options = options
        self.during_start(func)


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    directory = Path(tempfile.mkdtemp(prefix="oni-"))
    monkeypatch.setenv("ONIGIRI_HOME", str(directory))
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)


@pytest.fixture()
def webview(monkeypatch: pytest.MonkeyPatch) -> FakeWebview:
    fake = FakeWebview()
    monkeypatch.setitem(sys.modules, "webview", fake.module)
    monkeypatch.setitem(sys.modules, "webview.menu", fake.menu)
    return fake


def test_main_opens_the_window_signs_in_and_cleans_up(
    home: Path, webview: FakeWebview, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Stand-in for the macOS hooks installing; their real behavior is
    # covered in test_desktop_cocoa.py.
    monkeypatch.setattr(desktop_pkg, "_install_native", lambda desktop: None)
    sessions: list[object] = []

    def gui_loop(boot: Callable[[], None]) -> None:
        boot()
        window = webview.windows[0]
        (on_closing,) = window.events.closing.handlers
        assert on_closing.__self__.agent_sessions is not None
        sessions.append(on_closing.__self__.agent_sessions)
        # A second launch while the app runs focuses this window.
        assert SingleInstance(home).notify()
        assert window.became_visible.wait(5)

    webview.during_start = gui_loop
    assert desktop_pkg.main() == 0

    (window,) = webview.windows
    assert window.title == "Onigiri"
    assert window.options["html"] == runtime.LOADING_PAGE
    assert webview.module.settings["ALLOW_FILE_URLS"] is False
    # The native adapter clears WebKit's store itself and waits for it;
    # pywebview's private mode clears the same store without waiting.
    assert webview.start_options["private_mode"] is False
    on_closing = window.events.closing.handlers[0]
    assert on_closing.__self__.hide_on_close
    assert on_closing.__self__.agent_sessions is None
    assert sessions[0].active_count() == 0
    # pywebview already supplies a View menu; a second one would duplicate it.
    assert webview.start_options["menu"] == [
        ("menu", "Navigate", [("action", "Reload", on_closing.__self__.reload)])
    ]
    (url,) = window.urls
    assert "/_desktop/bootstrap?nonce=" in url
    # After the GUI loop returns: the owned server is gone and the lock is free.
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", urlsplit(url).port), timeout=2)
    survivor = SingleInstance(home)
    assert survivor.acquire()
    survivor.release()


def test_without_the_native_hooks_the_window_loads_nothing(
    home: Path, webview: FakeWebview
) -> None:
    # The fake has no webview.platforms.cocoa, so the navigation and
    # Dock-reopen hooks cannot install: fail closed, start no server.
    assert desktop_pkg.main() == 0
    (window,) = webview.windows
    assert window.urls == []
    assert window.prompts == []
    assert "oni serve" in window.pages[0]
    assert not (home / "onigiri.db").exists()
    (on_closing,) = window.events.closing.handlers
    assert on_closing() is None  # close quits: a hidden window could not come back
    assert window.events.loaded.handlers == []


def test_main_explains_a_missing_pywebview(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "webview", None)
    assert desktop_pkg.main() == 2
    assert "pywebview" in capsys.readouterr().err
    survivor = SingleInstance(home)
    assert survivor.acquire()
    survivor.release()


def test_a_second_launch_focuses_the_first_and_opens_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "webview", None)  # importing it would return 2
    first = SingleInstance(home)
    assert first.acquire()
    focused = threading.Event()
    assert first.listen(focused.set)
    try:
        assert desktop_pkg.main() == 0
        assert focused.wait(5)
    finally:
        first.release()


def test_a_second_launch_that_cannot_reach_the_first_says_so(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = SingleInstance(home)
    assert first.acquire()  # holds the lock but never listens
    try:
        assert desktop_pkg.main() == 1
        assert "already running" in capsys.readouterr().err
    finally:
        first.release()


def _python(code: str, home: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "ONIGIRI_HOME": str(home)}
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                          text=True, timeout=60)


def test_cli_and_web_never_import_the_gui_stack(home: Path) -> None:
    result = _python(
        "import sys\n"
        "import onigiri.cli, onigiri.web.app\n"
        "import onigiri.desktop, onigiri.desktop.runtime\n"
        "import onigiri.desktop.server, onigiri.desktop.instance\n"
        "loaded = {'webview', 'objc', 'AppKit'} & set(sys.modules)\n"
        "assert not loaded, loaded\n",
        home,
    )
    assert result.returncode == 0, result.stderr


def test_python_dash_m_runs_main(home: Path) -> None:
    result = _python(
        "import runpy, sys\n"
        "sys.modules['webview'] = None\n"
        "runpy.run_module('onigiri.desktop', run_name='__main__')\n",
        home,
    )
    assert result.returncode == 2
    assert "pywebview" in result.stderr
