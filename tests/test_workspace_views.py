"""Workspace fragments use the inspected item's scope, never center filters."""

import re
from html import unescape

import pytest

from onigiri import items
from test_web_views import client, store, _tree


def test_fragment_scope_is_independent_and_full_page_remains_scoped(client, store):
    first = _tree(store, project_slug="FIRST")
    other = _tree(store, project_slug="OTHER", title="Other project")
    response = client.get(f'/workspace/items/{other["s"]}?project=FIRST&show_closed=1')
    assert response.status_code == 200
    result = response.json()
    assert (result["key"], result["title"], result["project_key"], result["project_title"]) == (
        other["s"], "Login", "OTHER", "Other project",
    )
    html = unescape(result["html"])
    for key in (other["p"], other["e"], other["t1"]):
        assert f'href="/item/{key}?project=OTHER&show_closed=1"' in html
    assert f'href="/item/{other["s"]}?project=OTHER&show_closed=1"' in html
    assert "project=FIRST" not in html
    assert "<html" not in html and "<main" not in html
    assert first["t1"] not in html
    assert client.get(f'/item/{other["s"]}?project=FIRST').status_code == 404
    assert client.get(f'/item/{other["s"]}/edit?project=FIRST').status_code == 404
    assert client.get(f'/workspace/items/{other["s"]}?project=MISSING').status_code == 200


@pytest.mark.parametrize("edit", [False, True])
def test_fragments_escape_item_text_and_have_unique_pane_ids(client, store, edit):
    tree = _tree(store)
    item = items.require_item(store, tree["t1"])
    items.update_item(store, item.key, expected_revision=item.revision,
                      title='<script>alert("title")</script>', body='<img src=x onerror="attack()">')
    response = client.get(f'/workspace/items/{item.key}', params={"edit": "1" if edit else "0"})
    assert response.status_code == 200
    html = response.json()["html"]
    assert "&lt;script&gt;" in html and "&lt;img" in html
    assert '<script>alert' not in html and '<img src=x' not in html
    assert 'data-workspace-full-page' in html
    ids = re.findall(r'\bid="([^"]+)"', html)
    full_ids = set(re.findall(r'\bid="([^"]+)"', client.get(f'/item/{item.key}/edit').text))
    assert ids and len(ids) == len(set(ids)) and not full_ids.intersection(ids)
    if edit:
        assert 'data-workspace-cancel' in html
        for field in ("title", "body", "status", "priority", "due"):
            assert f'id="workspace-item-{field}"' in html
            assert f'for="workspace-item-{field}"' in html
    else:
        assert 'data-workspace-edit' in html


def test_fragment_project_palette_uses_current_ancestry_and_survives_rename(client, store):
    first = _tree(store, project_slug="FIRST")
    other = _tree(store, project_slug="OTHER")
    item = items.require_item(store, first["t1"])
    items.move_item(store, item.key, other["s"], expected_revision=item.revision)
    result = client.get(f'/workspace/items/{item.key}').json()
    assert result["project_key"] == "OTHER"
    assert result["project_color"] == sum(map(ord, "OTHER")) % 8
    project = items.require_item(store, "OTHER")
    items.update_item(store, project.key, expected_revision=project.revision, title="Renamed")
    updated = client.get(f'/workspace/items/{item.key}').json()
    assert updated["project_color"] == result["project_color"]
    assert updated["project_title"] == "Renamed"


def test_missing_fragment_returns_json_404(client):
    response = client.get('/workspace/items/MISSING')
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


def test_fragment_sections_collapse_independently(client, store):
    tree = _tree(store)
    html = client.get(f'/workspace/items/{tree["s"]}').json()["html"]
    assert html.count('<details class="item-section"') == 4
    description = html.split("<summary>Description</summary>", 1)[1].split("</details>", 1)[0]
    assert "<details" not in description
    for heading in ("Context", "Description", "Children", "History"):
        assert f"<summary>{heading}</summary>" in html


def test_fragment_session_actions_keep_inspected_scope_and_require_desktop(client, store):
    tree = _tree(store)
    assert 'data-session-launch' not in client.get(f'/workspace/items/{tree["t1"]}').json()["html"]
    client.app.state.agent_sessions = object()
    for key, label in ((tree["p"], "Product planning"), (tree["t1"], "Open terminal")):
        html = unescape(client.get(f'/workspace/items/{key}').json()["html"])
        assert f'href="/sessions?scope={key}&project={tree["p"]}" data-session-launch="{key}">{label}</a>' in html


def test_fragment_children_respect_history_without_hiding_direct_item(client, store):
    tree = _tree(store)
    item = items.require_item(store, tree["t1"])
    items.update_item(store, item.key, expected_revision=item.revision,
                      status="dropped", at="2020-01-01T00:00:00")
    hidden = client.get(f'/workspace/items/{tree["s"]}').json()["html"]
    shown = client.get(f'/workspace/items/{tree["s"]}?show_closed=1').json()["html"]
    assert f'/item/{item.key}' not in hidden
    assert f'/item/{item.key}' in shown
    assert client.get(f'/workspace/items/{item.key}').status_code == 200
