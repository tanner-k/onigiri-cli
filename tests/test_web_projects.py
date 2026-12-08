"""A project selection scopes every primary UI surface and follows navigation."""

import json
import re
from html import unescape

import pytest

from onigiri import docs, items, links, query, search
from test_web_views import client, store, _tree


@pytest.fixture
def projects(store):
    first = _tree(store, project_slug="ONI", title="Onigiri Project")
    other = _tree(store, project_slug="OTHER", title="Other Project")
    for tree in (first, other):
        task = items.require_item(store, tree["t1"])
        items.update_item(store, task.key, expected_revision=task.revision,
                          status="working", test_status="red", due="2020-01-01")
    return first, other


@pytest.mark.parametrize("route", ["/", "/table", "/board"])
def test_project_hides_other_work_and_all_projects_restores_it(client, projects, route):
    first, other = projects
    response = client.get(route, params={"project": first["p"]})
    assert response.status_code == 200
    body = response.text
    assert 'class="workspace-project-list"' in body
    assert re.search(r'<input[^>]*name="project"[^>]*value="ONI"[^>]* checked', body)
    assert "Onigiri Project" in body
    assert first["t1"] in body
    assert other["t1"] not in body
    assert "Other Project" not in re.split(r"<main[^>]*>", body, maxsplit=1)[1].split("</main>")[0]
    assert other["t1"] in client.get(route, params={"project": ""}).text


def test_scope_survives_navigation_forms_and_sorting(client, projects):
    first, _ = projects
    body = unescape(client.get("/table?project=ONI&kind=task&q=write&sort=title").text)
    for route in ("/", "/table", "/board", "/notes", "/goals", "/charts"):
        assert f'href="{route}?project=ONI"' in body
    assert f'href="/item/{first["t1"]}?project=ONI"' in body
    assert 'name="project" value="ONI"' in body
    assert "project=ONI" in re.search(r'href="([^"]*sort=key[^"]*)"', body)[1]
    form = re.search(r'<form[^>]*class="project-filter auto-filter".*?</form>', body, re.S)[0]
    assert 'name="kind" value="task"' in form
    assert 'name="q" value="write"' in form
    assert 'name="under"' not in form


@pytest.mark.parametrize("route", ["/table", "/board"])
def test_under_cannot_escape_selected_project(client, projects, route):
    _, other = projects
    body = client.get(route, params={"project": "ONI", "under": other["s"]}).text
    assert f'/item/{other["t1"]}' not in body
    assert "Scope OTHER" not in body


def test_scoped_search_filters_before_limit(client, store, projects):
    first, other = projects
    for n in range(25):
        items.create_item(store, kind="task", title=f"Needle {n}", parent_key=other["s"])
    match = items.create_item(store, kind="task", title="Needle", parent_key=first["s"])
    body = client.get("/table?project=ONI&q=needle").text
    assert match.key in body
    assert other["s"] not in body
    assert [hit.ident for hit in search.search(store, "needle", want_notes=False,
                                              project="ONI")] == [match.key]


def test_scope_uses_current_path_after_cross_project_move(client, store, projects):
    first, other = projects
    task = items.require_item(store, other["t2"])
    items.move_item(store, task.key, first["s"], expected_revision=task.revision)
    assert task.key in client.get("/table?project=ONI").text
    assert task.key not in client.get("/table?project=OTHER").text


def test_notes_and_goals_follow_links_in_both_directions(client, store, projects):
    first, other = projects
    for tree in (first, other):
        note = docs.create_note(store, title=f"Memo {tree['p']}")
        goal = docs.create_goal(store, title=f"Outcome {tree['p']}")
        links.create_link(store, note.slug, "relates_to", tree["t1"], src_type="note", dst_type="item")
        links.create_link(store, tree["p"], "advances", goal.slug, src_type="item", dst_type="goal")
    docs.create_note(store, title="Unlinked memo")
    docs.create_goal(store, title="Unlinked outcome")
    for route, keep, hide in (("/notes", "Memo ONI", "Memo OTHER"),
                              ("/goals", "Outcome ONI", "Outcome OTHER"),
                              ("/", "Outcome ONI", "Outcome OTHER")):
        body = re.split(r"<main[^>]*>", client.get(route, params={"project": "ONI"}).text, maxsplit=1)[1].split("</main>")[0]
        assert keep in body
        assert hide not in body
        assert "Unlinked" not in body
    assert query.goal_count(store, project="ONI", status="active") == 1


@pytest.mark.parametrize("project", ["MISSING", "ONI-1"])
def test_invalid_selection_never_silently_shows_all_projects(client, projects, project):
    response = client.get("/table", params={"project": project})
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert "Unknown project" in response.text
    assert 'href="/table">Show all projects' in response.text
    assert client.get("/table").status_code == 200


def test_out_of_scope_404_offers_all_projects(client, projects):
    _, other = projects
    response = client.get(f'/item/{other["t1"]}?project=ONI')
    assert response.status_code == 404
    assert f'href="/item/{other["t1"]}">Look in All projects' in response.text


def test_switching_project_from_details_goes_to_listing(client, projects):
    first, _ = projects
    body = client.get(f'/item/{first["t1"]}?project=ONI').text
    assert '<form action="/" method="get" class="project-filter auto-filter">' in body


def test_out_of_scope_details_do_not_show_unrelated_records(client, projects):
    _, other = projects
    assert client.get(f'/item/{other["t1"]}?project=ONI').status_code == 404


