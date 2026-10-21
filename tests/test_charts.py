"""Tests for charts: TOML configs mapped onto Vega-Lite specs over a
read-only connection.

Four things here are load-bearing, each with its own test (see charts.py's
module docstring for the why of each):

1. User SQL is a trust boundary — INSERT/UPDATE/DELETE/ATTACH must all be
   refused, not just one of them.
2. A date-only bucket column must come out with a time-of-day, or every
   daily bar renders a day early west of UTC.
3. The vendor scripts must load vega -> vega-lite -> vega-embed, in that
   order.
4. A chart is embedded as JSON, read with JSON.parse — never interpolated
   into executable JS.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from onigiri import db, items
from onigiri.web import app as web_app
from onigiri.web import charts

NOW = "2026-08-01T00:00:00"


def _write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def _cfg(
    *,
    source: Path,
    sql: str,
    mark: str = "bar",
    encoding: dict[str, object] | None = None,
) -> charts.ChartConfig:
    """A ChartConfig built directly, bypassing TOML parsing — for tests that
    exercise render()'s own validation rather than load()'s."""
    return charts.ChartConfig(
        name=source.stem,
        source=source,
        title="Test chart",
        mark=mark,
        sql=sql,
        encoding=encoding or {"x": {"field": "x", "type": "quantitative"}},
    )


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """A real, on-disk, initialised database — render() opens it read-only
    via a ``file:...?mode=ro`` URI, which requires the file to already
    exist."""
    path = tmp_path / "onigiri.db"
    conn = db.connect(path)
    db.init_schema(conn)
    project = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW)
    epic = items.create_item(conn, kind="epic", title="v1", parent_key=project.key, at=NOW)
    story = items.create_item(conn, kind="story", title="Login", parent_key=epic.key, at=NOW)
    task = items.create_item(conn, kind="task", title="t", parent_key=story.key, at=NOW)
    items.update_item(
        conn, task.key, expected_revision=items.require_item(conn, task.key).revision, status="done", force=True, reason="chart fixture",
        at="2026-08-02T00:00:00",
    )
    conn.close()
    return path


# --------------------------------------------------------------------------
# load(): parsing a directory of TOML files


def test_a_chart_config_becomes_a_vega_lite_spec(tmp_path: Path, db_path: Path) -> None:
    directory = tmp_path / "charts"
    directory.mkdir()
    _write(
        directory,
        "cycle_time.toml",
        """
title = "Cycle time"
mark  = "boxplot"
sql   = "SELECT key, 4.0 AS hours FROM item WHERE kind = 'task'"

[encoding.x]
field = "key"
type  = "nominal"

