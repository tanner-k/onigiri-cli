"""Offline session controls belong only to the authenticated desktop app."""
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from onigiri import db, items
from onigiri.web import app as web_app, views


@pytest.fixture()
def session_ui(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    conn = db.connect(tmp_path / "onigiri.db")
    db.init_schema(conn)
    items.create_item(conn, kind="project", title="Product <planning>", project_slug="PLAN")
    conn.close()
    app = web_app.create_app()
    return app, TestClient(app, base_url="http://127.0.0.1:8766")


def test_ordinary_server_does_not_offer_terminal_controls(session_ui):
    _, client = session_ui
    html = client.get("/item/PLAN").text
    assert 'id="terminal-drawer"' not in html
    assert 'href="/sessions' not in html
    assert "/static/sessions.js" not in html


def test_desktop_has_global_terminal_launch_and_item_scope(session_ui):
    app, client = session_ui
    app.state.agent_sessions = object()
    html = client.get("/item/PLAN").text
    assert 'id="terminal-drawer"' in html
    assert 'href="/sessions?scope=PLAN"' in html
    assert "Product planning" in html
    assert 'id="session-launch"' in html
    assert 'id="terminal-height"' not in html
    assert 'id="terminal-reopen"' not in html
    for asset in ("sessions.js", "sessions.css", "vendor/xterm.js", "vendor/xterm.css", "vendor/addon-fit.js"):
        assert f"/static/{asset}" in html
        response = client.get(f"/static/{asset}")
        assert response.status_code == 200
        assert len(response.content) > 100


def test_session_page_has_safe_scoped_launch_and_saved_sessions(session_ui, tmp_path):
    app, _ = session_ui
    app.state.agent_sessions = object()
    request = Request({"type": "http", "method": "GET", "path": "/sessions", "headers": [], "query_string": b"", "app": app})
    conn = db.connect(tmp_path / "onigiri.db")
    context = views.project_context(request, conn, None)
    conn.close()
    html = web_app.templates.get_template("sessions.html").render(
        request=request, **context, initial_scope="PLAN",
        session_items=[{"key": "PLAN", "title": "Product <planning>", "kind": "project", "path": "PLAN", "repo_path": "/tmp/project"}],
    )
    assert "Product &lt;planning&gt;" in html
    assert 'id="session-launch"' in html
    assert html.count('id="session-launch"') == 1
    assert 'id="session-list"' in html
    assert 'name="item_key"' in html
    assert 'name="cwd"' in html
    assert "Current task focus" in html
    assert "Attachment" in html
    assert "Open with" in html
    assert 'id="session-prompt-field"' in html
    assert 'id="session-prompt"' in html
    assert "remembered" in html.lower()
    assert "Product planning" in html


def test_xterm_assets_include_upstream_license():
    vendor = web_app.STATIC / "vendor"
    for name in ("xterm.js", "xterm.css", "addon-fit.js"):
        assert (vendor / name).stat().st_size > 1000
    license_text = (vendor / "xterm-LICENSE").read_text()
    assert "Permission is hereby granted" in license_text
    assert "xterm.js" in license_text


def test_selected_projects_scope_the_session_page(session_ui):
    app, client = session_ui
    app.state.agent_sessions = object()
    response = client.get("/sessions?project=PLAN")
    assert response.status_code == 200
    assert "data-projects='[\"PLAN\"]'" in response.text
    assert '<option value="">Selected projects</option>' in response.text


def test_item_launch_keeps_the_selected_project_view(session_ui):
    app, client = session_ui
    app.state.agent_sessions = object()
    html = client.get("/item/PLAN?project=PLAN").text
    assert 'href="/sessions?scope=PLAN&amp;project=PLAN"' in html
