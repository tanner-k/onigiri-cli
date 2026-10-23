"""The desktop runtime against a fake window; the server underneath is real.

``FakeWindow`` stands in for the pywebview window, the one native boundary.
Every store is the conftest ``ONIGIRI_HOME`` temp directory.
"""

from __future__ import annotations

import http.client
import socket
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from onigiri import config, db
from onigiri.desktop import runtime
from onigiri.desktop.server import ManagedServer, ServerError


class FakeWindow:
    def __init__(self, *, confirm: bool = True) -> None:
        self.confirm = confirm
        self.prompts: list[str] = []
        self.urls: list[str] = []
        self.pages: list[str] = []
        self.bases: list[str | None] = []
        self.scripts: list[str] = []
        self.destroyed = False
        self.hidden = 0
        self.shown = 0

    def create_confirmation_dialog(self, title: str, message: str) -> bool:
        self.prompts.append(f"{title}\n{message}")
        return self.confirm

    def load_url(self, url: str) -> None:
        self.urls.append(url)

    def load_html(self, content: str, base_uri: str | None = None) -> None:
        self.pages.append(content)
        self.bases.append(base_uri)

    def evaluate_js(self, script: str) -> None:
        self.scripts.append(script)

    def destroy(self) -> None:
        self.destroyed = True

    def hide(self) -> None:
        self.hidden += 1

    def show(self) -> None:
        self.shown += 1


@pytest.fixture()
def window() -> FakeWindow:
    return FakeWindow()


@pytest.fixture()
def desktop(window: FakeWindow) -> Iterator[runtime.Desktop]:
    app = runtime.Desktop(window)
    try:
        yield app
    finally:
        app.shutdown()


def _store() -> Path:
    return config.home() / "onigiri.db"


def _make_store(version: int | None = None) -> None:
    conn = db.connect(config.db_path())
    db.init_schema(conn)
    if version is not None:
        conn.execute(f"PRAGMA user_version = {version}")
    conn.close()


