"""Tests for the table view — the filterable grid over any item selection."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from onigiri import db, items, labels
from onigiri.web import app as web_app

NOW = "2026-08-03T12:00:00"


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


def _tree(conn: sqlite3.Connection) -> dict[str, str]:
    """A project → epic → story → two tasks chain, satisfying the hierarchy
    triggers (a task's parent must be a story, not a project directly)."""
    p = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW).key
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
    items.update_item(store, k["t1"], status="working", at=NOW)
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
    labels.attach(store, k["t1"], "urgent")
    body = client.get("/table", params={"label": "urgent"}).text
    assert k["t1"] in body and k["t2"] not in body


def test_test_status_filter_narrows_results(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], test_status="red", at=NOW)
    body = client.get("/table", params={"test": "red"}).text
    assert k["t1"] in body and k["t2"] not in body


def test_under_filter_narrows_results(
    client: TestClient, store: sqlite3.Connection
) -> None:
    k = _tree(store)
    items.create_item(store, kind="task", title="Loose", project_slug="INBOX", at=NOW)
    body = client.get("/table", params={"under": k["s"]}).text
    assert k["t1"] in body and k["t2"] in body and "Loose" not in body


def test_filters_compose(client: TestClient, store: sqlite3.Connection) -> None:
    k = _tree(store)
    items.update_item(store, k["t1"], status="working", at=NOW)
    items.update_item(store, k["t2"], status="working", at=NOW)
    labels.attach(store, k["t1"], "urgent")
    body = client.get("/table", params={"status": "working", "label": "urgent"}).text
    assert k["t1"] in body and k["t2"] not in body


def test_q_searches_by_title(client: TestClient, store: sqlite3.Connection) -> None:
    k = _tree(store)
    body = client.get("/table", params={"q": "implement"}).text
    assert k["t2"] in body and k["t1"] not in body


def test_q_combines_with_a_filter(client: TestClient, store: sqlite3.Connection) -> None:
    # This exercises the Python-side narrowing path — search first, then
    # filter — rather than list_items' SQL WHERE clauses.
    k = _tree(store)
    items.update_item(store, k["t1"], status="working", at=NOW)
    items.update_item(store, k["t2"], status="working", at=NOW)
    body = client.get("/table", params={"q": "implement", "status": "backlog"}).text
    assert k["t2"] not in body and k["t1"] not in body
    assert "No items match" in body


def test_q_narrows_by_kind_label_and_under(
    client: TestClient, store: sqlite3.Connection
) -> None:
    # Exercises every branch of the search-results narrowing path at once:
    # kind, label, and under all applied on top of a search hit.
    k = _tree(store)
    labels.attach(store, k["t2"], "urgent")
    body = client.get(
        "/table",
        params={"q": "implement", "kind": "task", "label": "urgent", "under": k["s"]},
    ).text
    assert k["t2"] in body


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
    items.create_item(
        store, kind="task", title="<script>alert(1)</script>", project_slug="XSS", at=NOW
    )
    body = client.get("/table").text
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body
