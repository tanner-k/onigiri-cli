"""The app must work offline, so every asset it references is committed."""

from __future__ import annotations

from pathlib import Path

import pytest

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
    assert "@media (max-width: 600px)" in css
    narrow_rules = css.split("@media (max-width: 600px)", maxsplit=1)[1]
    assert "nav {\n    flex-wrap: wrap;" in narrow_rules
    assert ".goal-editor {\n    grid-template-columns: minmax(0, 1fr);" in narrow_rules
    assert ".goal-field-body {\n    grid-column: auto;" in narrow_rules


def test_item_hierarchy_styles_define_theme_tokens_and_fallback() -> None:
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    light, dark = css.split("@media (prefers-color-scheme: dark)", maxsplit=1)

    for name, value in {
        "project": "#2563eb",
        "epic": "#7c3aed",
        "story": "#b45309",
        "task": "#0f766e",
    }.items():
        assert f"--kind-{name}: {value};" in light

    for name, value in {
        "project": "#60a5fa",
        "epic": "#a78bfa",
        "story": "#fbbf24",
        "task": "#2dd4bf",
    }.items():
        assert f"--kind-{name}: {value};" in dark

    assert ".kind,\n.kind-badge {\n  --kind-color: var(--border);" in css
    for name in ("project", "epic", "story", "task"):
        assert f".kind-{name} {{\n  --kind-color: var(--kind-{name});\n}}" in css
    assert ".kind-badge {\n  border: 1px solid var(--kind-color);" in css
