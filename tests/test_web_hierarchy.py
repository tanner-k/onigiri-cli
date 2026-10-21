"""The hierarchy shows complete, filtered parent/child relationships."""

from html import unescape
from html.parser import HTMLParser

from onigiri import items
from test_web_views import client, store, _tree
from test_web_filters import closed_tasks


class TreeRows(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.stack = []
        self.parents = {}
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            key = dict(attrs).get("data-item-key")
            if key:
                self.parents[key] = self.stack[-1] if self.stack else None
            self.stack.append(key)

    def handle_endtag(self, tag):
        if tag == "li":
            self.stack.pop()


def test_hierarchy_nests_items_under_their_actual_parents(client, store):
    tree = _tree(store)
    sibling = items.create_item(store, kind="story", title="Second story", parent_key=tree["e"])
    leaf = items.create_item(store, kind="task", title="Second story task", parent_key=sibling.key)
    response = client.get("/hierarchy")
    assert response.status_code == 200
    assert TreeRows(response.text).parents == {
        tree["p"]: None, tree["e"]: tree["p"], tree["s"]: tree["e"],
        tree["t1"]: tree["s"], tree["t2"]: tree["s"],
        sibling.key: tree["e"], leaf.key: sibling.key,
    }
    assert "Expand all" in response.text and "Collapse all" in response.text


def test_hierarchy_preserves_project_selection_and_history_in_navigation(client, store):
    trees = [_tree(store, project_slug=key) for key in ("ONI", "OTHER", "THIRD")]
    response = client.get("/hierarchy?project=ONI&project=OTHER&show_closed=1")
    assert response.status_code == 200
    assert set(TreeRows(response.text).parents) == set(trees[0].values()) | set(trees[1].values())
    body = unescape(response.text)
    for route in ("/", "/table", "/board", "/hierarchy"):
        assert f'href="{route}?project=ONI&project=OTHER&show_closed=1"' in body
    assert f'href="/item/{trees[0]["t1"]}?project=ONI&project=OTHER&show_closed=1"' in body
    assert 'action="/hierarchy"' in body
    assert client.get("/hierarchy?project=MISSING").status_code == 404


def test_hierarchy_hides_old_closed_tasks_but_keeps_their_ancestors(client, closed_tasks):
    response = client.get("/hierarchy?project=ONI")
    assert response.status_code == 200
    visible = TreeRows(response.text).parents
    for name in ("old_done", "old_dropped"):
        assert closed_tasks[name] not in visible
    for name in ("boundary_done", "recent_dropped", "old_open"):
        assert visible[closed_tasks[name]] == closed_tasks["tree"]["s"]
    all_rows = TreeRows(client.get("/hierarchy?project=ONI&show_closed=1").text).parents
    assert closed_tasks["old_done"] in all_rows and closed_tasks["old_dropped"] in all_rows
    assert set(closed_tasks["tree"].values()) <= visible.keys()


def test_hierarchy_does_not_truncate_large_projects(client, store):
    tree = _tree(store)
    for n in range(205):
        items.create_item(store, kind="task", title=f"Task {n}", parent_key=tree["s"])
    response = client.get("/hierarchy")
    assert response.status_code == 200
    parents = TreeRows(response.text).parents
    assert len(parents) == 210
    assert sum(parent == tree["s"] for parent in parents.values()) == 207


def test_hierarchy_orders_siblings_by_position_then_creation(client, store):
    tree = _tree(store)
    extra = [items.create_item(store, kind="task", title=f"Task {n}", parent_key=tree["s"])
             for n in range(10)]
    items.update_item(store, extra[-1].key, expected_revision=extra[-1].revision, position=-1)
    parents = TreeRows(client.get("/hierarchy").text).parents
    siblings = [key for key, parent in parents.items() if parent == tree["s"]]
    assert siblings == [extra[-1].key, tree["t1"], tree["t2"], *[item.key for item in extra[:-1]]]


def test_hierarchy_empty_store_and_empty_project(client, store):
    response = client.get("/hierarchy")
    assert response.status_code == 200
    assert "No projects yet" in response.text
    project = items.create_item(store, kind="project", title="Empty", project_slug="EMPTY")
    response = client.get("/hierarchy")
    assert TreeRows(response.text).parents == {project.key: None}
    assert "No visible epics" in response.text


def test_hierarchy_escapes_titles(client, store):
    _tree(store, title='<img src=x onerror="alert(1)">')
    response = client.get("/hierarchy")
    assert response.status_code == 200
    assert "<img src=x" not in response.text
    assert "&lt;img src=x" in response.text
