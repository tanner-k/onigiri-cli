"""The desktop pages in a real WKWebView: nothing from another origin loads.

The navigation delegate only sees document navigations; images and
stylesheets inside the note preview's sandboxed ``srcdoc`` frame are plain
subresource fetches. This loads the real note editor and charts pages from
the desktop server and counts what a second loopback origin receives.

Runs in a subprocess (it creates an ``NSApplication``) with an in-memory
WebKit store and a temporary ``ONIGIRI_HOME``. macOS + pyobjc WebKit only.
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
    sys.platform != "darwin" or find_spec("WebKit") is None,
    reason="needs macOS with pyobjc's WebKit bindings",
)

HARNESS = r"""
import http.server, json, threading, time
import AppKit, Foundation, WebKit
from onigiri import config, db, docs
from onigiri.desktop.server import ManagedServer
from onigiri.web.app import DesktopSession, create_app

AppKit.NSApplication.sharedApplication()

foreign_hits = []


class Foreign(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        foreign_hits.append(self.path)
        kind = "text/css" if self.path.endswith(".css") else "image/svg+xml"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(b"" if kind == "text/css" else
                         b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>')

    def log_message(self, *args):
        pass


foreign = http.server.HTTPServer(("127.0.0.1", 0), Foreign)
threading.Thread(target=foreign.serve_forever, daemon=True).start()
other = f"http://127.0.0.1:{foreign.server_port}"

conn = db.connect(config.db_path())
db.init_schema(conn)
note = docs.create_note(conn, title="Probe", body=(
    "# Preview heading\n\n"
    f"![remote]({other}/markdown-image.svg)\n\n"
    f'<img src="{other}/raw-image.svg">\n\n'
    f'<link rel="stylesheet" href="{other}/linked.css">\n\n'
    f'<style>@import url("{other}/imported.css");</style>\n\n'
    f'<div style="background:url({other}/css-background.svg)">bg</div>\n'
))
conn.close()


class Recorder:
    def __init__(self, app):
        self.app, self.paths = app, []

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            self.paths.append(scope["path"])
        await self.app(scope, receive, send)


session = DesktopSession()
own = Recorder(create_app(desktop=session))
server = ManagedServer(own)
server.start()
server.wait_ready(10)

configuration = WebKit.WKWebViewConfiguration.alloc().init()
configuration.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
view = WebKit.WKWebView.alloc().initWithFrame_configuration_(
    AppKit.NSMakeRect(0, 0, 1000, 800), configuration)


def spin(done, seconds=10):
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        Foundation.NSRunLoop.currentRunLoop().runUntilDate_(
            Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.02))
    return done()


def js(script):
    box = []
    view.evaluateJavaScript_completionHandler_(script, lambda value, error: box.append((value, error)))
    assert spin(lambda: box), script
    value, error = box[0]
    if error is not None:
        raise RuntimeError(f"{script}: {error}")
    return value


def open_page(path):
    url = Foundation.NSURL.URLWithString_(server.url + path)
    view.loadRequest_(Foundation.NSURLRequest.requestWithURL_(url))
    target = path.partition("?")[0]
    assert spin(lambda: js("location.pathname + ':' + document.readyState")
                == f"{target if target != session.BOOTSTRAP_PATH else '/'}:complete")
    spin(lambda: False, 1.0)  # let late subresources (frames, charts) settle


open_page(session.bootstrap_path())
open_page(f"/notes/{note.slug}")
result = {
    "signed_in": "Probe" in js("document.body.innerText"),
    "app_css_applied": js(
        "[...document.styleSheets].some(s => (s.href || '').includes('/static/app.css')"
        " && s.cssRules.length > 0)"),
    "preview_rendered": js(
        "document.getElementById('note-preview').srcdoc.includes('<h1')"),
}
# Re-render the preview with a load listener attached, so we know the
# sandboxed frame's document actually loaded under the policy.
js("window.__previewLoaded = false;"
   "document.getElementById('note-preview').addEventListener('load',"
   " () => { window.__previewLoaded = true; });"
   "document.getElementById('note-body').dispatchEvent(new Event('input')); true")
result["preview_frame_loaded"] = spin(lambda: js("window.__previewLoaded"), 5)
spin(lambda: False, 1.0)

open_page("/charts")
result["charts_rendered"] = spin(
    lambda: js("document.querySelectorAll('.vega-embed canvas, .vega-embed svg').length > 0"), 5)
result["local_assets"] = sorted({p for p in own.paths if p.startswith("/static/")})
result["foreign_hits"] = foreign_hits
server.stop()
foreign.shutdown()
print(json.dumps(result))
"""


@pytest.fixture(scope="module")
def outcome(tmp_path_factory: pytest.TempPathFactory) -> dict[str, object]:
    home: Path = tmp_path_factory.mktemp("webkit-home")
    proc = subprocess.run(
        [sys.executable, "-c", HARNESS],
        env={**os.environ, "ONIGIRI_HOME": str(home)},
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_no_other_origin_image_or_style_loads(outcome: dict[str, object]) -> None:
    assert outcome["foreign_hits"] == []


def test_the_window_signs_in_and_loads_its_own_assets(outcome: dict[str, object]) -> None:
    assert outcome["signed_in"]
    assert outcome["app_css_applied"]
    assert "/static/app.js" in outcome["local_assets"]
    assert "/static/vendor/marked.min.js" in outcome["local_assets"]


def test_the_note_preview_still_renders(outcome: dict[str, object]) -> None:
    assert outcome["preview_rendered"]
    assert outcome["preview_frame_loaded"]


def test_charts_still_render(outcome: dict[str, object]) -> None:
    assert outcome["charts_rendered"]