def test_shipped_charts_are_project_scoped(client, store, projects):
    first, other = projects
    for tree in (first, other):
        task = items.require_item(store, tree["t2"])
        items.update_item(store, task.key, expected_revision=task.revision,
                          status="done", force=True, reason="fixture")
    body = client.get("/charts?project=ONI").text
    spec = json.loads(re.search(r'id="chart-spec-throughput_per_week">(.*?)</script>', body, re.S)[1])
    assert sum(row["count"] for row in spec["data"]["values"]) == 1


def test_custom_charts_do_not_display_global_data_when_scoped(client, projects, monkeypatch, tmp_path):
    from onigiri.web import charts

    cfg = charts.ChartConfig(name="custom", source=tmp_path / "custom.toml",
                             title="Custom", mark="bar", encoding={},
                             sql="SELECT count(*) AS count FROM item -- :project")
    monkeypatch.setattr(charts, "load_all", lambda: [cfg])
    body = client.get("/charts?project=ONI").text
    assert 'id="chart-spec-custom"' not in body
    assert "Clear project filters and show older completed tasks" in body
    assert 'id="chart-spec-custom"' in client.get("/charts?show_closed=1").text


def test_document_scope_applies_before_limit_and_deduplicates(client, store, projects):
    first, other = projects
    note = docs.create_note(store, title="Selected memo", at="2020-01-01T00:00:00")
    goal = docs.create_goal(store, title="Selected outcome", at="2020-01-01T00:00:00")
    for key in (first["p"], first["t1"]):
        links.create_link(store, key, "documents", note.slug, src_type="item", dst_type="note")
        links.create_link(store, goal.slug, "advances", key, src_type="goal", dst_type="item")
    for n in range(201):
        docs.create_note(store, title=f"Unrelated memo {n}")
        docs.create_goal(store, title=f"Unrelated outcome {n}")
    assert client.get("/notes?project=ONI").text.count('>Selected memo</a>') == 1
    assert client.get("/goals?project=ONI").text.count('>Selected outcome</a>') == 1
    assert query.goal_count(store, project="ONI") == 1
    assert [hit.ident for hit in search.search(store, "memo", want_items=False,
                                              project="ONI")] == [note.slug]
    assert client.get(f"/notes/{note.slug}?project=OTHER").status_code == 404
    assert client.get(f"/goals/{goal.slug}?project=OTHER").status_code == 404
    assert client.get(f"/notes/{note.slug}?project=ONI").status_code == 200
    assert client.get(f"/goals/{goal.slug}?project=ONI").status_code == 200


def test_shared_goal_only_lists_work_from_selected_project(client, store, projects):
    first, other = projects
    goal = docs.create_goal(store, title="Shared outcome")
    for tree in (first, other):
        links.create_link(store, tree["t1"], "advances", goal.slug, src_type="item", dst_type="goal")
    body = client.get(f"/goals/{goal.slug}?project=ONI").text
    assert first["t1"] in body
    assert other["t1"] not in body


def test_project_picker_has_no_200_project_limit(client, store):
    for n in range(201):
        items.create_item(store, kind="project", title=f"Project {n}", project_slug=f"P{n}")
    body = client.get("/table?project=P99").text
    assert body.count('class="workspace-project-row"') == 201


def test_project_prefix_is_not_another_projects_scope(client, store, projects):
    extra = _tree(store, project_slug="ONIGIRI", title="Different project")
    assert extra["t1"] not in client.get("/table?project=ONI").text


def test_project_paths_are_case_sensitive_across_views(client, store, projects):
    extra = _tree(store, project_slug="oni", title="Lowercase project")
    note = docs.create_note(store, title="Lowercase memo")
    links.create_link(store, extra["t1"], "documents", note.slug, src_type="item", dst_type="note")
    for route in ("/table", "/board", "/table?q=write"):
        body = client.get(route, params={"project": "ONI", "q": "write"}).text
        assert extra["t1"] not in body
    assert "Lowercase memo" not in client.get("/notes?project=ONI").text
    assert query.status_counts(store, under="ONI")["backlog"] == 3
    assert query.progress_rollup(store, "ONI")["total"] == 2


def test_external_blocker_link_opens_its_own_project(client, store, projects):
    first, other = projects
    links.create_link(store, other["t1"], "blocks", first["t1"], src_type="item", dst_type="item")
    body = client.get(f'/item/{first["t1"]}?project=ONI').text
    url = re.search(r'blocked by <a href="([^"]+)"', body)[1]
    assert "project=OTHER" in url
    assert client.get(unescape(url)).status_code == 200


@pytest.mark.parametrize("q", ["oni-4", "ONI 4", " oni4 "])
def test_searching_a_key_opens_the_item(client, projects, q):
    response = client.get("/table", params={"q": q}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/item/ONI-4"


def test_searching_a_key_keeps_or_switches_the_project_scope(client, projects):
    first, other = projects
    same = client.get("/table", params={"project": "ONI", "q": first["t1"]},
                      follow_redirects=False)
    assert same.headers["location"] == f"/item/{first['t1']}?project=ONI"
    switched = client.get("/table", params={"project": "ONI", "show_closed": "1",
                                            "q": other["t1"].lower()}, follow_redirects=False)
    assert switched.status_code == 303
    assert switched.headers["location"] == f"/item/{other['t1']}?project=OTHER&show_closed=1"
    assert client.get(switched.headers["location"]).status_code == 200


def test_searching_an_unknown_key_says_so_and_still_searches(client, store, projects):
    first, _ = projects
    items.create_item(store, kind="task", title="oni rollout", parent_key=first["s"])
    response = client.get("/table", params={"q": "oni-99999"}, follow_redirects=False)
    assert response.status_code == 200
    assert "No item ONI-99999" in response.text
    assert "oni rollout" in response.text
    assert "No item" not in client.get("/table", params={"q": "rollout"}).text