[encoding.y]
field = "hours"
type  = "quantitative"
""",
    )
    configs = charts.load(directory)
    assert len(configs) == 1
    cfg = configs[0]
    assert cfg.error is None

    spec = charts.render(db_path, cfg)
    assert spec["$schema"] == charts.VL_SCHEMA
    assert spec["title"] == "Cycle time"
    assert spec["mark"] == "boxplot"
    assert spec["encoding"] == cfg.encoding
    assert spec["width"] == "container"
    assert spec["data"]["values"] == [{"key": "AUTH-3", "hours": 4.0}]


def test_an_unknown_mark_is_refused(db_path: Path, tmp_path: Path) -> None:
    cfg = _cfg(source=tmp_path / "bad.toml", sql="SELECT 1 AS x", mark="not-a-real-mark")
    with pytest.raises(charts.ChartError):
        charts.render(db_path, cfg)


def test_a_field_absent_from_the_result_is_refused(db_path: Path, tmp_path: Path) -> None:
    cfg = _cfg(
        source=tmp_path / "bad.toml",
        sql="SELECT 1 AS x",
        encoding={"y": {"field": "not_a_column", "type": "quantitative"}},
    )
    with pytest.raises(charts.ChartError):
        charts.render(db_path, cfg)


def test_malformed_toml_is_reported_but_load_does_not_raise(tmp_path: Path) -> None:
    directory = tmp_path / "charts"
    directory.mkdir()
    path = _write(directory, "broken.toml", "this is not [ valid toml")
    configs = charts.load(directory)
    assert len(configs) == 1
    assert configs[0].error is not None
    assert str(path) in configs[0].error


def test_a_missing_required_key_is_reported_by_name(tmp_path: Path) -> None:
    directory = tmp_path / "charts"
    directory.mkdir()
    path = _write(directory, "no_sql.toml", 'title = "x"\nmark = "bar"\n[encoding]\n')
    configs = charts.load(directory)
    assert len(configs) == 1
    assert configs[0].error is not None
    assert "sql" in configs[0].error
    assert str(path) in configs[0].error


def test_a_broken_config_does_not_hide_a_working_one(tmp_path: Path) -> None:
    directory = tmp_path / "charts"
    directory.mkdir()
    _write(directory, "broken.toml", "not valid toml [[[")
    _write(
        directory,
        "ok.toml",
        'title = "OK"\nmark = "bar"\nsql = "SELECT 1 AS x"\n[encoding.x]\n'
        'field = "x"\ntype = "quantitative"\n',
    )
    configs = sorted(charts.load(directory), key=lambda c: c.name)
    assert len(configs) == 2
    broken, ok = configs
    assert broken.error is not None
    assert ok.error is None


def test_a_missing_directory_yields_no_charts(tmp_path: Path) -> None:
    assert charts.load(tmp_path / "does-not-exist") == []


# --------------------------------------------------------------------------
# render(): the trust boundary


def test_chart_sql_cannot_write(db_path: Path, tmp_path: Path) -> None:
    # The guard is the read-only connection (plus an authorizer for ATTACH,
    # which mode=ro alone does not stop) — not a regex on the SQL string.
    other_db = tmp_path / "other.db"
    for statement in (
        "INSERT INTO item (key, kind, path, title, created_at, updated_at)"
        " VALUES ('X','task','X','x','2026-01-01','2026-01-01')",
        "UPDATE item SET title = 'x'",
        "DELETE FROM item",
        f"ATTACH DATABASE '{other_db}' AS x",
    ):
        cfg = _cfg(source=tmp_path / "hostile.toml", sql=statement)
        with pytest.raises(charts.ChartError):
            charts.render(db_path, cfg)


def test_a_readable_select_still_works_through_the_same_guard(db_path: Path, tmp_path: Path) -> None:
    cfg = _cfg(
        source=tmp_path / "fine.toml", sql="SELECT key AS x FROM item WHERE kind = 'task'"
    )
    spec = charts.render(db_path, cfg)
    assert spec["data"]["values"] == [{"x": "AUTH-3"}]


@pytest.mark.parametrize(
    ("sql", "field"),
    (
        ("SELECT claim_token AS x FROM item WHERE key = 'AUTH-3'", "x"),
        ("SELECT * FROM item WHERE key = 'AUTH-3'", "key"),
        ("SELECT i.claim_token AS x FROM item AS i WHERE key = 'AUTH-3'", "x"),
        ("SELECT claim_token || '' AS x FROM item WHERE key = 'AUTH-3'", "x"),
    ),
)
def test_chart_sql_cannot_read_claim_tokens(
    db_path: Path, tmp_path: Path, sql: str, field: str
) -> None:
    conn = db.connect(db_path)
    token = items.claim(
        conn, "AUTH-3", expected_revision=items.require_item(conn, "AUTH-3").revision, owner="agent:chart", session="chart-test", at=NOW
    ).claim_token
    conn.close()

    with pytest.raises(charts.ChartError) as exc_info:
        charts.render(
            db_path,
            _cfg(
                source=tmp_path / "private.toml",
                sql=sql,
                encoding={"x": {"field": field, "type": "nominal"}},
            ),
        )

    assert token not in str(exc_info.value)


# --------------------------------------------------------------------------
# Date-only buckets


def test_daily_buckets_serialize_as_local_midnight(
    monkeypatch: pytest.MonkeyPatch, db_path: Path, tmp_path: Path
) -> None:
    # Run under a non-UTC zone: date-only ISO parses as UTC midnight in JS,
    # rendering every bar a day early in America/Denver.
    monkeypatch.setenv("TZ", "America/Denver")
    time.tzset()
    try:
        cfg = _cfg(
            source=tmp_path / "weekly.toml",
            sql="SELECT date('2026-08-01') AS day",
            encoding={"x": {"field": "day", "type": "temporal"}},
        )
        spec = charts.render(db_path, cfg)
        assert spec["data"]["values"][0]["day"] == "2026-08-01T00:00:00"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_a_full_datetime_is_left_alone(db_path: Path, tmp_path: Path) -> None:
    cfg = _cfg(
        source=tmp_path / "already_datetime.toml",
        sql="SELECT '2026-08-01T00:00:00' AS ts",
        encoding={"x": {"field": "ts", "type": "temporal"}},
    )
    spec = charts.render(db_path, cfg)
    assert spec["data"]["values"][0]["ts"] == "2026-08-01T00:00:00"


# --------------------------------------------------------------------------
# load_all(): package examples + user overlay


def test_load_all_ships_three_examples(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    configs = charts.load_all()
    assert len(configs) == 3
    assert all(cfg.error is None for cfg in configs)


def test_a_user_config_shadows_a_shipped_example_by_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    user_dir = charts.user_dir()
    user_dir.mkdir(parents=True)
    shipped_name = charts.load(charts.EXAMPLES_DIR)[0].name
    _write(
        user_dir,
        f"{shipped_name}.toml",
        'title = "Overridden"\nmark = "bar"\nsql = "SELECT 1 AS x"\n'
        "[encoding.x]\nfield = \"x\"\ntype = \"quantitative\"\n",
    )
    configs = {cfg.name: cfg for cfg in charts.load_all()}
    assert len(configs) == 3
    assert configs[shipped_name].title == "Overridden"


def test_a_user_only_config_is_added_alongside_the_examples(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    user_dir = charts.user_dir()
    user_dir.mkdir(parents=True)
    _write(
        user_dir,
        "mine.toml",
        'title = "Mine"\nmark = "bar"\nsql = "SELECT 1 AS x"\n'
        "[encoding.x]\nfield = \"x\"\ntype = \"quantitative\"\n",
    )
    configs = charts.load_all()
    assert len(configs) == 4
    assert "mine" in {cfg.name for cfg in configs}


# --------------------------------------------------------------------------
# The /charts view


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))  # isolate charts.user_dir() too
    conn = db.connect(tmp_path / "onigiri.db")
    db.init_schema(conn)
    yield conn
    conn.close()


@pytest.fixture()
def client(store: sqlite3.Connection) -> TestClient:
    return TestClient(web_app.create_app(), base_url="http://127.0.0.1:8766")


def test_charts_page_renders_with_the_shipped_examples(client: TestClient) -> None:
    response = client.get("/charts")
    assert response.status_code == 200


def test_the_vega_scripts_load_in_dependency_order(client: TestClient) -> None:
    body = client.get("/charts").text
    assert (
        body.index("vega.min.js")
        < body.index("vega-lite.min.js")
        < body.index("vega-embed.min.js")
    )


def test_a_chart_is_embedded_as_json_not_executable_js(client: TestClient) -> None:
    body = client.get("/charts").text
    assert 'type="application/json"' in body


def test_a_hostile_label_cannot_break_out_of_the_json_script_block(
    db_path: Path, tmp_path: Path
) -> None:
    """A label carrying `</script>` must not end the JSON block early.

    Built through a config whose SQL actually selects the hostile text. The
    earlier version of this test went through the three shipped charts, none
    of which select a title — so the payload never reached `data.values` and
    the test passed even with the escaping removed entirely.
    """
    from jinja2 import Environment

    payload = "</script><script>window.__pwned=1</script>"
    conn = db.connect(db_path)
    conn.execute("UPDATE item SET title = ? WHERE key = 'AUTH-3'", (payload,))
    conn.commit()
    conn.close()

    cfg = _cfg(
        source=tmp_path / "hostile.toml",
        sql="SELECT title AS label, 1 AS n FROM item WHERE key = 'AUTH-3'",
        encoding={"x": {"field": "label", "type": "nominal"},
                  "y": {"field": "n", "type": "quantitative"}},
    )
    spec = charts.render(db_path, cfg)

    # If the payload is not actually in the data, this test proves nothing.
    assert spec["data"]["values"][0]["label"] == payload

    rendered = Environment(autoescape=True).from_string(
        '<script type="application/json">{{ spec | tojson }}</script>'
    ).render(spec=spec)
    assert "</script><script>window.__pwned" not in rendered
    assert "\\u003c" in rendered.lower()


def test_a_broken_user_config_does_not_take_down_the_page(
    client: TestClient, tmp_path: Path
) -> None:
    user_dir = charts.user_dir()
    user_dir.mkdir(parents=True, exist_ok=True)
    _write(user_dir, "broken.toml", "not [ valid toml")
    response = client.get("/charts")
    assert response.status_code == 200
    assert "broken" in response.text or "not" in response.text
