"""Tests for the table and board views — the filterable grid and the kanban
board over any item selection."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from onigiri import db, docs, items, labels, memory
from onigiri import links as links_mod
from onigiri.web import app as web_app

NOW = "2026-08-03T12:00:00"

#: A note body carrying every vector task-7-brief.md asks to be neutralised:
#: a script tag, an onerror handler, and two spellings of a javascript: link.
HOSTILE_BODY = (
    "<script>window.__pwned = 1</script>\n"
    '<img src=x onerror="window.__pwned = 1">\n'
    "[click me](javascript:window.__pwned=1)\n"
    '<a href="javascript:alert(1)">x</a>'
)


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    """Writable handle to the same database the app's read-only ``get_conn`` serves.

    Same file the ``client`` fixture's app will open read-only, so writes made
    here are visible to requests without going through the HTTP layer.
    """
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    conn = db.connect(tmp_path / "onigiri.db")
    db.init_schema(conn)
    yield conn
    conn.close()


@pytest.fixture()
def client(store: sqlite3.Connection) -> TestClient:
    """A TestClient against the app backed by ``store``.

    ``base_url`` must be loopback — TestClient otherwise sends ``Host:
    testserver``, which the app's DNS-rebinding guard correctly refuses (421).
    """
    return TestClient(web_app.create_app(), base_url="http://127.0.0.1:8766")


def _tree(
    conn: sqlite3.Connection, *, project_slug: str = "AUTH", title: str = "Auth"
) -> dict[str, str]:
    """A project → epic → story → two tasks chain, satisfying the hierarchy
    triggers (a task's parent must be a story, not a project directly)."""
    p = items.create_item(conn, kind="project", title=title, project_slug=project_slug, at=NOW).key
    e = items.create_item(conn, kind="epic", title="v1", parent_key=p, at=NOW).key
    s = items.create_item(conn, kind="story", title="Login", parent_key=e, at=NOW).key
    t1 = items.create_item(conn, kind="task", title="Write tests", parent_key=s, at=NOW).key
    t2 = items.create_item(conn, kind="task", title="Implement", parent_key=s, at=NOW).key
    return {"p": p, "e": e, "s": s, "t1": t1, "t2": t2}


def test_the_table_renders_everything_unfiltered(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    body = client.get("/table").text
    assert k["p"] in body and k["t1"] in body and k["t2"] in body


def test_table_rows_expose_kind_classes_and_keep_written_kinds(
    client: TestClient, store: sqlite3.Connection
) -> None:
    keys = _tree(store)
    body = client.get("/table").text

    for slot, kind in (("p", "project"), ("e", "epic"), ("s", "story"), ("t1", "task")):
        link = f'href="/item/{keys[slot]}"'
        opening_row = body.split(link, maxsplit=1)[0].rsplit("<tr", maxsplit=1)[1].split(">", maxsplit=1)[0]
        assert f'class="kind kind-{kind}"' in opening_row
        assert f"<td>{kind}</td>" in body


def test_the_key_links_to_the_item_route(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    body = client.get("/table").text
    assert f'href="/item/{k["t1"]}"' in body


def test_status_filter_narrows_results(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", at=NOW)
    body = client.get("/table", params={"status": "working"}).text
    assert k["t1"] in body and k["t2"] not in body


def test_kind_filter_narrows_results(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    body = client.get("/table", params={"kind": "task"}).text
    # k["p"] ("AUTH") is a substring of k["t1"] ("AUTH-3"), so check the exact
    # link rather than plain containment.
    assert k["t1"] in body and k["t2"] in body
    assert f'href="/item/{k["p"]}"' not in body


def test_label_filter_narrows_results(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    labels.attach(store, k["t1"], "urgent", type_="item")
    body = client.get("/table", params={"label": "urgent"}).text
    assert k["t1"] in body and k["t2"] not in body


def test_test_status_filter_narrows_results(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, test_status="red", at=NOW)
    body = client.get("/table", params={"test": "red"}).text
    assert k["t1"] in body and k["t2"] not in body


def test_under_filter_narrows_results(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    other = _tree(store, project_slug="BILL", title="Billing")
    body = client.get("/table", params={"under": k["s"]}).text
    assert k["t1"] in body and k["t2"] in body
    assert other["t1"] not in body


def test_filters_compose(client: TestClient, store: sqlite3.Connection) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", at=NOW)
    items.update_item(store, k["t2"], expected_revision=items.require_item(store, k["t2"]).revision, status="working", at=NOW)
    labels.attach(store, k["t1"], "urgent", type_="item")
    body = client.get("/table", params={"status": "working", "label": "urgent"}).text
    assert k["t1"] in body and k["t2"] not in body


def test_q_searches_by_title(client: TestClient, store: sqlite3.Connection) -> None:
    k = _tree(store)
    body = client.get("/table", params={"q": "implement"}).text
    assert k["t2"] in body and k["t1"] not in body


@pytest.mark.parametrize("q", ["post-login", "what's", "x:y"])
def test_q_with_fts_syntax_characters_is_plain_text(
    client: TestClient, store: sqlite3.Connection, q: str
) -> None:
    _tree(store)
    assert client.get("/table", params={"q": q}).status_code == 200


def test_q_combines_with_a_filter(client: TestClient, store: sqlite3.Connection) -> None:
    # This exercises the Python-side narrowing path — search first, then
    # filter — rather than list_items' SQL WHERE clauses.
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", at=NOW)
    items.update_item(store, k["t2"], expected_revision=items.require_item(store, k["t2"]).revision, status="working", at=NOW)
    body = client.get("/table", params={"q": "implement", "status": "backlog"}).text
    assert k["t2"] not in body and k["t1"] not in body
    assert "No items match" in body


def test_q_narrows_by_kind_label_and_under(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """Exercises every branch of the search-results narrowing path at once.

    Kind, label, and under all reject candidates correctly. Seeds two items
    matching the search text but differing in kind, label, and parent.
    """
    # Setup: Create a second story in the first tree with a task that matches "implement",
    # but differs in label and parent from k["t2"].
    k = _tree(store)
    s2 = items.create_item(store, kind="story", title="Config", parent_key=k["e"], at=NOW).key
    t3 = items.create_item(store, kind="task", title="Implement config", parent_key=s2, at=NOW).key

    # The matching task: under k["s"], kind=task, has "urgent" label
    labels.attach(store, k["t2"], "urgent", type_="item")

    # Filter by kind: both k["t2"] and t3 are kind=task, so this filter is satisfied for both
    # Now test with a non-matching kind to verify filtering works
    body = client.get("/table", params={"q": "implement", "kind": "story"}).text
    assert k["t2"] not in body and t3 not in body

    # Filter by label: only k["t2"] has "urgent"
    labels.attach(store, t3, "urgent", type_="item")
    body = client.get("/table", params={"q": "implement", "label": "urgent"}).text
    # Both have "urgent" now, so both should appear. Let's use a different label for filtering.
    labels.attach(store, k["t2"], "critical", type_="item")
    body = client.get("/table", params={"q": "implement", "label": "critical"}).text
    assert k["t2"] in body and t3 not in body

    # Filter by under: only k["t2"] is under k["s"], t3 is under s2
    body = client.get("/table", params={"q": "implement", "under": k["s"]}).text
    assert k["t2"] in body and t3 not in body


def test_an_unknown_sort_value_does_not_500(
    client: TestClient, store: sqlite3.Connection
) -> None:
    _tree(store)
    response = client.get("/table", params={"sort": "not-a-real-column"})
    assert response.status_code == 200


def test_sorting_by_key_orders_rows(client: TestClient, store: sqlite3.Connection) -> None:
    k = _tree(store)
    body = client.get("/table", params={"sort": "key"}).text
    assert body.index(k["t1"]) < body.index(k["t2"])


def test_an_empty_result_renders_an_empty_state(
    client: TestClient, store: sqlite3.Connection
) -> None:
    _tree(store)
    response = client.get("/table", params={"status": "dropped"})
    assert response.status_code == 200
    assert "<table" in response.text  # headers still present, not a blank page
    assert "No items match" in response.text


def test_a_hostile_title_is_escaped(client: TestClient, store: sqlite3.Connection) -> None:
    k = _tree(store)
    items.create_item(
        store, kind="task", title="<script>alert(1)</script>", parent_key=k["s"], at=NOW
    )
    body = client.get("/table").text
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body


def test_an_unknown_under_filter_returns_200_with_empty_state(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """A typo in the under filter should show empty results, not 500."""
    _tree(store)
    response = client.get("/table", params={"under": "NOPE-9"})
    assert response.status_code == 200
    assert "No item with key 'NOPE-9'" in response.text


def test_the_item_view_renders_title_and_body(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, body="the plan", at=NOW)
    body = client.get(f"/item/{k['t1']}").text
    assert "Write tests" in body
    assert "the plan" in body


def test_the_item_view_shows_its_parent_chain(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    body = client.get(f"/item/{k['t1']}").text
    assert f'href="/item/{k["p"]}"' in body
    assert f'href="/item/{k["e"]}"' in body
    assert f'href="/item/{k["s"]}"' in body


def test_the_item_view_shows_children(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    body = client.get(f"/item/{k['s']}").text
    assert f'href="/item/{k["t1"]}"' in body
    assert f'href="/item/{k["t2"]}"' in body


def test_item_view_exposes_header_and_child_kinds(
    client: TestClient, store: sqlite3.Connection
) -> None:
    keys = _tree(store)
    body = client.get(f"/item/{keys['s']}").text

    assert '<header class="item-header kind kind-story">' in body
    assert '<span class="label kind-badge kind-story">story</span>' in body
    for slot in ("t1", "t2"):
        link = f'href="/item/{keys[slot]}"'
        opening_row = body.split(link, maxsplit=1)[0].rsplit("<li", maxsplit=1)[1].split(">", maxsplit=1)[0]
        assert 'class="kind kind-task"' in opening_row
        child = body.split(link, maxsplit=1)[1].split("</li>", maxsplit=1)[0]
        assert '<span class="label kind-badge kind-task">task</span>' in child


def test_the_item_view_shows_labels(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    labels.attach(store, k["t1"], "urgent", type_="item")
    body = client.get(f"/item/{k['t1']}").text
    assert "urgent" in body


def test_item_view_exposes_context_metadata_and_task_counts(
    client: TestClient, store: sqlite3.Connection
) -> None:
    keys = _tree(store)
    items.claim(
        store, keys["t1"], owner="agent:release", session="preview",
        expected_revision=items.require_item(store, keys["t1"]).revision,
        at=NOW,
    )

    body = client.get(f"/item/{keys['t1']}").text

    assert 'id="context"' in body
    assert "Owner: agent:release" in body and "Session: preview" in body
    assert "Updated " in body and "Evidence: unknown" in body
    assert "tasks: 1" in body and "unknown: 1" in body


def test_the_item_view_shows_event_history_newest_first_with_actors(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", actor="human", at="2026-08-03T12:00:00")
    items.update_item(
        store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, priority=5, actor="agent:claude", at="2026-08-03T13:00:00",
    )
    body = client.get(f"/item/{k['t1']}").text
    assert "agent:claude" in body
    assert 'class="actor actor-agent"' in body
    assert 'class="actor actor-human"' in body
    # Newest event (the done transition) appears before the older one.
    assert body.index("agent:claude") < body.index('class="actor actor-human"')


def test_an_unknown_item_key_returns_404(
    client: TestClient, store: sqlite3.Connection
) -> None:
    response = client.get("/item/NOPE-9")
    assert response.status_code == 404


def test_a_hostile_title_and_body_render_escaped(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    it = items.create_item(
        store, kind="task", title="<script>alert(1)</script>",
        body="<img src=x onerror=alert(2)>", parent_key=k["s"], at=NOW,
    )
    body = client.get(f"/item/{it.key}").text
    assert "<script>alert(1)</script>" not in body
    assert "<img src=x onerror=alert(2)>" not in body
    assert "&lt;script&gt;" in body
    assert "&lt;img" in body


def test_the_board_renders_a_column_per_status(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    body = client.get("/board").text
    for status in ("backlog", "working", "waiting", "done", "dropped"):
        assert f'data-status="{status}"' in body
    assert f'data-key="{k["t1"]}"' in body
    assert f'href="/item/{k["t1"]}"' in body


def test_board_cards_expose_kind_classes_and_written_kind(
    client: TestClient, store: sqlite3.Connection
) -> None:
    keys = _tree(store)
    body = client.get("/board").text

    for slot, kind in (("p", "project"), ("e", "epic"), ("s", "story"), ("t1", "task")):
        key = keys[slot]
        assert f'class="card kind kind-{kind}" data-key="{key}"' in body
        card = body.split(f'data-key="{key}"', maxsplit=1)[1].split("</div>", maxsplit=1)[0]
        assert f'class="label kind-badge kind-{kind}">{kind}</span>' in card


def test_the_board_places_cards_in_their_status_column(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", at=NOW)
    body = client.get("/board").text
    working_column = body.split('data-status="working"')[1].split('data-status="waiting"')[0]
    backlog_column = body.split('data-status="backlog"')[1].split('data-status="working"')[0]
    assert k["t1"] in working_column
    assert k["t1"] not in backlog_column


def test_the_board_orders_cards_within_a_column_by_position(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", position=2.0, at=NOW)
    items.update_item(store, k["t2"], expected_revision=items.require_item(store, k["t2"]).revision, status="working", position=1.0, at=NOW)
    body = client.get("/board").text
    working_column = body.split('data-status="working"')[1].split('data-status="waiting"')[0]
    assert working_column.index(k["t2"]) < working_column.index(k["t1"])


def test_the_board_marks_a_red_test(client: TestClient, store: sqlite3.Connection) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, test_target="tests/t.py::x", at=NOW)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, test_status="red", at=NOW)
    body = client.get("/board").text
    card = body.split(f'data-key="{k["t1"]}"')[1].split("</div>")[0]
    assert 'class="red"' in card


def test_board_distinguishes_owner_age_and_completion_evidence(
    client: TestClient, store: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("onigiri.keys.now", lambda: NOW)
    keys = _tree(store)
    failed = items.create_item(store, kind="task", title="Failed", parent_key=keys["s"], at=NOW)
    items.claim(
        store, keys["t1"], owner="agent:release", session="preview",
        expected_revision=items.require_item(store, keys["t1"]).revision,
        at=NOW,
    )
    items.update_item(
        store, keys["t2"], expected_revision=items.require_item(store, keys["t2"]).revision,
        status="done", force=True, reason="manual acceptance fixture", at=NOW,
    )
    store.execute(
        "UPDATE item SET last_check = ? WHERE key = ?",
        ('{"source":"local","outcome":"red","provenance_suitable":true}', failed.key),
    )
    store.commit()

    body = client.get("/board", params={"under": keys["p"]}).text

    unknown_card = body.split(f'data-key="{keys["t1"]}"', maxsplit=1)[1].split("</div>", maxsplit=1)[0]
    failed_card = body.split(f'data-key="{failed.key}"', maxsplit=1)[1].split("</div>", maxsplit=1)[0]
    overridden_card = body.split(f'data-key="{keys["t2"]}"', maxsplit=1)[1].split("</div>", maxsplit=1)[0]
    assert "Owner: agent:release" in unknown_card and "Session: preview" in unknown_card
    assert "Updated " in unknown_card and "Evidence: unknown" in unknown_card
    assert "Not applicable: 0" in body
    assert "Evidence: failed" in failed_card
    assert "Evidence: overridden" in overridden_card
    assert f'href="/item/{keys["t1"]}#context"' in unknown_card


@pytest.mark.parametrize(
    "updated_at",
    ["2026-08-03T12:00:00Z", "2026-08-03T14:00:00+02:00"],
)
def test_dashboard_routes_render_timezone_aware_updated_at(
    client: TestClient, store: sqlite3.Connection, updated_at: str
) -> None:
    keys = _tree(store)
    store.execute("UPDATE item SET updated_at = ? WHERE key = ?", (updated_at, keys["t1"]))
    store.commit()

    for path in (f"/board?under={keys['p']}", f"/item/{keys['t1']}"):
        response = client.get(path)
        assert response.status_code == 200
        assert "Updated " in response.text


def test_the_board_under_filter_scopes_to_a_subtree(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    other = _tree(store, project_slug="BILL", title="Billing")
    body = client.get("/board", params={"under": k["s"]}).text
    assert k["t1"] in body
    assert other["t1"] not in body


def test_the_board_with_an_unknown_under_key_returns_200_with_a_message(
    client: TestClient, store: sqlite3.Connection
) -> None:
    _tree(store)
    response = client.get("/board", params={"under": "NOPE-9"})
    assert response.status_code == 200
    assert "No item with key 'NOPE-9'" in response.text


def test_the_notes_list_renders_notes(client: TestClient, store: sqlite3.Connection) -> None:
    docs.create_note(store, title="Meeting notes", at=NOW)
    docs.create_note(store, title="Design decision", at=NOW)
    body = client.get("/notes").text
    assert "Meeting notes" in body
    assert "Design decision" in body


def test_notes_kind_filter_narrows_results(
    client: TestClient, store: sqlite3.Connection
) -> None:
    docs.create_note(store, title="An idea", kind="idea", at=NOW)
    docs.create_note(store, title="A spec", kind="spec", at=NOW)
    body = client.get("/notes", params={"kind": "idea"}).text
    assert "An idea" in body
    assert "A spec" not in body


def test_notes_label_filter_narrows_results(
    client: TestClient, store: sqlite3.Connection
) -> None:
    a = docs.create_note(store, title="Labelled", at=NOW)
    docs.create_note(store, title="Unlabelled", at=NOW)
    labels.attach(store, a.slug, "urgent", type_="note")
    body = client.get("/notes", params={"label": "urgent"}).text
    assert "Labelled" in body
    assert "Unlabelled" not in body


def test_opening_a_note_shows_its_body_in_the_textarea(
    client: TestClient, store: sqlite3.Connection
) -> None:
    note = docs.create_note(store, title="Plan", body="the plan is this", at=NOW)
    body = client.get(f"/notes/{note.slug}").text
    assert "the plan is this" in body
    assert "<textarea" in body


def test_an_unknown_note_slug_returns_404(
    client: TestClient, store: sqlite3.Connection
) -> None:
    response = client.get("/notes/NOPE-9")
    assert response.status_code == 404


def test_a_hostile_note_body_never_appears_as_live_markup(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """The body reaches the page only as textarea text content.

    Jinja autoescapes ``{{ note.body }}``, so ``<script>`` becomes
    ``&lt;script&gt;`` and ``</textarea>`` cannot break out of the element —
    the raw hostile markup must never appear verbatim in the response.
    """
    note = docs.create_note(store, title="Hostile", body=HOSTILE_BODY, at=NOW)
    body = client.get(f"/notes/{note.slug}").text
    assert "<script>window.__pwned" not in body
    assert 'onerror="window.__pwned' not in body
    assert 'href="javascript:alert(1)"' not in body
    assert "&lt;script&gt;" in body


def test_the_preview_iframe_is_maximally_sandboxed(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """The whole XSS mitigation for the preview is one HTML attribute.

    Nothing else in the suite would catch someone widening it later — an
    `allow-scripts` added "just to fix the preview" would silently restore
    every vector the sandbox exists to close.
    """
    docs.create_note(store, title="Sandbox check", body="# hi")
    body = client.get("/notes/sandbox-check").text
    assert 'id="note-preview"' in body
    iframe = body[body.index('<iframe id="note-preview"') :].split(">", 1)[0]
    assert "sandbox" in iframe
    assert "allow-" not in iframe, f"the sandbox has been widened: {iframe}"


def test_the_summary_view_renders_at_root(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """The summary view is the entry point at /."""
    response = client.get("/")
    assert response.status_code == 200


def test_the_summary_shows_every_project(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """Every project appears on the summary page."""
    k = _tree(store)
    p2 = items.create_item(store, kind="project", title="Docs", project_slug="DOCS", at=NOW).key
    body = client.get("/").text
    assert k["p"] in body and p2 in body


def test_summary_exposes_project_and_mixed_item_kinds(
    client: TestClient, store: sqlite3.Connection
) -> None:
    keys = _tree(store)
    items.update_item(store, keys["e"], expected_revision=items.require_item(store, keys["e"]).revision, test_target="tests/t.py::x", test_status="red", at=NOW)
    items.update_item(store, keys["s"], expected_revision=items.require_item(store, keys["s"]).revision, due="2026-08-03", at=NOW)
    items.update_item(store, keys["t1"], expected_revision=items.require_item(store, keys["t1"]).revision, status="working", at=NOW)
    body = client.get("/").text

    projects = body.split('class="projects-section"', maxsplit=1)[1].split("</section>", maxsplit=1)[0]
    assert '<li class="kind kind-project">' in projects

    for section_class, key, kind in (
        ("red-section", keys["e"], "epic"),
        ("due-section", keys["s"], "story"),
        ("working-section", keys["t1"], "task"),
    ):
        section = body.split(f'class="{section_class}"', maxsplit=1)[1].split("</section>", maxsplit=1)[0]
        assert f'<li class="kind kind-{kind}">' in section
        assert f'href="/item/{key}"' in section
        assert f'class="label kind-badge kind-{kind}">{kind}</span>' in section


def test_dashboard_shows_pending_decisions(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    memory.propose(store, project=k["p"], kind="decision", title="Keep logins short",
                   source_type="item", source=k["s"], excerpt="Login", at=NOW)

    assert "Pending decisions: 1" in client.get("/").text


def test_item_context_shows_pending_decisions_as_well_as_the_dashboard(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    made = memory.propose(store, project=k["p"], kind="decision", title="Keep logins short",
                          source_type="item", source=k["s"], excerpt="Login", at=NOW)

    item_page = client.get(f"/item/{k['p']}").text
    dashboard = client.get("/").text

    assert "Pending decisions (1)" in item_page
    assert f'<a href="/notes/{made.slug}">Keep logins short</a>' in item_page
    assert "Pending decisions: 1" in dashboard


def test_the_summary_shows_project_rollup_counts_by_status(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """Each project shows a specific count for a specific status."""
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, status="working", at=NOW)
    items.update_item(store, k["t2"], expected_revision=items.require_item(store, k["t2"]).revision, status="waiting", at=NOW)
    body = client.get("/").text
    assert k["p"] in body
    assert "working: 1" in body
    assert "waiting: 1" in body


def test_summary_shows_scoped_rollup_and_exception_oversight(
    client: TestClient, store: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("onigiri.keys.now", lambda: NOW)
    keys = _tree(store)
    items.claim(
        store, keys["t1"], owner="agent:release", session="preview",
        expected_revision=items.require_item(store, keys["t1"]).revision,
        at="2026-08-01T12:00:00", lease_seconds=1,
    )
    items.update_item(
        store, keys["t2"], expected_revision=items.require_item(store, keys["t2"]).revision,
        status="done", force=True, reason="manual acceptance fixture", at=NOW,
    )

    body = client.get("/").text
    project = body.split('class="kind kind-project"', maxsplit=1)[1].split("</li>", maxsplit=1)[0]

    for count in (
        "tasks: 2", "done: 1", "overridden: 1", "unknown: 1", "Needs attention",
        "expired claims: 1", "Completion evidence needs review: 1",
    ):
        assert count in project
    assert f'href="/item/{keys["p"]}#context"' in project
    assert f'href="/item/{keys["t1"]}#context"' in body


def test_dashboard_detail_and_context_links_resolve(
    client: TestClient, store: sqlite3.Connection
) -> None:
    keys = _tree(store)
    items.claim(
        store, keys["t1"], owner="agent:release", session="preview",
        expected_revision=items.require_item(store, keys["t1"]).revision,
        at="2026-08-01T12:00:00", lease_seconds=1,
    )

    for page in (client.get("/").text, client.get("/board", params={"under": keys["p"]}).text):
        paths = re.findall(r'href="(/item/[^\"]+)"', page)
        assert paths
        assert all(client.get(path).status_code == 200 for path in paths)


def test_the_summary_rollup_count_is_not_capped_at_200(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """`query.list_items` caps at 200 rows by default; a rollup *count* has to
    answer the real total or it is silently wrong, not just short a page —
    unlike a truncated list, nothing here signals the truncation to the user.
    250 backlog tasks plus the epic and story above them (also backlog by
    default) is 252 descendants of one project; the old code, capped at 200
    total backlog items *across the whole store*, would render 200."""
    p = items.create_item(store, kind="project", title="Bulk", project_slug="BULK", at=NOW).key
    e = items.create_item(store, kind="epic", title="e", parent_key=p, at=NOW).key
    s = items.create_item(store, kind="story", title="s", parent_key=e, at=NOW).key
    for n in range(250):
        items.create_item(store, kind="task", title=f"task {n}", parent_key=s, at=NOW)
    body = client.get("/").text
    assert "backlog: 252" in body


def test_the_summary_shows_red_items(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """A red item's key appears inside the red section specifically, not just
    somewhere on the page (the heading itself contains "Red")."""
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, test_status="red", at=NOW)
    body = client.get("/").text
    red_section = body.split('class="red-section"')[1].split("</section>")[0]
    assert k["t1"] in red_section
    assert k["t2"] not in red_section


def test_the_summary_shows_due_items(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """A due item's key and date appear inside the due section specifically."""
    k = _tree(store)
    items.update_item(store, k["t1"], expected_revision=items.require_item(store, k["t1"]).revision, due="2026-08-03", at=NOW)
    body = client.get("/").text
    due_section = body.split('class="due-section"')[1].split("</section>")[0]
    assert k["t1"] in due_section
    assert "2026-08-03" in due_section
    assert k["t2"] not in due_section


def test_the_summary_has_no_inbox_section(
    client: TestClient, store: sqlite3.Connection
) -> None:
    docs.create_note(store, title="A note", body="Standalone content", at=NOW)
    docs.create_goal(store, title="A goal", body="Standalone content", at=NOW)
    body = client.get("/").text
    assert "Unfiled" not in body


def test_the_summary_shows_compact_recent_active_goals(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """Summary keeps only the five newest active goals and links to details."""
    goals = [
        docs.create_goal(store, title=f"Goal {number}", at=f"2026-08-{number:02d}T12:00:00")
        for number in range(1, 7)
    ]
    closed = docs.create_goal(store, title="Closed goal", at="2026-08-08T12:00:00")
    docs.update_goal(store, closed.slug, status="met", at="2026-08-09T12:00:00")

    body = client.get("/").text
    section = body.split('class="active-goals-section"')[1].split("</section>")[0]
    assert "Active goals (6)" in section
    assert f'href="/goals/{goals[-1].slug}"' in section
    assert f'href="/goals/{goals[1].slug}"' in section
    assert goals[0].title not in section
    assert closed.title not in section
    assert 'href="/goals">View all goals</a>' in section


def test_the_summary_never_links_a_goal_to_a_nonexistent_route(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """Goals live in the `goal` table, read by `docs.get_goal`, but there is
    no `/notes/{slug}` route for a goal slug — `docs.get_note` would 404 on
    it. A goal's slug, status, and title must still render, just not as a
    link to a route that does not exist."""
    standalone_goal = docs.create_goal(store, title="Loose goal", body="", at=NOW)
    linked_goal = docs.create_goal(store, title="Auth complete", body="", at=NOW)

    body = client.get("/").text
    assert f'href="/notes/{standalone_goal.slug}"' not in body
    assert f'href="/notes/{linked_goal.slug}"' not in body
    # Goals render through their own detail route.
    assert f'href="/goals/{linked_goal.slug}"' in body
    assert linked_goal.slug in body
    assert "Auth complete" in body
    assert "active" in body  # docs.create_goal's default status


def test_the_summary_escapes_project_html_titles(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """Project titles with HTML characters are escaped."""
    items.create_item(
        store, kind="project", title="<script>alert(1)</script>",
        project_slug="XSS", at=NOW,
    )
    body = client.get("/").text
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body


def test_the_summary_renders_with_empty_store(
    client: TestClient, store: sqlite3.Connection
) -> None:
    """The summary view renders sensibly when the store is empty."""
    response = client.get("/")
    assert response.status_code == 200
    body = response.text
    # Should contain some helpful text, not crash
    assert body  # Response is not empty
    # Should still have nav and structure
    assert "<nav" in body or "Summary" in body


def test_global_navigation_orders_goals_between_notes_and_charts(
    client: TestClient, store: sqlite3.Connection
) -> None:
    body = client.get("/").text
    links = [
        'href="/">Summary',
        'href="/table">Table',
        'href="/board">Board',
        'href="/notes">Notes',
        'href="/goals">Goals',
        'href="/charts">Charts',
    ]
    assert [body.index(link) for link in links] == sorted(body.index(link) for link in links)


def test_goals_list_renders_and_filters_by_status(
    client: TestClient, store: sqlite3.Connection
) -> None:
    active = docs.create_goal(store, title="Ship v1", at=NOW)
    met = docs.create_goal(store, title="Launch v1", at=NOW)
    docs.update_goal(store, met.slug, status="met", at="2026-08-04T12:00:00")

    body = client.get("/goals").text
    assert active.title in body and met.title in body
    all_goals = client.get("/goals", params={"status": ""})
    assert all_goals.status_code == 200
    assert active.title in all_goals.text and met.title in all_goals.text
    assert client.get("/goals", params={"status": "bogus"}).status_code == 422
    body = client.get("/goals", params={"status": "met"}).text
    assert met.title in body and active.title not in body


def test_goals_list_uses_visible_status_filter_and_optional_metadata(
    client: TestClient, store: sqlite3.Connection
) -> None:
    detailed = docs.create_goal(
        store,
        title="Detailed",
        measure="Revenue",
        target="$1m",
        accountability="Pat",
        checkin_cadence="weekly",
        at=NOW,
    )
    plain = docs.create_goal(store, title="Plain", at=NOW)

    body = client.get("/goals").text
    assert '<label for="goal-status">Status</label>' in body
    assert '<select id="goal-status" name="status">' in body
    assert '<option value="">all</option>' in body
    assert 'value="active"' in body and 'value="met"' in body
    assert 'class="goal-list"' in body
    assert f'href="/goals/{detailed.slug}"' in body
    assert "Revenue" in body and "$1m" in body and "Pat" in body and "weekly" in body
    plain_row = body.split(f'href="/goals/{plain.slug}"')[1].split("</li>")[0]
    assert "Revenue" not in plain_row and "Pat" not in plain_row


def test_goal_view_shows_editable_fields_advancing_work_and_only_goal_history(
    client: TestClient, store: sqlite3.Connection
) -> None:
    work = _tree(store)
    goal = docs.create_goal(
        store,
        title="Shared",
        body="Outcome body",
        measure="Revenue",
        target="$1m",
        accountability="Pat",
        checkin_cadence="weekly",
        at=NOW,
    )
    note = docs.create_note(store, title="Shared", body="Old note", at=NOW)
    docs.update_goal(store, goal.slug, status="met", actor="agent:goal", at="2026-08-04T12:00:00")
    docs.update_note(store, note.slug, body="New note", actor="note-actor", at="2026-08-05T12:00:00")
    other_work = _tree(store, project_slug="OTHER", title="Other")
    links_mod.create_link(
        store, work["e"], "advances", goal.slug,
        src_type="item", dst_type="goal", at=NOW,
    )
    links_mod.create_link(
        store, goal.slug, "advances", work["e"],
        src_type="goal", dst_type="item", at=NOW,
    )
    links_mod.create_link(
        store, other_work["e"], "advances", note.slug,
        src_type="item", dst_type="note", at=NOW,
    )

    body = client.get(f"/goals/{goal.slug}").text
    for value in (goal.title, "Outcome body", "Revenue", "$1m", "Pat", "weekly", "met"):
        assert value in body
    assert f'<form class="goal-editor" data-slug="{goal.slug}">' in body
    for name, label in (
        ("title", "Title"),
        ("body", "Body"),
        ("status", "Status"),
        ("measure", "Measure"),
        ("target", "Target"),
        ("accountability", "Accountability"),
        ("checkin_cadence", "Check-in cadence"),
    ):
        assert f'name="{name}"' in body
        assert f">{label}</label>" in body
    assert "Save goal" in body
    assert body.count(f'href="/item/{work["e"]}"') == 1
    assert f'href="/item/{other_work["e"]}"' not in body
    assert '<div class="table-scroll">' in body
    assert 'class="actor actor-agent"' in body
    assert "note-actor" not in body


def test_an_unknown_goal_slug_returns_404(
    client: TestClient, store: sqlite3.Connection
) -> None:
    assert client.get("/goals/nope").status_code == 404
