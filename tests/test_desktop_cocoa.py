"""The real pyobjc delegates in ``onigiri.desktop._cocoa``, with no window.

Each scenario runs in a subprocess: importing pywebview's Cocoa backend
creates the shared ``NSApplication``, which must not happen in the pytest
process. The delegate methods are sent real Objective-C messages; only the
``WKWebView`` and ``WKNavigationAction`` arguments are Python stand-ins.
Skipped where pywebview's macOS backend is not installed (Linux CI).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or find_spec("AppKit") is None or find_spec("webview") is None,
    reason="needs macOS with pywebview installed",
)

HARNESS = r"""
import json, sys, types
import WebKit
from webview.platforms.cocoa import BrowserView
from onigiri.desktop import _cocoa, runtime

ORIGIN = "http://127.0.0.1:50123"
opened, loaded = [], []
runtime.webbrowser.open = opened.append
desktop = runtime.Desktop(types.SimpleNamespace(load_url=loaded.append))
desktop.server = types.SimpleNamespace(url=ORIGIN)
assert _cocoa.install(desktop)


class URL:
    def __init__(self, text): self.text = text
    def absoluteString(self): return self.text
    def __str__(self): return self.text


class Request:
    def __init__(self, text): self.url = URL(text)
    def URL(self): return self.url
    def allHTTPHeaderFields(self): return {}
    def HTTPMethod(self): return "GET"


class Action:
    def __init__(self, text, kind):
        self.request_ = Request(text)
        self.kind = kind
    def request(self): return self.request_
    def navigationType(self): return self.kind
    def shouldPerformDownload(self): return False


webview = types.SimpleNamespace()
# pywebview's own policy (the allow path) looks its window up by WKWebView.
BrowserView.instances["harness"] = types.SimpleNamespace(
    webview=webview,
    pywebview_window=types.SimpleNamespace(events=types.SimpleNamespace(request_sent=[])),
)
delegate = BrowserView.BrowserDelegate.alloc().init()
CLICK, OTHER = WebKit.WKNavigationTypeLinkActivated, WebKit.WKNavigationTypeOther


def decide(url, kind=CLICK):
    verdicts = []
    delegate.webView_decidePolicyForNavigationAction_decisionHandler_(
        webview, Action(url, kind), verdicts.append)
    return verdicts


result = {
    "delegate_is_ours": isinstance(delegate, _cocoa.OnigiriBrowserDelegate),
    "app_delegate_is_ours": isinstance(BrowserView._shared_app_delegate,
                                       _cocoa.OnigiriAppDelegate),
    "allow": WebKit.WKNavigationActionPolicyAllow,
    "cancel": WebKit.WKNavigationActionPolicyCancel,
    "own": decide(ORIGIN + "/board"),
    "srcdoc": decide("about:srcdoc", OTHER),
    "html_string": decide("", OTHER),
    "default_file_base": decide("file:///Applications/Onigiri.app/Contents/", OTHER),
    "https_click": decide("https://example.com/docs"),
    "https_script": decide("https://example.com/x", OTHER),
    "file": decide("file:///etc/passwd"),
    "other_local": decide("http://127.0.0.1:8766/"),
    "new_window": delegate.webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(
        webview, None, Action(ORIGIN + "/item/AUTH-1", CLICK), None),
}
delegate.webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(
    webview, None, Action("file:///etc/passwd", CLICK), None)
result["opened"] = opened
result["loaded"] = loaded
result["sign_in_waits_for_clear"] = desktop.before_sign_in is _cocoa.clear_website_data
# Swapping WebKitHost would recurse: its methods call super(BrowserView.WebKitHost, self).
result["webkit_host_untouched"] = BrowserView.WebKitHost.__name__ == "WebKitHost"

# --- clear_website_data, on a throwaway in-memory store ----------------------
import threading, time
import Foundation


def spin(done, seconds=10):
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        Foundation.NSRunLoop.currentRunLoop().runUntilDate_(
            Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.05))
    return done()


store = WebKit.WKWebsiteDataStore.nonPersistentDataStore()
jar = store.httpCookieStore()


def cookie_count():
    got = []
    jar.getAllCookies_(lambda cookies: got.append(len(cookies)))
    assert spin(lambda: got)
    return got[0]


stored = threading.Event()
jar.setCookie_completionHandler_(Foundation.NSHTTPCookie.cookieWithProperties_({
    Foundation.NSHTTPCookieName: "onigiri_desktop", Foundation.NSHTTPCookieValue: "stale",
    Foundation.NSHTTPCookieDomain: "127.0.0.1", Foundation.NSHTTPCookiePath: "/",
}), stored.set)
assert spin(stored.is_set)
result["cookies_before_clear"] = cookie_count()


def attempt(timeout, errors):
    try:
        _cocoa.clear_website_data(store, timeout=timeout)
    except Exception as exc:
        errors.append(str(exc))


# Main thread blocked, not running its loop: WebKit cannot report completion,
# so the clear must time out rather than return early.
blocked = []
worker = threading.Thread(target=attempt, args=(0.3, blocked))
worker.start()
worker.join()
result["clear_without_completion"] = blocked

cleared = []
worker = threading.Thread(target=attempt, args=(10, cleared))
worker.start()
spin(lambda: not worker.is_alive())
result["clear_errors"] = cleared
result["cookies_after_clear"] = cookie_count()
print(json.dumps(result))
"""


@pytest.fixture(scope="module")
def outcome(tmp_path_factory: pytest.TempPathFactory) -> dict[str, object]:
    home: Path = tmp_path_factory.mktemp("cocoa-home")
    proc = subprocess.run(
        [sys.executable, "-c", HARNESS],
        env={**os.environ, "ONIGIRI_HOME": str(home)},
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_pywebview_builds_onigiris_delegates(outcome: dict[str, object]) -> None:
    assert outcome["delegate_is_ours"]
    assert outcome["app_delegate_is_ours"]


def test_the_apps_own_origin_and_srcdoc_are_allowed(outcome: dict[str, object]) -> None:
    assert outcome["own"] == [outcome["allow"]]
    assert outcome["srcdoc"] == [outcome["allow"]]
    assert outcome["html_string"] == [outcome["allow"]]


def test_everything_else_is_cancelled_before_it_loads(outcome: dict[str, object]) -> None:
    for case in ("https_click", "https_script", "file", "other_local", "default_file_base"):
        assert outcome[case] == [outcome["cancel"]], case


def test_only_a_clicked_https_link_reaches_the_browser(outcome: dict[str, object]) -> None:
    assert outcome["opened"] == ["https://example.com/docs"]


def test_a_new_window_link_loads_in_place_and_never_opens_a_window(
    outcome: dict[str, object],
) -> None:
    assert outcome["new_window"] is None
    assert outcome["loaded"] == ["http://127.0.0.1:50123/item/AUTH-1"]


def test_sign_in_waits_for_webkit_to_finish_clearing(outcome: dict[str, object]) -> None:
    assert outcome["sign_in_waits_for_clear"]
    assert outcome["webkit_host_untouched"]


def test_clear_website_data_removes_cookies_before_it_returns(
    outcome: dict[str, object],
) -> None:
    assert outcome["cookies_before_clear"] == 1
    assert outcome["clear_errors"] == []
    assert outcome["cookies_after_clear"] == 0


def test_clear_website_data_times_out_instead_of_assuming(outcome: dict[str, object]) -> None:
    (error,) = outcome["clear_without_completion"]
    assert "did not finish clearing" in error
