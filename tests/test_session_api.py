"""The terminal transport is private to an authenticated desktop window."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from onigiri import db, items
from onigiri.web.app import DesktopSession, create_app

ORIGIN = "http://127.0.0.1:8766"


class Manager:
    """Process boundary; transport tests never launch a user's real agent."""

    def __init__(self):
        self.calls = []
        self.closed = False

    def capabilities(self):
        return {"providers": [{"id": "claude", "available": True}]}

    def list(self, scope=None):
        self.calls.append(("list", scope))
        return [{"id": "run-1", "item_key": scope or "APP", "status": "running"}]

    def create(self, item_key, provider, **kwargs):
        self.calls.append(("create", item_key, provider, kwargs))
        return {"id": "run-1", "item_key": item_key, "provider": provider}

    def get(self, session_id):
        if session_id == "missing":
            raise KeyError(session_id)
        return {"id": session_id, "status": "running"}

    def output(self, session_id, after=0):
        self.calls.append(("output", session_id, after))
        return {"data": "\x1b[32mhello\x1b[0m", "cursor": 17, "reset": False,
                "session": self.get(session_id)}

    def write(self, session_id, data):
        self.calls.append(("input", session_id, data))
        if session_id == "stopped":
            raise RuntimeError("Session is stopped; resume it first")

    def resize(self, session_id, cols, rows):
        self.calls.append(("resize", session_id, cols, rows))

    def stop(self, session_id):
        self.calls.append(("stop", session_id))
        return {"id": session_id, "status": "stopped"}

    def resume(self, session_id):
        self.calls.append(("resume", session_id))
        return {"id": session_id, "status": "running"}

    def focus(self, session_id, task_key):
        if task_key == "OTHER-1":
            raise ValueError("Task must be within the attached scope")
        self.calls.append(("focus", session_id, task_key))
        return {"id": session_id, "task_key": task_key}

    def shutdown(self):
        self.closed = True


@pytest.fixture()
def manager(tmp_path: Path):
    conn = db.connect(tmp_path / "onigiri.db")
    db.init_schema(conn)
    project = items.create_item(conn, kind="project", title="App", project_slug="APP")
    epic = items.create_item(conn, kind="epic", title="Release", parent_key=project.key)
    story = items.create_item(conn, kind="story", title="Terminal", parent_key=epic.key)
    items.create_item(conn, kind="task", title="Resize", parent_key=story.key)
    items.create_item(conn, kind="project", title="Other", project_slug="OTHER")
    conn.close()
    return Manager()


@pytest.fixture()
def client(manager):
    session = DesktopSession()
    with TestClient(create_app(desktop=session, agent_sessions=manager),
                    base_url=ORIGIN, follow_redirects=False) as client:
        assert client.get(session.bootstrap_path()).status_code == 303
        yield client


def test_plain_browser_cannot_expose_terminal_processes(manager):
    with pytest.raises(ValueError, match="desktop"):
        create_app(agent_sessions=manager)
    plain = TestClient(create_app(), base_url=ORIGIN)
    assert plain.get("/api/sessions").status_code == 404
    assert plain.post("/api/sessions", json={"item_key": "APP", "provider": "claude"},
                      headers={"Origin": ORIGIN}).status_code == 404
    assert manager.calls == []


@pytest.mark.parametrize("path", ["/api/sessions", "/api/sessions/capabilities",
                                  "/api/sessions/run-1/output", "/api/sessions/options"])
def test_session_reads_require_authentication(manager, path):
    client = TestClient(create_app(desktop=DesktopSession(), agent_sessions=manager),
                        base_url=ORIGIN)
    assert client.get(path).status_code == 403
    assert manager.calls == []


@pytest.mark.parametrize("headers", [{}, {"Origin": "https://evil.test"},
                                     {"Origin": "null"}])
def test_terminal_input_requires_own_origin(client, manager, headers):
    response = client.post("/api/sessions/run-1/input", json={"data": "whoami\r"},
                           headers=headers)
    assert response.status_code == 403
    assert manager.calls == []


def test_launch_input_resize_stop_and_resume_are_explicit(client, manager):
    headers = {"Origin": ORIGIN}
    response = client.post("/api/sessions", json={"item_key": "APP-2", "provider": "codex",
                                                "prompt": "Plan the feature"}, headers=headers)
    assert response.status_code == 201
    assert manager.calls[-1] == ("create", "APP-2", "codex",
                                {"cwd": None, "prompt": "Plan the feature", "task_key": None})
    assert client.post("/api/sessions/run-1/input", json={"data": "hello\r"},
                       headers=headers).status_code == 200
    assert client.post("/api/sessions/run-1/resize", json={"cols": 120, "rows": 30},
                       headers=headers).status_code == 200
    for action in ("stop", "resume"):
        assert client.post(f"/api/sessions/run-1/{action}", json={}, headers=headers).status_code == 200
    assert manager.calls[-4:] == [("input", "run-1", "hello\r"),
                                 ("resize", "run-1", 120, 30), ("stop", "run-1"),
                                 ("resume", "run-1")]


