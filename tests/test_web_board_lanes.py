"""Epic lanes preserve task relationships and the Board's existing scopes."""

from html import unescape
from html.parser import HTMLParser

from onigiri import items
from test_web_views import client, store, _tree, NOW
from test_web_filters import closed_tasks


class Lanes(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.lanes = {}
        self.epic = None
        self.status = None
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "details" and "data-epic" in attrs:
            self.epic = attrs["data-epic"]
            self.lanes[self.epic] = {}
        if "data-status" in attrs:
            self.status = attrs["data-status"]
        if self.epic and "card" in attrs.get("class", "").split():
            self.lanes[self.epic][attrs["data-key"]] = self.status

    def handle_endtag(self, tag):
        if tag == "details":
            self.epic = None


def test_epic_lanes_show_only_their_tasks_in_status_columns(client, store):
    tree = _tree(store)
    epic = items.create_item(store, kind="epic", title="Second release", parent_key=tree["p"])
    story = items.create_item(store, kind="story", title="Settings", parent_key=epic.key)
    task = items.create_item(store, kind="task", title="Build settings", parent_key=story.key)
    items.update_item(store, tree["t1"], expected_revision=1, status="working", at=NOW)
    body = client.get("/board?group=epic").text
    assert Lanes(body).lanes == {
        tree["e"]: {tree["t1"]: "working", tree["t2"]: "backlog"},
        epic.key: {task.key: "backlog"},
    }
    assert f'Story: <a href="/item/{tree["s"]}">' in body
    assert "Login" in body and "Settings" in body
    assert 'data-revision="2"' in body and "Evidence: unknown" in body
    assert f'aria-label="{tree["e"]} — backlog"' in body
    assert 'name="group" value="epic" aria-pressed="true"' in body
    assert not Lanes(client.get("/board").text).lanes


def test_epic_lanes_preserve_project_history_and_subtree_filters(client, store):
    a = _tree(store, project_slug="ONI")
    b = _tree(store, project_slug="OTHER")
    _tree(store, project_slug="THIRD")
    body = client.get("/board?group=epic&project=ONI&project=OTHER&show_closed=1").text
    assert set(Lanes(body).lanes) == {a["e"], b["e"]}
    assert f'href="/item/{a["t1"]}?project=ONI&project=OTHER&show_closed=1"' in unescape(body)
    for scope in (a["e"], a["s"]):
        scoped = client.get(f"/board?group=epic&project=ONI&under={scope}").text
        assert Lanes(scoped).lanes == {a["e"]: {a["t1"]: "backlog", a["t2"]: "backlog"}}
        assert 'name="group" value="epic"' in scoped
    assert not Lanes(client.get(f'/board?group=epic&project=ONI&under={b["s"]}').text).lanes
    assert client.get("/board?group=epic&project=NOPE").status_code == 404
    response = client.get("/board?group=epic&under=NOPE-1")
    assert response.status_code == 200 and "No item with key 'NOPE-1'" in response.text
    assert not Lanes(response.text).lanes


def test_epic_lanes_hide_older_closed_tasks(client, closed_tasks):
    body = client.get("/board?group=epic&project=ONI").text
    tasks = Lanes(body).lanes[closed_tasks["tree"]["e"]]
    for name in ("old_done", "old_dropped"):
        assert closed_tasks[name] not in tasks
    for name in ("boundary_done", "recent_dropped", "old_open"):
        assert closed_tasks[name] in tasks
    history = Lanes(client.get("/board?group=epic&project=ONI&show_closed=1").text).lanes
    assert closed_tasks["old_done"] in history[closed_tasks["tree"]["e"]]


def test_epic_lanes_do_not_truncate_and_keep_position_order(client, store):
    tree = _tree(store)
    for n in range(205):
        items.create_item(store, kind="task", title=f"Task {n}", parent_key=tree["s"])
    items.update_item(store, tree["t2"], expected_revision=1, position=-1)
    tasks = Lanes(client.get("/board?group=epic").text).lanes[tree["e"]]
    assert len(tasks) == 207
    assert next(iter(tasks)) == tree["t2"]


def test_epic_lanes_empty_states_and_escaped_titles(client, store):
    assert "No epics match" in client.get("/board?group=epic").text
    project = items.create_item(store, kind="project", title="Project", project_slug="P")
    epic = items.create_item(store, kind="epic", title="<script>alert(1)</script>", parent_key=project.key)
    body = client.get("/board?group=epic").text
    assert Lanes(body).lanes == {epic.key: {}}
    assert "No visible tasks" in body
    assert "<script>alert(1)</script>" not in body and "&lt;script&gt;" in body


def test_unknown_board_layout_falls_back_to_flat(client, store):
    tree = _tree(store)
    response = client.get("/board?group=unknown")
    assert response.status_code == 200
    assert not Lanes(response.text).lanes
    assert f'data-key="{tree["t1"]}"' in response.text
