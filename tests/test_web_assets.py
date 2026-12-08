"""The app must work offline, so every asset it references is committed."""

from __future__ import annotations

from pathlib import Path
import re

import pytest
from fastapi.testclient import TestClient

from onigiri import db
from onigiri.web.app import create_app

VENDOR = Path(__file__).parent.parent / "src" / "onigiri" / "web" / "static" / "vendor"
STATIC = VENDOR.parent

REQUIRED = (
    "sortable.min.js",
    "marked.min.js",
    "vega.min.js",
    "vega-lite.min.js",
    "vega-embed.min.js",
)


@pytest.mark.parametrize("name", REQUIRED)
def test_the_vendored_file_is_present_and_not_a_stub(name: str) -> None:
    path = VENDOR / name
    assert path.is_file(), f"{name} is not vendored"
    assert path.stat().st_size > 2000, f"{name} looks like an error page"


@pytest.mark.parametrize("name", REQUIRED)
def test_every_vendored_file_is_recorded_in_licenses(name: str) -> None:
    # Onigiri is MIT. Vega is BSD-3 and requires its notice retained.
    assert name in (VENDOR / "LICENSES").read_text(encoding="utf-8")


def test_no_vendored_file_phones_home() -> None:
    # Plotly was disqualified for hard-fetching a CDN at render time. Nothing
    # here may reintroduce that.
    for name in REQUIRED:
        text = (VENDOR / name).read_text(encoding="utf-8", errors="ignore")
        assert "cdn.plot.ly" not in text


def test_goal_editor_posts_to_its_api_and_uses_shared_save_errors() -> None:
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    goal_handler = script.split("// The goal editor", maxsplit=1)[1].split("// Item drafts", maxsplit=1)[0]
    assert 'querySelector(".goal-editor")' in script
    assert "/api/goals/${encodeURIComponent(form.dataset.slug)}" in script
    assert "Could not reach the server; the goal was not saved." in script
    assert "Save failed (${response.status})." in script
    assert "async function save" in script
    assert "await save(" in goal_handler
    assert "fetch(" not in goal_handler


def test_goal_styles_preserve_link_focus_and_narrow_layout_contracts() -> None:
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert "main a" in css and "color: var(--accent);" in css
    assert ":focus-visible" in css
    assert ".goal-editor" in css and "grid-template-columns: repeat(2, minmax(0, 1fr));" in css
    assert ".goal-field-body" in css and "grid-column: span 2;" in css
    assert ".table-scroll" in css and "overflow-x: auto;" in css
    assert "@media (max-width: 760px)" in css
    narrow_rules = css.split("@media (max-width: 760px)", maxsplit=1)[1]
    assert ".goal-editor {\n    grid-template-columns: minmax(0, 1fr);" in narrow_rules
    assert ".goal-field-body {\n    grid-column: auto;" in narrow_rules


def test_light_paper_theme_keeps_distinct_kind_inks_and_accessible_fallbacks() -> None:
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert "color-scheme: light;" in css
    assert "prefers-color-scheme: dark" not in css
    assert "prefers-reduced-motion: reduce" in css
    assert "--bg: #f3f7f0;" in css
    assert "--accent: #5a7836;" in css
    inks = re.findall(r"--kind-(?:project|epic|story|task): (#[0-9a-f]+);", css)
    assert len(inks) == len(set(inks)) == 4
    assert "@import" not in css and "https://" not in css

    assert ".kind,\n.kind-badge {\n  --kind-color: var(--border);" in css
    for name in ("project", "epic", "story", "task"):
        assert f".kind-{name} {{\n  --kind-color: var(--kind-{name});\n}}" in css
    assert ".kind-badge {\n  border: 1px solid var(--kind-color);" in css


@pytest.mark.parametrize("route,label", [
    ("/", "Today"), ("/hierarchy", "Projects"), ("/table", "Table"),
    ("/board", "Board"), ("/notes", "Notes"), ("/goals", "Goals"), ("/charts", "Charts"),
])
def test_shell_identifies_the_current_destination_and_keeps_keyboard_entry(
    tmp_path: Path, route: str, label: str,
) -> None:
    conn = db.connect(tmp_path / "onigiri.db")
    db.init_schema(conn)
    conn.close()
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        response = client.get(route)
    assert response.status_code == 200
    body = response.text
    active_links = re.findall(r'<a[^>]+aria-current="page"[^>]*>(.*?)</a>', body, re.S)
    assert len(active_links) == 1
    assert label in active_links[0]
    assert 'href="#workspace-main"' in body
    assert '<main id="workspace-main" tabindex="-1">' in body
    assert 'src="/static/pocket-friend.png' in body
    assert 'class="brand-name">Onigiri</span>' in body
    assert 'class="filter-apply">Apply projects</button>' in body
    assert 'class="filter-apply">Apply history filter</button>' in body


def test_workspace_keeps_draft_terminal_and_inspection_contracts() -> None:
    base = (STATIC.parent / "templates" / "base.html").read_text()
    css = (STATIC / "workspace.css").read_text()
    for control in ("workspace-sidebar-toggle", "workspace-pane-toggle", "workspace-sidebar", "workspace-main"):
        assert f'id="{control}"' in base
    assert 'data-inspect="{{ project.key }}"' in base
    assert '"workspace.html"' in base
    assert '/static/sessions.js' in base and '/static/workspace.js' in base
    assert '/items/new' in base and '/sessions' in base
    assert 'prefers-color-scheme: dark' not in css
    assert '--workspace-pane-width:440px' in css
    assert '.workspace-pane-expanded' in css
    assert '#workspace-terminal' in css


def test_logo_is_a_small_versioned_web_copy() -> None:
    base = (STATIC.parent / "templates" / "base.html").read_text()
    assert (STATIC / "pocket-friend.png").stat().st_size < 100_000
    assert base.count("/static/pocket-friend.png?v=") == 2
    # The full artwork stays out of the web package; only the app icon needs it.
    assert (STATIC.parents[3] / "packaging" / "macos" / "pocket-friend.png").exists()
