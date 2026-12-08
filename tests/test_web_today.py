"""Today surfaces the work and review reasons without changing their state."""

import re
from datetime import date as real_date

from onigiri import docs, items, labels, links, memory, query
from onigiri.web import views
from test_web_views import client, store, _tree


def change(store, key, **fields):
    return items.update_item(store, key, expected_revision=items.require_item(store, key).revision, **fields)


def section(body, ident):
    return body.split(f'id="{ident}"', 1)[1].split("</section>", 1)[0]


def test_today_separates_work_from_waiting_and_names_the_context(client, store):
    tree = _tree(store)
    change(store, tree["t1"], status="working")
    change(store, tree["t2"], status="waiting", body="Waiting for the revised copy.")
    body = client.get("/").text
    working = section(body, "continue")
    assert "Write tests" in working and "Auth" in working and "Login" in working
    assert tree["t2"] not in working
    waiting = section(body, "waiting")
    assert "Implement" in waiting and "Marked waiting" in waiting
    assert f'/item/{tree["t2"]}' in waiting


def test_work_behind_an_ancestor_or_dependency_is_shown_as_waiting(client, store):
    tree = _tree(store)
    other = _tree(store, project_slug="DOC", title="Documentation")
    change(store, tree["t1"], status="working")
    change(store, tree["t2"], status="working")
    links.create_link(store, other["t1"], "blocks", tree["s"], src_type="item", dst_type="item")
    body = client.get("/?project=AUTH").text
    assert tree["t1"] not in section(body, "continue")
    waiting = section(body, "waiting")
    assert "Blocked by" in waiting and tree["t1"] in waiting
    assert f'/item/{other["t1"]}?project=DOC#context' in waiting
    # A waiting ancestor has the same effect even without a dependency link.
    change(store, other["s"], status="waiting")
    change(store, other["t2"], status="working")
    assert "Parent is waiting: Login" in re.sub(r"<[^>]+>", "", section(client.get("/?project=DOC").text, "waiting"))


def test_attention_names_reviews_checks_and_due_dates_without_duplicate_handoffs(client, store):
    tree = _tree(store)
    change(store, tree["t1"], test_status="red", due="2020-01-01")
    handoff = docs.create_note(store, title="Review the login screen", kind="handoff")
    labels.attach(store, handoff.slug, "review-needed", type_="note")
    for key in (tree["s"], tree["t1"]):
        links.create_link(store, handoff.slug, "relates_to", key, src_type="note", dst_type="item")
    decision = memory.propose(store, project=tree["p"], kind="decision", title="Use shorter sessions",
                              source_type="item", source=tree["s"], excerpt="Login")
    attention = section(client.get("/").text, "needs-attention")
    assert "Check failed" in attention and "Overdue · 2020-01-01" in attention
    assert "Ready for your review" in attention and "Decision needs review" in attention
    assert attention.count(f'href="/notes/{handoff.slug}"') == 1
    assert f'href="/notes/{decision.slug}"' in attention


def test_today_scope_and_reads_do_not_change_work(client, store):
    first = _tree(store)
    other = _tree(store, project_slug="OTHER", title="Other project")
    for tree in (first, other):
        change(store, tree["t1"], status="working", test_status="red")
    before = store.execute("SELECT count(*) FROM event").fetchone()[0]
    body = client.get("/?project=AUTH").text
    main = re.split(r"<main[^>]*>", body, maxsplit=1)[1]
    assert first["t1"] in main and other["t1"] not in main
    assert "Other project" not in main
    assert store.execute("SELECT count(*) FROM event").fetchone()[0] == before
    assert items.require_item(store, first["t1"]).status == "working"


def test_failed_checks_appear_before_stale_parent_activity(client, store):
    tree = _tree(store)
    change(store, tree["s"], status="working", at="2020-01-01T12:00:00")
    change(store, tree["t1"], test_status="red")
    attention = client.get("/").context["attention"]
    assert attention[0]["key"] == tree["t1"]


