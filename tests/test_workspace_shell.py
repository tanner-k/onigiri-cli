"""The common workspace preserves scoped navigation and no-JavaScript filters."""
from test_web_views import client, store, _tree


def test_sidebar_separates_project_filter_and_inspection(client, store):
    _tree(store, project_slug="A", title="A <team>")
    _tree(store, project_slug="B", title="B")
    body = client.get('/board?project=A&project=B').text
    assert 'id="workspace-sidebar"' in body
    assert 'id="workspace-main"' in body
    assert 'id="workspace-pane"' in body
    assert 'aria-controls="workspace-pane"' in body
    assert 'role="separator"' in body and 'aria-orientation="vertical"' in body
    assert 'role="tablist"' in body and 'id="workspace-details-tab"' in body
    assert 'id="workspace-terminal-tab"' not in body
    assert 'name="project" value="A"' in body
    assert 'aria-label="Filter center to A &lt;team&gt; (A)"' in body
    assert 'data-inspect="A"' in body
    assert 'href="/item/A?project=A"' in body
    assert 'A &lt;team&gt;' in body
    assert 'Apply projects' in body and 'Clear filters' in body
    assert 'name="project" value="B"' in body
    assert '/static/workspace.js' in body and '/static/workspace.css' in body
    for title in ('Today', 'Board', 'Table', 'Projects', 'Notes', 'Goals', 'Charts', 'New item'):
        assert title in body


def test_workspace_assets_and_draft_dialog_are_available(client):
    body = client.get('/').text
    assert 'id="workspace-leave-dialog"' in body
    for action in ('save', 'discard', 'cancel'):
        assert f'data-draft-action="{action}"' in body
    for asset in ('workspace.js','workspace.css'):
        response=client.get('/static/'+asset)
        assert response.status_code == 200
        assert len(response.content)>100


def test_project_filter_opens_as_one_roomy_scroll_area(client):
    body = client.get('/').text
    assert 'class="filter-close" hidden>Close</button>' in body
    css = client.get('/static/workspace.css').text
    rule = css.split('.workspace-sidebar .project-filters[open] > .filter-panel {', 1)[1].split('}', 1)[0]
    assert 'position:fixed' in rule and 'overflow-y:auto' in rule and 'overscroll-behavior:contain' in rule
    # Inside the open panel the list grows instead of scrolling on its own.
    assert '.workspace-sidebar .project-filters[open] .workspace-project-list { display:grid;' in css
