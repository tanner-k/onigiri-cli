"""What the desktop app does, apart from the native window it drives.

``Desktop`` talks to the window only through the handful of pywebview
``Window`` methods it calls, so it runs headless under test against a fake.
"""

from __future__ import annotations

import html
import logging
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol
from urllib.parse import urlsplit

from onigiri import config, db
from onigiri.desktop.server import ManagedServer
from onigiri.web.app import DesktopSession, create_app

if TYPE_CHECKING:
    from onigiri.agent_sessions import SessionManager

log = logging.getLogger(__name__)

READY_TIMEOUT = 10.0

#: Base URL for the runtime's own HTML pages. pywebview defaults to a
#: file:// base, which WebKit reports as the navigation URL and the
#: pre-navigation policy refuses.
LOCAL_BASE = "about:blank"

LOADING_PAGE = """<!doctype html><meta charset="utf-8"><title>Onigiri</title>
<body style="font:15px -apple-system,sans-serif;display:grid;place-items:center;
height:90vh;color:#555">Starting Onigiri…</body>"""


class Window(Protocol):
    """The pywebview ``Window`` methods the runtime uses."""

    def create_confirmation_dialog(self, title: str, message: str) -> bool: ...
    def load_url(self, url: str) -> None: ...
    def load_html(self, content: str, base_uri: str) -> None: ...
    def evaluate_js(self, script: str) -> object: ...
    def destroy(self) -> None: ...
    def hide(self) -> None: ...
    def show(self) -> None: ...


RETRY = "Fix the cause, then choose <b>Navigate &rsaquo; Reload</b> to try again."

REINSTALL = (
    "This build is incomplete or its pywebview version is unsupported. "
    "Reinstall Onigiri, or use the browser UI by running <code>oni serve</code>."
)


def error_page(problem: BaseException | str, store: Path, remedy: str = RETRY) -> str:
    """A startup failure as a page, so the window is never blank.

    ``remedy`` is trusted markup (one of the constants above); ``problem``
    and ``store`` are escaped.
    """
    return f"""<!doctype html><meta charset="utf-8"><title>Onigiri</title>
<body style="font:15px -apple-system,sans-serif;max-width:40em;margin:3em auto;color:#222">
<h1 style="font-size:20px">Onigiri could not start</h1>
<p>{html.escape(str(problem))}</p>
<p>Store: <code>{html.escape(str(store))}</code></p>
<p>{remedy}</p></body>"""


#: Documents that load in the window without fetching anything.
LOCAL_DOCUMENTS = frozenset({"", "about:blank", "about:srcdoc"})


def navigation(url: str, origin: str | None) -> Literal["allow", "external", "block"]:
    """Where a navigation may go: the app, the browser, or nowhere.

    Only the app's own origin (``None`` before the server is up) and local
    documents load in its window: ``about:blank`` for the runtime's pages,
    ``""`` for the window's initial ``html=`` page (pywebview loads it on an
    empty base URL), ``about:srcdoc`` for the sandboxed note preview. None
    of those fetches anything. HTTPS elsewhere belongs in the user's
    browser; every other scheme or origin is refused.
    """
    if url in LOCAL_DOCUMENTS:
        return "allow"
    parts = urlsplit(url)
    if origin is not None and f"{parts.scheme}://{parts.netloc}".lower() == origin.lower():
        return "allow"
    return "external" if parts.scheme == "https" and parts.netloc else "block"


