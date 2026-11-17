"""Project toggles and the default seven-day closed-task window."""

import json
import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from onigiri import docs, items, links, query, search
from test_web_views import client, store, _tree


@pytest.fixture
def trees(store):
    return [_tree(store, project_slug=key, title=f"{key} Project")
            for key in ("ONI", "OTHER", "THIRD")]


@pytest.mark.parametrize("route", ["/", "/table", "/board"])
def test_project_buttons_allow_multiple_projects_and_clear(client, trees, route):
    response = client.get(route + "?project=ONI&project=OTHER")
    assert response.status_code == 200
    assert 'id="project-select"' not in response.text
    for key in ("ONI", "OTHER", "THIRD"):
        control = re.search(r'<input[^>]*type="checkbox"[^>]*name="project"[^>]*value="' + key + r'"[^>]*>', response.text)[0]
        assert ('checked' in control) == (key != "THIRD")
    assert "Clear filters" in response.text
    assert set(response.context["project_keys"]) == {"ONI", "OTHER"}
    if route == "/":
        assert [p.key for p in response.context["projects"]] == ["ONI", "OTHER"]
    elif route == "/table":
        assert {row[0].path.split("/")[0] for row in response.context["rows"]} == {"ONI", "OTHER"}
    else:
        assert {row[0].path.split("/")[0] for col in response.context["columns"].values()
                for row in col} == {"ONI", "OTHER"}
    assert client.get(route).context["project_keys"] == []


def test_multiple_projects_and_history_survive_links_forms_sorting(client, trees):
    response = client.get("/table?project=ONI&project=OTHER&show_closed=1&kind=task")
    body = unescape(response.text)
    for route in ("/", "/table", "/board", "/notes", "/goals", "/charts"):
        url = re.search(r'href="(' + re.escape(route) + r'\?[^"]*)"', body)[1]
        params = parse_qs(urlsplit(url).query)
        assert params["project"] == ["ONI", "OTHER"]
        assert params["show_closed"] == ["1"]
    params = parse_qs(urlsplit(response.context["sort_links"]["key"]).query)
    assert params["project"] == ["ONI", "OTHER"]
    assert params["show_closed"] == ["1"]
    assert params["kind"] == ["task"]


def test_union_scope_applies_before_limit_and_deduplicates(store, trees):
    for n in range(25):
        items.create_item(store, kind="task", parent_key=trees[2]["s"], title=f"Needle {n}", priority=100)
    for tree in trees[:2]:
        items.create_item(store, kind="task", parent_key=tree["s"], title="Needle")
    assert len(search.search(store, "needle", project=["ONI", "OTHER"], want_notes=False)) == 2
    selected = query.list_items(store, project=["ONI", "OTHER", "ONI"], kind="task", limit=4)
    assert len(selected) == 4
    assert all(row.path.split("/")[0] != "THIRD" for row in selected)
    note = docs.create_note(store, title="Shared")
    goal = docs.create_goal(store, title="Shared")
    for tree in trees:
        links.create_link(store, tree["t1"], "documents", note.slug, src_type="item", dst_type="note")
        links.create_link(store, tree["t1"], "advances", goal.slug, src_type="item", dst_type="goal")
    assert query.list_notes(store, project=["ONI", "OTHER"]) == [note]
    assert query.goal_count(store, project=["ONI", "OTHER"]) == 1


@pytest.fixture
def closed_tasks(store, monkeypatch):
    from onigiri import keys

    monkeypatch.setattr(keys, "now", lambda: "2026-10-19T12:00:00")
    tree = _tree(store, project_slug="ONI")
    result = {"tree": tree}
    for name, status, at in (
        ("old_done", "done", "2026-10-12T11:59:59"),
        ("old_dropped", "dropped", "2026-10-12T11:59:59"),
        ("boundary_done", "done", "2026-10-12T12:00:00"),
        ("recent_dropped", "dropped", "2026-10-18T12:00:00"),
        ("old_open", "working", "2020-01-01T12:00:00"),
    ):
        task = items.create_item(store, kind="task", title=f"Needle {name}", parent_key=tree["s"],
                                 at="2020-01-01T00:00:00")
        task = items.update_item(store, task.key, expected_revision=task.revision,
                                 status=status, force=True, reason="fixture", at=at)
        result[name] = task.key
    # Editing a closed task later must not reset the seven-day window.
    for name in ("old_done", "old_dropped"):
        task = items.require_item(store, result[name])
        items.update_item(store, task.key, expected_revision=task.revision,
                          body="Edited today", at="2026-10-19T12:00:00")
    return result


@pytest.mark.parametrize("route", ["/table", "/board", "/table?q=needle"])
def test_old_closed_tasks_are_hidden_but_recent_and_unfinished_remain(client, closed_tasks, route):
    body = client.get(route).text
    for name in ("old_done", "old_dropped"):
        assert f'/item/{closed_tasks[name]}' not in body
    for name in ("boundary_done", "recent_dropped", "old_open"):
        assert f'/item/{closed_tasks[name]}' in body
    separator = "&" if "?" in route else "?"
    body = client.get(route + separator + "show_closed=1").text
    for name in ("old_done", "old_dropped"):
        assert f'/item/{closed_tasks[name]}' in body


