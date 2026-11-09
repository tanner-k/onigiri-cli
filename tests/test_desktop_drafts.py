"""Exercise asynchronous native quit/reload using the real PyObjC delegates."""

import json
import os
import subprocess
import sys
from importlib.util import find_spec

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or find_spec("webview") is None,
    reason="requires macOS and pywebview",
)

HARNESS = r'''
import json, types
import AppKit
from webview.platforms.cocoa import BrowserView
from onigiri.desktop import _cocoa, runtime

callbacks, requests, answers, prompts, replies, scripts = [], [], [], [], [], []
class View:
    def callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_(self, code, args, frame, world, callback):
        requests.append(args["reason"])
        callbacks.append(callback)
        assert "requestLeave" in code and "await" in code
    def evaluateJavaScript_completionHandler_(self, code, callback):
        scripts.append(code)
        callback(None, None)
view = View()
window = types.SimpleNamespace()
desktop = runtime.Desktop(window)
desktop.server = types.SimpleNamespace(url="http://127.0.0.1:50001")
desktop.agent_sessions = types.SimpleNamespace(active_count=lambda: 1)
assert _cocoa.install(desktop)
BrowserView.instances.clear()
BrowserView.instances["draft"] = types.SimpleNamespace(webview=view, pywebview_window=window)
BrowserView.should_close = staticmethod(lambda win: True)
BrowserView.display_confirmation_dialog = staticmethod(lambda *args: prompts.append(args) or answers.pop(0))
_cocoa.AppHelper.callAfter = lambda fn, *args: fn(*args)
app = types.SimpleNamespace(replyToApplicationShouldTerminate_=replies.append)
delegate = BrowserView._shared_app_delegate

first = delegate.applicationShouldTerminate_(app)
again = delegate.applicationShouldTerminate_(app)
assert first == again == AppKit.NSTerminateLater
assert requests == ["quit"] and not prompts and not replies
callbacks.pop(0)(False, None)  # Cancel or failed save: never ask to stop agents.
assert replies == [False] and not prompts and not desktop._quitting

delegate.applicationShouldTerminate_(app)
answers.append(False)
callbacks.pop(0)(True, None)  # Draft decision allowed, but cancel agent quit.
assert replies == [False, False] and not desktop._quitting
assert len(prompts) == 1  # No JS to clear the deferred-discard draft was sent.
assert scripts == []

delegate.applicationShouldTerminate_(app)
callbacks.pop(0)(None, "WebKit error")
assert replies[-1] is False and not desktop._quitting

delegate.applicationShouldTerminate_(app)
answers.append(True)
BrowserView.should_close = staticmethod(lambda win: (_ for _ in ()).throw(RuntimeError("close failed")))
callbacks.pop(0)(True, None)
assert replies[-1] is False and not desktop._quitting
BrowserView.should_close = staticmethod(lambda win: True)

desktop.reload()
assert requests[-1] == "reload" and scripts == []
callbacks.pop(0)(False, None)
assert scripts == []
desktop.reload()
callbacks.pop(0)(True, None)
assert scripts == ["window.location.reload()"]

delegate.applicationShouldTerminate_(app)
answers.append(True)
callbacks.pop(0)(True, None)
assert replies[-1] is True and desktop._quitting
assert len(prompts) == 3
print(json.dumps({"requests": requests, "replies": replies, "scripts": scripts}))
'''


def test_native_draft_decisions_are_async_and_cancellation_preserves_app(tmp_path):
    result = subprocess.run(
        [sys.executable, "-c", HARNESS], capture_output=True, text=True,
        env={**os.environ, "ONIGIRI_HOME": str(tmp_path)}, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    outcome = json.loads(result.stdout.strip().splitlines()[-1])
    assert outcome["replies"] == [False, False, False, False, True]
    assert outcome["requests"] == ["quit", "quit", "quit", "quit", "reload", "reload", "quit"]


def test_real_webkit_awaits_the_editor_promise(tmp_path):
    script = r'''
import time
import Foundation, WebKit
from onigiri.desktop import _cocoa

view = WebKit.WKWebView.alloc().initWithFrame_configuration_(
    ((0, 0), (500, 500)), WebKit.WKWebViewConfiguration.alloc().init())
view.loadHTMLString_baseURL_("""<html><script>
window.OnigiriWorkspace = {requestLeave: async reason => {
  await new Promise(resolve => setTimeout(resolve, 10));
  return reason === 'quit';
}};
</script></html>""", Foundation.NSURL.URLWithString_("about:blank"))
def spin(done):
    deadline = time.monotonic() + 10
    while not done() and time.monotonic() < deadline:
        Foundation.NSRunLoop.currentRunLoop().runUntilDate_(
            Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.02))
    assert done(), "WebKit callback did not complete"
spin(lambda: not view.isLoading())
answers = []
_cocoa._request_editor_leave(view, 'quit', answers.append)
assert not answers
spin(lambda: len(answers) == 1)
_cocoa._request_editor_leave(view, 'reload', answers.append)
spin(lambda: len(answers) == 2)
assert answers == [True, False], answers
print('promise bridge passed')
'''
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True,
        env={**os.environ, "ONIGIRI_HOME": str(tmp_path)}, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "promise bridge passed" in result.stdout