def test_output_is_literal_json_and_never_cached(client, manager):
    response = client.get("/api/sessions/run-1/output?after=5")
    assert response.status_code == 200
    assert response.json()["data"] == "\x1b[32mhello\x1b[0m"
    assert response.headers["cache-control"] == "no-store"
    assert manager.calls == [("output", "run-1", 5)]


@pytest.mark.parametrize("path,body", [
    ("/api/sessions", {"item_key": "APP", "provider": "unknown"}),
    ("/api/sessions", {"item_key": "APP", "provider": "shell", "prompt": "touch unexpected"}),
    ("/api/sessions", {"item_key": "APP", "provider": "claude", "command": "rm"}),
    ("/api/sessions/run-1/input", {"data": "x" * 65537}),
    ("/api/sessions/run-1/resize", {"cols": 0, "rows": 20}),
    ("/api/sessions/run-1/resize", {"cols": True, "rows": 20}),
    ("/api/sessions/run-1/resize", {"cols": 100, "rows": 10000}),
])
def test_transport_validates_boundaries(client, manager, path, body):
    assert client.post(path, json=body, headers={"Origin": ORIGIN}).status_code == 422
    assert manager.calls == []


def test_missing_and_stopped_sessions_have_actionable_errors(client):
    assert client.get("/api/sessions/missing").status_code == 404
    response = client.post("/api/sessions/stopped/input", json={"data": "x"},
                           headers={"Origin": ORIGIN})
    assert response.status_code == 409
    assert "resume" in response.json()["error"]
    assert client.get("/api/sessions/run-1/output?after=-1").status_code == 422


def test_scope_filters_and_options_include_parent_and_children(client, manager):
    response = client.get("/api/sessions?scope=APP-1")
    assert response.status_code == 200
    assert manager.calls == [("list", "APP-1")]
    options = client.get("/api/sessions/options?scope=APP-1").json()["items"]
    assert {item["key"] for item in options} == {"APP-1", "APP-2", "APP-3"}
    assert all("repo_path" in item for item in options)
    assert client.get("/api/sessions/options?scope=unknown").status_code == 404


def test_focus_records_task_and_reports_out_of_scope_error(client, manager):
    response = client.post("/api/sessions/run-1/focus", json={"task_key": "APP-3"},
                           headers={"Origin": ORIGIN})
    assert response.status_code == 200
    assert manager.calls == [("focus", "run-1", "APP-3")]
    response = client.post("/api/sessions/run-1/focus", json={"task_key": "OTHER-1"},
                           headers={"Origin": ORIGIN})
    assert response.status_code == 422


def test_server_shutdown_stops_owned_sessions(manager):
    with TestClient(create_app(desktop=DesktopSession(), agent_sessions=manager), base_url=ORIGIN):
        assert not manager.closed
    assert manager.closed


def test_session_page_carries_hierarchy_scope_for_launch(client):
    response = client.get("/sessions?scope=APP-2&project=APP")
    assert response.status_code == 200
    assert response.context["initial_scope"] == "APP-2"
    assert {item["key"] for item in response.context["session_items"]} == {
        "APP", "APP-1", "APP-2", "APP-3"}
    assert client.get("/sessions?scope=MISSING").status_code == 404
    assert client.get("/sessions?scope=OTHER&project=APP").status_code == 404
    assert all(name != "scope" for name, value in response.context["project_filters"])


def test_session_page_requires_desktop(manager):
    plain = TestClient(create_app(), base_url=ORIGIN)
    assert plain.get("/sessions").status_code == 404


@pytest.mark.parametrize("read_only", [True, False])
def test_request_connection_can_enter_and_exit_on_different_workers(manager, read_only):
    # FastAPI's sync dependency enter, handler and teardown can use different workers.
    from onigiri.web.app import _open

    connection = _open(read_only=read_only)
    with ThreadPoolExecutor(max_workers=1) as worker:
        assert worker.submit(lambda: connection.execute("SELECT key FROM item WHERE key='APP'").fetchone()[0]).result() == "APP"
        worker.submit(connection.close).result()


def test_shell_launch_has_same_authenticated_explicit_transport(client, manager):
    response = client.post('/api/sessions', json={'item_key': 'APP', 'provider': 'shell'}, headers={'Origin': ORIGIN})
    assert response.status_code == 201
    assert manager.calls[-1] == ('create', 'APP', 'shell', {'cwd': None, 'prompt': '', 'task_key': None})