def test_summary_counts_and_exceptions_respect_closed_filter(client, closed_tasks):
    response = client.get("/?project=ONI")
    assert response.context["project_counts"]["ONI"]["done"] == 1
    assert response.context["project_counts"]["ONI"]["dropped"] == 1
    overview = response.context["project_overviews"]["ONI"]
    assert overview["rollup"]["done"] == 1
    assert closed_tasks["old_done"] not in response.text
    assert client.get("/?show_closed=1").context["project_counts"]["ONI"]["done"] == 2


def test_child_and_goal_lists_hide_old_tasks_but_direct_links_work(client, store, closed_tasks):
    tree = closed_tasks["tree"]
    goal = docs.create_goal(store, title="Outcome")
    for key in (closed_tasks["old_done"], closed_tasks["recent_dropped"]):
        links.create_link(store, key, "advances", goal.slug, src_type="item", dst_type="goal")
    for route in (f'/item/{tree["s"]}', f"/goals/{goal.slug}"):
        assert f'/item/{closed_tasks["old_done"]}' not in client.get(route).text
        assert f'/item/{closed_tasks["old_done"]}' in client.get(route + "?show_closed=1").text
    detail = client.get(f'/item/{closed_tasks["old_done"]}')
    assert detail.status_code == 200
    assert detail.context["scope_overview"]["rollup"]["total"] == 1
    assert detail.context["scope_overview"]["rollup"]["done"] == 1


def test_closed_filter_applies_before_search_limit(client, store, closed_tasks):
    for n in range(25):
        task = items.create_item(store, kind="task", title=f"Needle {n}", parent_key=closed_tasks["tree"]["s"])
        items.update_item(store, task.key, expected_revision=task.revision, status="dropped",
                          at="2020-01-01T12:00:00")
    hits = search.search(store, "needle", want_notes=False, closed_before="2026-10-12T12:00:00")
    assert {hit.ident for hit in hits} == {closed_tasks[name] for name in
                                         ("boundary_done", "recent_dropped", "old_open")}


def test_charts_respect_selected_projects_and_closed_filter(client, store, closed_tasks):
    for key in ("OTHER", "THIRD"):
        tree = _tree(store, project_slug=key)
        task = items.require_item(store, tree["t1"])
        items.update_item(store, task.key, expected_revision=task.revision,
                          status="done", force=True, reason="fixture")
    response = client.get("/charts?project=ONI&project=OTHER")
    spec = json.loads(re.search(r'id="chart-spec-throughput_per_week">(.*?)</script>',
                               response.text, re.S)[1])
    assert sum(row["count"] for row in spec["data"]["values"]) == 2
    response = client.get("/charts?project=ONI&project=OTHER&show_closed=1")
    spec = json.loads(re.search(r'id="chart-spec-throughput_per_week">(.*?)</script>',
                               response.text, re.S)[1])
    assert sum(row["count"] for row in spec["data"]["values"]) == 3


def test_cli_queries_keep_full_history(store, closed_tasks):
    assert closed_tasks["old_done"] in {row.key for row in query.list_items(store)}
    assert query.status_counts(store, under="ONI")["done"] == 2


def test_reopened_tasks_and_new_closure_use_current_status(client, store, closed_tasks):
    task = items.require_item(store, closed_tasks["old_dropped"])
    task = items.update_item(store, task.key, expected_revision=task.revision,
                             status="working", at="2026-10-19T10:00:00")
    assert f'/item/{task.key}' in client.get("/board").text
    items.update_item(store, task.key, expected_revision=task.revision,
                      status="dropped", at="2026-10-19T11:00:00")
    assert f'/item/{task.key}' in client.get("/board").text


def test_cutoff_handles_offsets_and_legacy_dropped_records(client, store, closed_tasks):
    # Same instant as the cutoff, expressed in a different timezone.
    store.execute("UPDATE item SET done_at=? WHERE key=?",
                  ("2026-10-12T14:00:00+02:00", closed_tasks["boundary_done"]))
    # A legacy dropped row can lack a status event.
    store.execute("DELETE FROM event WHERE item_key=? AND field='status'",
                  (closed_tasks["old_dropped"],))
    store.execute("UPDATE item SET updated_at=? WHERE key=?",
                  ("2026-10-01T12:00:00", closed_tasks["old_dropped"]))
    store.commit()
    body = client.get("/table").text
    assert f'/item/{closed_tasks["boundary_done"]}' in body
    assert f'/item/{closed_tasks["old_dropped"]}' not in body


def test_mixed_invalid_selection_is_rejected_and_duplicates_are_normalized(client, trees):
    assert client.get("/board?project=ONI&project=MISSING").status_code == 404
    assert client.get("/board?project=ONI&project=ONI").context["project_keys"] == ["ONI"]


def test_old_terminal_parents_remain_visible(client, store, closed_tasks):
    story = items.require_item(store, closed_tasks["tree"]["s"])
    items.update_item(store, story.key, expected_revision=story.revision,
                      status="dropped", at="2020-01-01T12:00:00")
    assert f'/item/{story.key}' in client.get("/board").text


def test_custom_charts_keep_the_existing_optional_project_binding(client, trees, monkeypatch, tmp_path):
    from onigiri.web import charts

    cfg = charts.ChartConfig(
        name="legacy", source=tmp_path / "legacy.toml", title="Legacy", mark="bar",
        encoding={}, sql="SELECT count(*) AS count FROM item WHERE :project IS NULL",
    )
    monkeypatch.setattr(charts, "load_all", lambda: [cfg])
    body = client.get("/charts?show_closed=1").text
    assert 'id="chart-spec-legacy"' in body