class Desktop:
    """The desktop app's lifecycle: store, server, sign-in, close and quit."""

    def __init__(self, window: Window) -> None:
        self.window = window
        self.session = DesktopSession()
        self.server: ManagedServer | None = None
        self.agent_sessions: SessionManager | None = None
        #: Native quit runs on the main thread; pywebview's dialog waits for it.
        self.confirm_quit: Callable[[str, str], bool] | None = None
        #: Native WebKit resolves the dirty-editor prompt without blocking its loop.
        self.request_reload: Callable[[], None] | None = None
        #: Set by the native layer once it can bring a hidden window back.
        self.hide_on_close = False
        #: Why the window cannot be made safe; boot then shows it and starts
        #: nothing. Set when the native navigation hooks fail to install.
        self.refusal: str | None = None
        #: Runs, and must finish, before anything can set the session cookie
        #: (the native layer clears WebKit's website data here).
        self.before_sign_in: Callable[[], None] | None = None
        self._quitting = False
        self._booting = threading.Lock()
        self._lifecycle = threading.RLock()

    # --- startup -------------------------------------------------------------

    def boot(self) -> None:
        """Open the store, start the server, sign the window in.

        Runs on pywebview's worker thread, never the main thread: the store
        prompt blocks until the user answers.
        """
        if not self._booting.acquire(blocking=False):
            return  # a boot is already in progress
        try:
            self._boot()
        finally:
            self._booting.release()

    def _boot(self) -> None:
        if self._quitting:
            return
        store = config.home() / "onigiri.db"
        if self.refusal is not None:
            self.window.load_html(
                error_page(self.refusal, store, remedy=REINSTALL), base_uri=LOCAL_BASE
            )
            return
        if not store.exists() and not self.window.create_confirmation_dialog(
            "Create an Onigiri store?",
            f"No Onigiri store was found at:\n{store}\n\n"
            "Create a new, empty store there? Apps opened from Finder do not "
            "read shell settings such as ONIGIRI_HOME. Cancel quits without "
            "creating anything.",
        ):
            self.will_quit()  # destroying the window must not turn into hiding it
            self.window.destroy()
            return
        try:
            if self.before_sign_in is not None:
                self.before_sign_in()
            conn = db.connect(config.db_path())
            try:
                db.init_schema(conn)
            finally:
                conn.close()
            with self._lifecycle:
                if self._quitting:
                    return
                if self.agent_sessions is None:
                    from onigiri.agent_sessions import SessionManager

                    self.agent_sessions = SessionManager(config.db_path())
                if self.server is None:
                    self.server = ManagedServer(create_app(
                        desktop=self.session, agent_sessions=self.agent_sessions
                    ))
                    self.server.start()
                self.server.wait_ready(READY_TIMEOUT)
                server = self.server
        except Exception as exc:
            log.exception("desktop startup failed")
            self._stop_resources()
            self.window.load_html(error_page(exc, store), base_uri=LOCAL_BASE)
            return
        if not self._quitting:
            self.window.load_url(server.url + self.session.bootstrap_path())

    def reload(self) -> threading.Thread | None:
        """Navigate › Reload: retry a failed startup, or reload the current page."""
        if self.server is not None:
            if self.request_reload is not None:
                self.request_reload()
            else:
                self.window.evaluate_js("window.location.reload()")
            return None
        retry = threading.Thread(target=self.boot, name="onigiri-desktop-boot", daemon=True)
        retry.start()
        return retry

    # --- navigation ----------------------------------------------------------

    def _origin(self) -> str | None:
        return self.server.url if self.server is not None else None

    def admit_navigation(self, url: str, *, user_click: bool) -> bool:
        """The pre-navigation policy: True lets ``url`` load in the window.

        Called by the native ``WKNavigationDelegate`` before a document or
        frame navigation is requested; subresources are the desktop CSP's
        job. A clicked HTTPS link opens in the user's browser instead; a
        script redirect or form post elsewhere is only refused, so the page
        can never spawn browser tabs on its own.
        """
        action = navigation(url, self._origin())
        if action == "allow":
            return True
        if action == "external" and user_click:
            webbrowser.open(url)
        log.info("refused an in-window navigation (%s)", action)
        return False

    def on_new_window(self, url: str) -> None:
        """A clicked ``target=_blank`` link: never a second window."""
        action = navigation(url, self._origin())
        if action == "allow" and url not in LOCAL_DOCUMENTS:
            self.window.load_url(url)
        elif action == "external":
            webbrowser.open(url)

    # --- close, reopen, quit ---------------------------------------------------

    def on_closing(self) -> bool | None:
        """pywebview ``closing``: False cancels the close and hides instead."""
        if self.hide_on_close and not self._quitting:
            self.window.hide()
            return False
        return None

    def will_quit(self) -> bool:
        """Confirm stopping active terminals; cancellation keeps the app running."""
        if self._quitting:
            return True
        active = self.agent_sessions.active_count() if self.agent_sessions is not None else 0
        if active:
            confirm = self.confirm_quit or self.window.create_confirmation_dialog
            if not confirm(
                "Stop terminals and quit Onigiri?",
                f"{active} active terminal session(s) and their commands will stop "
                "when Onigiri quits. Saved agent conversations can be resumed from "
                "Sessions. Shells reopen fresh; running commands and shell state "
                "are not restored.\n\nCancel keeps all terminals running.",
            ):
                return False
        self._quitting = True
        return True

    def show(self) -> None:
        """Dock reopen or a second launch: bring the window back.

        A hidden window may have sat through a newer ``oni`` migrating the
        store, so recheck it now rather than on the next click.
        """
        self.window.show()
        if self.server is None:
            return
        store = config.home() / "onigiri.db"
        try:
            conn = db.connect(store, read_only=True)
            try:
                db.validate_schema_version(conn)
            finally:
                conn.close()
        except Exception as exc:  # RuntimeError (schema) or sqlite3.Error (gone)
            self._stop_resources()
            self.window.load_html(error_page(exc, store), base_uri=LOCAL_BASE)

    def shutdown(self) -> None:
        """Stop owned agents before their server. Safe to call repeatedly."""
        self._quitting = True
        self._stop_resources()

    def _stop_resources(self) -> None:
        with self._lifecycle:
            try:
                if self.agent_sessions is not None:
                    self.agent_sessions.shutdown()
                    self.agent_sessions = None
            finally:
                self._stop_server()

    def _stop_server(self) -> None:
        if self.server is not None:
            self.server.stop()
            self.server = None
