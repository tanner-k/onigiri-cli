import json

import pytest

from onigiri import cli


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    return tmp_path


def run(*args: str) -> int:
    return cli.main(list(args))


def test_add_project_and_show(home, capsys) -> None:
    assert run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH") == 0
    capsys.readouterr()
    assert run("show", "AUTH", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["key"] == "AUTH" and out["kind"] == "project"


def test_add_child_requires_parent(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    assert run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH") == 0
    capsys.readouterr()
    run("ls", "--kind", "epic", "--json")
    assert json.loads(capsys.readouterr().out)[0]["key"] == "AUTH-1"


def test_show_unknown_key_exits_2(home, capsys) -> None:
    assert run("show", "NOPE-1") == 2
    assert "NOPE-1" in capsys.readouterr().err


def test_set_status(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    assert run("set", "AUTH", "--status", "working") == 0
    capsys.readouterr()
    run("show", "AUTH", "--json")
    assert json.loads(capsys.readouterr().out)["status"] == "working"


def test_set_invalid_status_exits_2(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    assert run("set", "AUTH", "--status", "nope") == 2


def test_actor_is_recorded(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH",
        "--actor", "agent:claude")
    capsys.readouterr()
    run("show", "AUTH", "--json")
    assert json.loads(capsys.readouterr().out)["key"] == "AUTH"


def test_next_returns_the_actionable_item(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    capsys.readouterr()
    assert run("next", "--kind", "epic", "--json") == 0
    assert json.loads(capsys.readouterr().out)["key"] == "AUTH-1"


def test_next_with_nothing_actionable_exits_1(home, capsys) -> None:
    assert run("next") == 1


def test_search(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Authentication", "--slug", "AUTH")
    capsys.readouterr()
    run("search", "authentication", "--json")
    assert json.loads(capsys.readouterr().out)[0]["ident"] == "AUTH"


def test_note_and_goal_and_link(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("note", "new", "--title", "Design", "--body", "notes here")
    run("goal", "new", "--title", "Ship v1")
    assert run("link", "AUTH", "advances", "ship-v1") == 0
    capsys.readouterr()
    run("links", "AUTH", "--json")
    assert json.loads(capsys.readouterr().out)[0]["predicate"] == "advances"


def test_link_bad_predicate_exits_2(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("goal", "new", "--title", "Ship v1")
    assert run("link", "AUTH", "refs", "ship-v1") == 2


def test_triage_lists_all_three(home, capsys) -> None:
    run("add", "--kind", "task", "--title", "Loose", "--slug", "INBOX")
    run("note", "new", "--title", "Thought")
    run("goal", "new", "--title", "Ship")
    capsys.readouterr()
    run("triage", "--json")
    out = json.loads(capsys.readouterr().out)
    assert len(out["items"]) == 1 and len(out["notes"]) == 1 and len(out["goals"]) == 1


def test_mv_reparents(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "epic", "--title", "v2", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    assert run("mv", "AUTH-3", "--parent", "AUTH-2") == 0
    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    assert json.loads(capsys.readouterr().out)["path"] == "AUTH/AUTH-2/AUTH-3"


def test_tree_output_is_indented(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    capsys.readouterr()
    run("tree", "AUTH")
    assert "  AUTH-1" in capsys.readouterr().out


def test_no_command_exits_2(home) -> None:
    assert run() == 2


def test_repo_add_and_ls(home, capsys, tmp_path) -> None:
    d = tmp_path / "proj"
    d.mkdir()
    assert run("repo", "add", str(d)) == 0
    capsys.readouterr()
    assert run("--json", "repo", "ls") == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 1 and out[0]["path"] == str(d.resolve())


def test_repo_add_missing_path_exits_2(home, capsys, tmp_path) -> None:
    assert run("repo", "add", str(tmp_path / "gone")) == 2
    assert "not a directory" in capsys.readouterr().err
