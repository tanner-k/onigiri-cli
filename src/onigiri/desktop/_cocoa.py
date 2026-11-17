"""macOS hooks pywebview 6.2 does not expose: Dock reopen, quit, navigation,
and a website-data clear that reports when it is done.

pywebview's app delegate quits when its last window closes and never handles
a Dock click, and its navigation delegate lets any page load. This subclasses
both private delegate classes and installs the subclasses where pywebview
looks them up when it creates the window — ``_shared_app_delegate`` and the
``BrowserView.BrowserDelegate`` class attribute. No fork, and none of
pywebview's methods are patched; allowed navigations still run its own
policy code. ``BrowserView.WebKitHost`` is deliberately left alone: its
methods call ``super(BrowserView.WebKitHost, self)``, which a swapped
attribute would turn into infinite recursion. Private API, verified against
pywebview 6.2.1: if a name moves, importing this module fails and
:func:`onigiri.desktop.main` refuses to load anything in the window.

Importing this module creates the shared ``NSApplication``; only ``main``
imports it, on the main thread, before ``webview.start``.
"""

from __future__ import annotations

import logging
import threading

import AppKit
import Foundation
import objc
import WebKit
from PyObjCTools import AppHelper
from webview.platforms.cocoa import BrowserView

from onigiri.desktop.runtime import Desktop

_desktop: Desktop | None = None
_quit_pending = False
_reload_pending = False
log = logging.getLogger(__name__)

CLEAR_TIMEOUT = 10.0


def clear_website_data(store=None, timeout: float = CLEAR_TIMEOUT) -> None:  # type: ignore[no-untyped-def]
    """Remove all cookies and site storage, returning only once WebKit is done.

    The same clear pywebview's private mode issues, on the same default
    store, but awaited: the session cookie is set only after this returns.
    Call from a worker thread; WebKit runs it on the main thread.

    Raises:
        RuntimeError: WebKit did not report completion within ``timeout``.
    """
    done = threading.Event()

    def clear() -> None:
        target = store if store is not None else WebKit.WKWebsiteDataStore.defaultDataStore()
        target.removeDataOfTypes_modifiedSince_completionHandler_(
            WebKit.WKWebsiteDataStore.allWebsiteDataTypes(),
            Foundation.NSDate.dateWithTimeIntervalSince1970_(0),
            done.set,
        )

    AppHelper.callAfter(clear)
    if not done.wait(timeout):
        raise RuntimeError(f"WebKit did not finish clearing website data within {timeout:g}s")


def _url(action) -> str:  # type: ignore[no-untyped-def]
    """A navigation action's URL; "" — nothing to fetch — when WebKit gives none."""
    url = action.request().URL()
    return "" if url is None else str(url.absoluteString())


def _clicked(action) -> bool:  # type: ignore[no-untyped-def]
    return action.navigationType() == WebKit.WKNavigationTypeLinkActivated


def _native_view(desktop: Desktop):  # type: ignore[no-untyped-def]
    return next((instance.webview for instance in BrowserView.instances.values()
                 if instance.pywebview_window is desktop.window), None)


def _request_editor_leave(view, reason, complete) -> None:  # type: ignore[no-untyped-def]
    """Await the page's draft dialog on WebKit's event loop, never a blocking bridge."""
    def resolved(result, error):  # type: ignore[no-untyped-def]
        if error is not None:
            log.warning("could not resolve editor before %s: %s", reason, error)
        complete(error is None and result is True)

    try:
        view.callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_(
            "return window.OnigiriWorkspace "
            "? await window.OnigiriWorkspace.requestLeave(reason) : true;",
            {"reason": reason}, None, WebKit.WKContentWorld.pageWorld(), resolved,
        )
    except Exception:
        log.exception("could not ask editor before %s", reason)
        complete(False)