def _status(url: str) -> int:
    parts = urlsplit(url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    conn.request("GET", f"{parts.path}?{parts.query}", headers={"Host": parts.netloc})
    status = conn.getresponse().status
    conn.close()
    return status


# --- First launch: the store ------------------------------------------------


def test_a_missing_store_asks_before_creating_one(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    window.confirm = False
    desktop.boot()

    assert len(window.prompts) == 1
    assert str(_store()) in window.prompts[0]
    assert not _store().exists()
    assert window.destroyed
    assert desktop.server is None


def test_accepting_the_prompt_creates_the_store_and_opens_the_app(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    desktop.boot()

    conn = sqlite3.connect(_store())
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.close()
    assert desktop.server is not None and desktop.server.running
    (url,) = window.urls
    assert url.startswith(desktop.server.url + "/_desktop/bootstrap?nonce=")
    assert _status(url) == 303  # a live one-use sign-in link


def test_an_existing_store_opens_without_asking(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    _make_store()
    desktop.boot()
    assert window.prompts == []
    assert len(window.urls) == 1


# --- Startup failures show a page, never a blank window ---------------------


def test_a_store_newer_than_this_app_shows_an_error_page(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    _make_store(version=db.SCHEMA_VERSION + 1)
    desktop.boot()

    assert window.urls == []
    (page,) = window.pages
    assert "newer" in page
    assert str(_store()) in page
    assert desktop.server is None


def test_a_server_that_will_not_start_shows_an_error_page(
    desktop: runtime.Desktop, window: FakeWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_store()

    def fail(self: ManagedServer, timeout: float) -> None:
        raise ServerError("the Onigiri server did not start within 10s")

    monkeypatch.setattr(ManagedServer, "wait_ready", fail)
    desktop.boot()

    assert window.urls == []
    assert "did not start" in window.pages[0]
    assert desktop.server is None


def test_the_error_page_escapes_what_it_shows() -> None:
    page = runtime.error_page(RuntimeError("<script>x</script>"), Path("/a/<b>/onigiri.db"))
    assert "<script>x" not in page
    assert "&lt;script&gt;" in page
    assert "/a/&lt;b&gt;/onigiri.db" in page


def test_reload_after_a_failure_retries_startup(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    _make_store(version=db.SCHEMA_VERSION + 1)
    desktop.boot()
    assert window.urls == []

    _store().unlink()
    _make_store()
    desktop.reload().join(10)

    assert len(window.urls) == 1
    assert desktop.server is not None and desktop.server.running


def test_reload_when_running_reloads_the_page(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    _make_store()
    desktop.boot()
    assert desktop.reload() is None
    assert window.scripts == ["window.location.reload()"]


# --- Navigation stays on the app's own origin --------------------------------

ORIGIN = "http://127.0.0.1:50123"


@pytest.mark.parametrize(("url", "action"), [
    (f"{ORIGIN}/", "allow"),
    (f"{ORIGIN}/table?project=AUTH#x", "allow"),
    ("about:blank", "allow"),
    ("https://example.com/docs", "external"),
    ("http://example.com/", "block"),
    ("http://127.0.0.1:8766/", "block"),          # another local server
    ("file:///etc/passwd", "block"),
    ("javascript:alert(1)", "block"),
    ("onigiri-evil://x", "block"),
])
def test_navigation_policy(url: str, action: str) -> None:
    assert runtime.navigation(url, ORIGIN) == action


# --- Close hides, quit stops only the owned server ---------------------------


def test_closing_hides_the_window_when_the_app_can_be_reopened(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    desktop.hide_on_close = True
    assert desktop.on_closing() is False
    assert window.hidden == 1


def test_closing_quits_when_reopen_is_unavailable(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    # Without the Dock-reopen hook a hidden window could never come back.
    assert desktop.on_closing() is None
    assert window.hidden == 0


def test_quitting_is_never_turned_into_a_hide(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    desktop.hide_on_close = True
    desktop.will_quit()
    assert desktop.on_closing() is None
    assert window.hidden == 0


def test_shutdown_stops_the_owned_server_and_is_idempotent(
    desktop: runtime.Desktop,
) -> None:
    _make_store()
    desktop.boot()
    port = desktop.server.port
    desktop.shutdown()
    desktop.shutdown()
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", port), timeout=2)


def test_show_brings_the_window_back(desktop: runtime.Desktop, window: FakeWindow) -> None:
    desktop.show()
    assert window.shown == 1


def test_reactivating_the_window_rechecks_the_store(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    _make_store()
    desktop.boot()
    raw = sqlite3.connect(_store())
    raw.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
    raw.commit()
    raw.close()

    desktop.show()

    assert window.shown == 1
    assert "newer" in window.pages[-1]
    assert desktop.server is None  # so Navigate › Reload re-runs the full startup check


# --- Pre-navigation policy (called by the native WKNavigationDelegate) -------


def test_srcdoc_frames_are_allowed_and_nothing_but_about_before_startup() -> None:
    # The note preview is a sandboxed srcdoc iframe; before the server is up
    # the window shows local HTML only, so there is no origin to allow.
    assert runtime.navigation("about:srcdoc", ORIGIN) == "allow"
    assert runtime.navigation("about:blank", None) == "allow"
    assert runtime.navigation(f"{ORIGIN}/", None) == "block"
    assert runtime.navigation("https://example.com/", None) == "external"


@pytest.fixture()
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    urls: list[str] = []
    monkeypatch.setattr(runtime.webbrowser, "open", lambda url: urls.append(url))
    return urls


def test_admit_navigation_allows_only_the_running_apps_origin(
    desktop: runtime.Desktop, opened: list[str]
) -> None:
    assert desktop.admit_navigation("about:blank", user_click=False)
    assert not desktop.admit_navigation("http://127.0.0.1:50123/", user_click=False)
    _make_store()
    desktop.boot()
    assert desktop.admit_navigation(desktop.server.url + "/board?x=1", user_click=True)
    assert not desktop.admit_navigation("http://127.0.0.1:8766/", user_click=True)
    assert opened == []


def test_a_clicked_https_link_opens_in_the_browser_and_is_cancelled(
    desktop: runtime.Desktop, opened: list[str]
) -> None:
    assert not desktop.admit_navigation("https://example.com/docs", user_click=True)
    assert opened == ["https://example.com/docs"]


def test_an_unclicked_https_navigation_is_cancelled_without_opening_anything(
    desktop: runtime.Desktop, opened: list[str]
) -> None:
    # A script redirect or form post must not spawn browser tabs on its own.
    assert not desktop.admit_navigation("https://example.com/", user_click=False)
    assert opened == []


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "javascript:alert(1)", "data:text/html,x",
    "blob:http://127.0.0.1/x", "mailto:a@b.c", "onigiri-evil://x",
])
def test_other_schemes_are_cancelled_and_never_opened(
    desktop: runtime.Desktop, opened: list[str], url: str
) -> None:
    assert not desktop.admit_navigation(url, user_click=True)
    assert opened == []


def test_a_new_window_request_stays_in_the_app_or_goes_to_the_browser(
    desktop: runtime.Desktop, window: FakeWindow, opened: list[str]
) -> None:
    _make_store()
    desktop.boot()
    before = len(window.urls)

    desktop.on_new_window(desktop.server.url + "/item/AUTH-1")
    assert window.urls[before:] == [desktop.server.url + "/item/AUTH-1"]

    desktop.on_new_window("https://example.com/")
    desktop.on_new_window("file:///etc/passwd")
    desktop.on_new_window("")             # window.open() with no URL
    desktop.on_new_window("about:blank")
    assert opened == ["https://example.com/"]
    assert len(window.urls) == before + 1


def test_local_pages_load_on_an_about_blank_base(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    # pywebview's default base is a file:// URL, which WebKit reports as the
    # navigation URL — and the pre-navigation policy refuses file:.
    _make_store(version=db.SCHEMA_VERSION + 1)
    desktop.boot()
    assert window.bases == ["about:blank"]
    assert runtime.navigation("about:blank", None) == "allow"


def test_an_html_string_with_an_empty_base_is_a_local_document() -> None:
    # The window's initial html= page is loaded with base "", which NSURL
    # keeps as an empty URL: nothing remote to fetch.
    assert runtime.navigation("", None) == "allow"
    assert runtime.navigation("", ORIGIN) == "allow"


# --- Fail closed, quit cleanly, sign in only after WebKit is cleared ---------


def test_cancelling_the_store_prompt_quits_even_when_close_would_hide(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    window.confirm = False
    desktop.hide_on_close = True
    verdicts: list[bool | None] = []
    # pywebview runs the window's closing handler as the window goes away.
    window.destroy = lambda: verdicts.append(desktop.on_closing())  # type: ignore[method-assign]

    desktop.boot()

    assert verdicts == [None]
    assert window.hidden == 0


def test_a_refused_window_shows_why_and_starts_nothing(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    desktop.refusal = "ImportError: no module named 'webview.platforms.cocoa'"
    desktop.boot()

    assert window.prompts == []          # not even the store prompt
    assert not _store().exists()
    assert desktop.server is None
    assert window.urls == []
    (page,) = window.pages
    assert "webview.platforms.cocoa" in page
    assert "oni serve" in page


def test_website_data_is_cleared_before_anything_can_sign_in(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    events: list[str] = []
    desktop.before_sign_in = lambda: events.append(f"cleared, server={desktop.server}")
    window.load_url = lambda url: events.append("sign-in")  # type: ignore[method-assign]
    _make_store()

    desktop.boot()

    assert events == ["cleared, server=None", "sign-in"]


def test_a_failed_clear_shows_an_error_and_starts_no_server(
    desktop: runtime.Desktop, window: FakeWindow
) -> None:
    def stuck() -> None:
        raise RuntimeError("WebKit did not finish clearing website data within 10s")

    desktop.before_sign_in = stuck
    _make_store()
    desktop.boot()

    assert window.urls == []
    assert "did not finish clearing" in window.pages[0]
    assert desktop.server is None


def test_the_error_page_points_at_the_navigate_menu() -> None:
    page = runtime.error_page(RuntimeError("x"), Path("/s/onigiri.db"))
    assert "Navigate &rsaquo; Reload" in page
