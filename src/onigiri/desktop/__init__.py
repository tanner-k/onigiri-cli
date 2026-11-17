"""Onigiri as a macOS desktop app: the web UI in a native window.

Additive: the CLI and ``oni serve`` never import this package, and nothing
here imports pywebview until :func:`main` runs.
"""

from __future__ import annotations

import logging
import sys

from onigiri import config
from onigiri.desktop.instance import SingleInstance
from onigiri.desktop.runtime import LOADING_PAGE, Desktop

log = logging.getLogger(__name__)

#: Off on purpose, not a weaker setting. pywebview 6.2.1's private mode uses
#: WebKit's default store and clears it with a no-op completion handler, so
#: the clear can land after the session cookie is set. ``_cocoa`` runs the
#: same clear of the same store and boot waits for it before signing in.
PRIVATE_MODE = False


def _install_native(desktop: Desktop) -> str | None:
    """Install the macOS hooks. Returns why they could not be, or None."""
    try:
        from onigiri.desktop import _cocoa

        _cocoa.install(desktop)
    except Exception as exc:  # not macOS, or pywebview's private API moved
        log.error("native window hooks unavailable: %s", exc)
        return f"Onigiri's window safety hooks could not load ({type(exc).__name__}: {exc})."
    return None


def main() -> int:
    """Run the desktop app. Returns the process exit code."""
    logging.basicConfig(level=logging.WARNING)
    instance = SingleInstance(config.home())
    if not instance.acquire():
        if instance.notify():
            return 0
        print("Onigiri is already running for this store.", file=sys.stderr)
        return 1
    try:
        try:
            import webview
            from webview.menu import Menu, MenuAction
        except ImportError:
            print("The Onigiri desktop app needs pywebview: "
                  "pip install 'onigiri-cli[desktop]'", file=sys.stderr)
            return 2
        webview.settings["ALLOW_FILE_URLS"] = False
        window = webview.create_window(
            "Onigiri", html=LOADING_PAGE, width=1280, height=860, min_size=(900, 600)
        )
        desktop = Desktop(window)
        # Fail closed: without the pre-navigation hook nothing may load.
        desktop.refusal = _install_native(desktop)
        desktop.hide_on_close = desktop.refusal is None
        window.events.closing += desktop.on_closing
        instance.listen(desktop.show)
        try:
            webview.start(
                desktop.boot,
                private_mode=PRIVATE_MODE,
                # pywebview supplies View; a second View menu would duplicate it.
                menu=[Menu("Navigate", [MenuAction("Reload", desktop.reload)])],
            )
        finally:
            desktop.shutdown()
    finally:
        instance.release()
    return 0