def _reload(desktop: Desktop) -> None:
    global _reload_pending
    if _reload_pending or _quit_pending or desktop._quitting:
        return
    view = _native_view(desktop)
    if view is None:
        return
    _reload_pending = True

    def finish(allowed: bool) -> None:
        global _reload_pending
        _reload_pending = False
        if allowed and not desktop._quitting:
            view.evaluateJavaScript_completionHandler_("window.location.reload()", lambda *_: None)

    _request_editor_leave(view, "reload", finish)


class OnigiriBrowserDelegate(BrowserView.BrowserDelegate):  # type: ignore[misc]
    def webView_decidePolicyForNavigationAction_decisionHandler_(  # type: ignore[no-untyped-def]
        self, webview, action, handler
    ):
        # Document and frame navigations only, decided before they are
        # requested: refuse any page that is not the app. Subresources (an
        # <img> or stylesheet, even inside the note preview's srcdoc frame)
        # never reach this hook; web.app.DESKTOP_CSP keeps those local.
        if _desktop is None or not _desktop.admit_navigation(
            _url(action), user_click=_clicked(action)
        ):
            handler(WebKit.WKNavigationActionPolicyCancel)
            return
        objc.super(
            OnigiriBrowserDelegate, self
        ).webView_decidePolicyForNavigationAction_decisionHandler_(webview, action, handler)

    def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(  # type: ignore[no-untyped-def]
        self, webview, config, action, features
    ):
        # target=_blank or window.open: never a second web view. pywebview's
        # version hands any clicked URL, file: included, to the browser.
        if _desktop is not None and _clicked(action):
            _desktop.on_new_window(_url(action))
        return None


class OnigiriAppDelegate(BrowserView.AppDelegate):  # type: ignore[misc]
    def applicationShouldTerminate_(self, app):  # type: ignore[no-untyped-def]
        # Cmd+Q, Dock › Quit, logout: closing must not turn into hiding.
        global _quit_pending
        if _quit_pending:
            return AppKit.NSTerminateLater
        if _reload_pending:
            return AppKit.NSTerminateCancel
        desktop = _desktop
        view = _native_view(desktop) if desktop is not None else None
        if view is not None and not desktop._quitting:
            _quit_pending = True

            def finish(allowed: bool) -> None:
                global _quit_pending
                approved = False
                try:
                    if allowed and desktop.will_quit():
                        approved = objc.super(OnigiriAppDelegate, self).applicationShouldTerminate_(app) == AppKit.NSTerminateNow
                        if not approved:
                            desktop._quitting = False
                except Exception:
                    desktop._quitting = False
                    log.exception("native quit confirmation failed")
                finally:
                    _quit_pending = False
                    app.replyToApplicationShouldTerminate_(approved)

            _request_editor_leave(view, "quit", finish)
            return AppKit.NSTerminateLater
        if _desktop is not None and not _desktop.will_quit():
            return AppKit.NSTerminateCancel
        return objc.super(OnigiriAppDelegate, self).applicationShouldTerminate_(app)

    @objc.typedSelector(b"Z@:@Z")
    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):  # type: ignore[no-untyped-def]
        if _desktop is not None:
            _desktop.show()
        return False

    @objc.typedSelector(b"v@:@")
    def applicationWillTerminate_(self, notification):  # type: ignore[no-untyped-def]
        # NSApp exits the process after this; webview.start() never returns.
        if _desktop is not None:
            _desktop.shutdown()


def install(desktop: Desktop) -> bool:
    """Make pywebview build Onigiri's delegates for ``desktop``'s window."""
    global _desktop, _quit_pending, _reload_pending
    _desktop = desktop
    _quit_pending = _reload_pending = False
    BrowserView._shared_app_delegate = OnigiriAppDelegate.alloc().init()
    BrowserView.BrowserDelegate = OnigiriBrowserDelegate
    desktop.before_sign_in = clear_website_data
    desktop.request_reload = lambda: AppHelper.callAfter(_reload, desktop)
    # pywebview's public dialog posts to the main thread, then waits for it.
    desktop.confirm_quit = lambda title, message: BrowserView.display_confirmation_dialog(
        "Stop and Quit", "Cancel", message
    )
    return True