def test_waiting_classification_does_not_stop_at_200_dependency_edges(client, store):
    tree = _tree(store)
    targets = []
    for n in range(205):
        target = items.create_item(store, kind="task", title=f"Blocked work {n}", parent_key=tree["s"])
        change(store, target.key, status="working")
        links.create_link(store, tree["t1"], "blocks", target.key, src_type="item", dst_type="item")
        targets.append(target.key)
    response = client.get("/")
    assert not response.context["continuing"]
    assert {row["item"].key for row in response.context["waiting"]} == set(targets)


def test_hidden_dropped_blocker_still_prevents_continuing(client, store):
    tree = _tree(store)
    change(store, tree["t1"], status="dropped", at="2020-01-01T12:00:00")
    change(store, tree["t2"], status="working")
    links.create_link(store, tree["t1"], "blocks", tree["t2"], src_type="item", dst_type="item")
    response = client.get("/")
    assert not response.context["continuing"]
    assert tree["t2"] in section(response.text, "waiting")
    assert client.get(f'/item/{tree["t1"]}#context').status_code == 200


def test_today_discloses_bounded_exceptions(client, store, monkeypatch):
    _tree(store)
    original = query.scoped_exceptions

    def truncated(*args, **kwargs):
        result = original(*args, **kwargs)
        result["pending_memories"]["truncated"] = True
        return result

    monkeypatch.setattr(query, "scoped_exceptions", truncated)
    body = client.get("/").text
    assert "More attention items exist" in body
    assert "Nothing needs your attention" not in body
    assert 'class="section-count">0</span>' in section(body, "waiting")


def test_today_keeps_the_full_working_list_beyond_the_brief_limit(client, store):
    tree = _tree(store)
    for n in range(505):
        task = items.create_item(store, kind="task", title=f"Work {n}", parent_key=tree["s"])
        change(store, task.key, status="working")
    body = client.get("/").text
    working = section(body, "continue")
    assert "505" in working and "Show 500 more" in working
    assert len(re.findall(r'class="work-title"', working)) == 505


def test_today_empty_state_has_a_useful_destination(client, store):
    body = client.get("/").text
    assert "<h1>Today</h1>" in body
    assert "Welcome to Onigiri" in body
    assert 'href="/hierarchy"' in section(body, "continue")
    assert "No work marked as working" in body
    assert "Nothing needs your attention" in body


def test_waiting_lists_started_work_and_counts_untouched_children(client, store):
    tree = _tree(store)
    change(store, tree["s"], status="waiting", body="Waiting on design since 2026-12-01.")
    response = client.get("/")
    assert [row["item"].key for row in response.context["waiting"]] == [tree["s"]]
    assert "2 open items inside" in section(response.text, "waiting")


def test_blocked_working_task_keeps_its_working_label(client, store):
    tree = _tree(store)
    change(store, tree["t2"], status="working")
    links.create_link(store, tree["t1"], "blocks", tree["t2"], src_type="item", dst_type="item")
    waiting = section(client.get("/").text, "waiting")
    assert tree["t2"] in waiting and "status-chip status-working" in waiting


def test_due_dates_use_the_local_day(client, store, monkeypatch):
    tree = _tree(store)
    change(store, tree["t1"], due="2030-01-02")
    monkeypatch.setattr(views, "date", type("LocalDate", (), {"today": staticmethod(lambda: real_date(2030, 1, 2))}))
    assert "Due today · 2030-01-02" in section(client.get("/").text, "needs-attention")


def test_decision_review_link_shows_its_context(client, store):
    tree = _tree(store)
    decision = memory.propose(store, project=tree["p"], kind="decision", title="Use shorter sessions",
                              source_type="item", source=tree["s"], excerpt="Login")
    body = client.get(f"/notes/{decision.slug}").text
    assert "Decision review" in body and "proposed" in body
    assert "<blockquote>Login</blockquote>" in body
    assert f'/item/{tree["s"]}' in body
    assert f"oni memory accept {decision.slug} --expected-revision {decision.revision}" in body
