import json

import pytest

from onigiri import cli


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    return tmp_path


def _seed(stories: int = 1) -> None:
    cli.main(["add", "--kind", "project", "--title", "Auth", "--slug", "AUTH"])
    cli.main(["add", "--kind", "epic", "--title", "v1", "--parent", "AUTH"])
    for n in range(stories):
        cli.main(["add", "--kind", "story", "--title", f"godot {n}", "--parent", "AUTH-1"])


def test_recall_json_shape(home, capsys) -> None:
    _seed()
    capsys.readouterr()
    assert cli.main(["recall", "godot", "--project", "AUTH", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert list(out) == ["project", "query", "terms", "hits", "recent",
                         "hits_truncated", "recent_truncated", "more"]
    assert out["terms"] == ["godot"] and out["hits"][0]["kind"] == "story"
    assert set(out["hits"][0]) == {"kind", "ident", "title", "status", "snippet", "updated_at"}


def test_recall_human_output_states_truncation(home, capsys) -> None:
    _seed(9)
    capsys.readouterr()
    assert cli.main(["recall", "godot", "--project", "AUTH"]) == 0
    assert "More: oni search" in capsys.readouterr().out


def test_recall_limit_overrides_hit_limit(home, capsys) -> None:
    _seed(4)
    capsys.readouterr()
    assert cli.main(["recall", "godot", "--project", "AUTH", "--limit", "2", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["hits"]) == 2 and out["hits_truncated"]


@pytest.mark.parametrize("limit", ["0", "51", "x"])
def test_recall_rejects_out_of_range_limit(home, limit) -> None:
    _seed()
    assert cli.main(["recall", "godot", "--project", "AUTH", "--limit", limit]) == 2


def test_recall_requires_project(home) -> None:
    _seed()
    assert cli.main(["recall", "godot"]) == 2


def test_recall_unknown_project_is_a_user_error(home, capsys) -> None:
    _seed()
    capsys.readouterr()
    assert cli.main(["recall", "godot", "--project", "NOPE", "--json"]) == 2
    assert "no project 'NOPE'" in capsys.readouterr().out
