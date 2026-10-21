import json
from typing import Any

import pytest

from onigiri import cli, config, db

BODY = "Sessions expire after 30 minutes."
RECORD = ["memory", "record", "--project", "AUTH", "--kind", "decision",
          "--title", "Rotate refresh tokens", "--excerpt", "ship it", "--session", "S1"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    return tmp_path


def _seed() -> None:
    cli.main(["add", "--kind", "project", "--title", "Auth", "--slug", "AUTH"])
    cli.main(["add", "--kind", "epic", "--title", "v1", "--parent", "AUTH"])
    cli.main(["add", "--kind", "story", "--title", "Sessions", "--parent", "AUTH-1",
              "--body", BODY])


def _run(capsys, *argv: str) -> tuple[int, Any]:
    """Run ``oni``; return the exit code and the parsed JSON (or raw text) it printed."""
    capsys.readouterr()
    code = cli.main(list(argv))
    out = capsys.readouterr().out
    try:
        return code, json.loads(out)
    except json.JSONDecodeError:
        return code, out


def test_record_json(home, capsys) -> None:
    _seed()

    code, out = _run(capsys, *RECORD, "--applies-to", "AUTH-2", "--actor", "agent:claude",
                     "--json")

    assert code == 0
    assert (out["state"], out["capture"], out["scope"]) == ("current", "chat-approved", "AUTH-2")
    assert out["created_by"] == "agent:claude"


def test_record_missing_session_is_exit_2(home, capsys) -> None:
    _seed()
    argv = RECORD[: RECORD.index("--session")]

    code, out = _run(capsys, *argv, "--json")

    assert code == 2 and "--session" in out["error"]


def test_record_blank_excerpt_json_error(home, capsys) -> None:
    _seed()
    argv = [*RECORD[: RECORD.index("--excerpt")], "--excerpt", "", *RECORD[-2:]]

    code, out = _run(capsys, *argv, "--json")

    assert code == 2 and "--excerpt" in out["error"]


def test_record_rejects_unknown_kind(home, capsys) -> None:
    _seed()
    argv = [*RECORD[:4], "--kind", "idea", *RECORD[6:]]

    code, out = _run(capsys, *argv, "--json")

    assert code == 2 and "idea" in out["error"]


def test_propose_item_source(home, capsys) -> None:
    _seed()

    code, out = _run(capsys, "memory", "propose", "--project", "AUTH", "--kind", "constraint",
                     "--title", "Sessions are short", "--source", "item:AUTH-2",
                     "--excerpt", BODY, "--json")

    assert code == 0
    assert (out["state"], out["source"], out["session"]) == ("proposed", "AUTH-2", None)


def test_propose_goal_source_rejected(home, capsys) -> None:
    _seed()
    _, goal = _run(capsys, "goal", "new", "--title", "Ship it", "--json")

    code, out = _run(capsys, "memory", "propose", "--project", "AUTH", "--kind", "lesson",
                     "--title", "x", "--source", f"goal:{goal['slug']}", "--excerpt", "Ship",
                     "--json")

    assert code == 2 and "item or a note" in out["error"]


def test_show_human_includes_evidence(home, capsys) -> None:
    _seed()
    _, made = _run(capsys, *RECORD, "--body", "Short tokens limit exposure.", "--json")

    code, text = _run(capsys, "memory", "show", made["slug"])

    assert code == 0
    first, *rest = text.splitlines()
    assert first == f"{made['slug']}  current    r1  Rotate refresh tokens"
    assert 'excerpt: "ship it"' in rest
    assert "source: chat session S1" in rest
    assert "applies to: project-wide" in rest
    assert text.endswith("\n\nShort tokens limit exposure.\n")


def test_show_marks_stale_source_and_scope(home, capsys) -> None:
    _seed()
    _, made = _run(capsys, "memory", "propose", "--project", "AUTH", "--kind", "constraint",
                   "--title", "Sessions are short", "--applies-to", "AUTH-2",
                   "--source", "item:AUTH-2", "--excerpt", BODY, "--json")
    cli.main(["set", "AUTH-2", "--body", "changed", "--expected-revision", "1"])

    _, text = _run(capsys, "memory", "show", made["slug"])

    assert "applies to: AUTH-2" in text
    assert "source: item:AUTH-2 (stale)" in text


def test_show_unknown_slug_is_exit_2(home, capsys) -> None:
    _seed()

    code, out = _run(capsys, "memory", "show", "nope", "--json")

    assert code == 2 and "no memory" in out["error"]


def test_record_applies_to_project_key_is_project_wide(home, capsys) -> None:
    _seed()

    code, out = _run(capsys, *RECORD, "--applies-to", "AUTH", "--json")
    _, text = _run(capsys, "memory", "show", out["slug"])

    assert code == 0 and out["scope"] is None
    assert "applies to: project-wide" in text


def _delete(table: str, column: str, value: str) -> None:
    conn = db.connect(config.db_path())
    conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (value,))
    conn.commit()
    conn.close()


def test_show_deleted_item_source(home, capsys) -> None:
    _seed()
    _, made = _run(capsys, "memory", "propose", "--project", "AUTH", "--kind", "constraint",
                   "--title", "Sessions are short", "--source", "item:AUTH-2",
                   "--excerpt", BODY, "--json")
    _delete("item", "key", "AUTH-2")

    code, text = _run(capsys, "memory", "show", made["slug"])

    assert code == 0 and "source: item (deleted) (stale)" in text


def test_show_deleted_note_source(home, capsys) -> None:
    _seed()
    _, spec = _run(capsys, "note", "new", "--title", "Spec", "--body", BODY, "--json")
    cli.main(["link", f"note:{spec['slug']}", "documents", "item:AUTH"])
    _, made = _run(capsys, "memory", "propose", "--project", "AUTH", "--kind", "constraint",
                   "--title", "Sessions are short", "--source", f"note:{spec['slug']}",
                   "--excerpt", BODY, "--json")
    _delete("note", "slug", spec["slug"])

    code, text = _run(capsys, "memory", "show", made["slug"])

    assert code == 0 and "source: note (deleted) (stale)" in text


def _propose(capsys) -> dict[str, Any]:
    _, out = _run(capsys, "memory", "propose", "--project", "AUTH", "--kind", "constraint",
                  "--title", "Sessions are short", "--source", "item:AUTH-2",
                  "--excerpt", BODY, "--json")
    return out


def test_accept_requires_expected_revision(home, capsys) -> None:
    _seed()
    made = _propose(capsys)

    code, _ = _run(capsys, "memory", "accept", made["slug"])

    assert code == 2


def test_accept_json(home, capsys) -> None:
    _seed()
    made = _propose(capsys)

    code, out = _run(capsys, "memory", "accept", made["slug"], "--expected-revision", "1",
                     "--actor", "human:tanner", "--json")

    assert code == 0
    assert (out["state"], out["revision"], out["reviewed_by"]) == ("current", 2, "human:tanner")


def test_reject_then_show_state(home, capsys) -> None:
    _seed()
    made = _propose(capsys)

    code, line = _run(capsys, "memory", "reject", made["slug"], "--expected-revision", "1")
    _, text = _run(capsys, "memory", "show", made["slug"])

    assert code == 0 and line.strip() == f"{made['slug']}  rejected   r2  Sessions are short"
    assert text.splitlines()[0] == line.strip()
    assert any(row.startswith("reviewed ") for row in text.splitlines())


def test_replace_prints_the_new_memory(home, capsys) -> None:
    _seed()
    _, made = _run(capsys, *RECORD, "--json")

    code, out = _run(capsys, "memory", "replace", made["slug"], "--expected-revision", "1",
                     "--title", "Rotate on every use", "--body", "Replay risk.",
                     "--excerpt", "use it", "--session", "S2", "--json")
    _, old = _run(capsys, "memory", "show", made["slug"], "--json")

    assert code == 0
    assert (out["state"], out["revision"], out["title"]) == ("current", 1, "Rotate on every use")
    assert out["slug"] != made["slug"] and out["body"] == "Replay risk."
    assert old["state"] == "superseded"


def test_replace_stale_revision_json_error(home, capsys) -> None:
    _seed()
    _, made = _run(capsys, *RECORD, "--json")

    code, out = _run(capsys, "memory", "replace", made["slug"], "--expected-revision", "7",
                     "--title", "Rotate on every use", "--excerpt", "use it",
                     "--session", "S2", "--json")

    assert code == 2 and "stale expected_revision" in out["error"]


def test_replace_requires_excerpt_and_session(home, capsys) -> None:
    _seed()
    _, made = _run(capsys, *RECORD, "--json")

    code, _ = _run(capsys, "memory", "replace", made["slug"], "--expected-revision", "1",
                   "--title", "Rotate on every use")

    assert code == 2



def _ls_seed(capsys) -> dict[str, dict[str, Any]]:
    """AUTH with one proposed and one current memory, and BILL with one current memory."""
    _seed()
    cli.main(["add", "--kind", "project", "--title", "Billing", "--slug", "BILL"])
    made = {"proposed": _propose(capsys), "current": _run(capsys, *RECORD, "--json")[1]}
    _, made["billing"] = _run(capsys, *RECORD[:3], "BILL", *RECORD[4:], "--json")
    return made


def test_ls_state_filter_json(home, capsys) -> None:
    made = _ls_seed(capsys)

    code, out = _run(capsys, "memory", "ls", "--project", "AUTH", "--state", "proposed", "--json")
    _, live = _run(capsys, "memory", "ls", "--project", "AUTH", "--state", "live", "--json")

    assert code == 0 and out["truncated"] is False
    assert [m["slug"] for m in out["memories"]] == [made["proposed"]["slug"]]
    assert out["memories"][0]["state"] == "proposed"
    assert [m["slug"] for m in live["memories"]] == [made["current"]["slug"]]


def test_ls_without_project_lists_all_projects(home, capsys) -> None:
    made = _ls_seed(capsys)

    code, out = _run(capsys, "memory", "ls", "--json")

    assert code == 0
    assert {m["slug"] for m in out["memories"]} == {m["slug"] for m in made.values()}
    assert {m["project"] for m in out["memories"]} == {"AUTH", "BILL"}


def test_ls_unknown_project_exit_2(home, capsys) -> None:
    _seed()

    code, out = _run(capsys, "memory", "ls", "--project", "NOPE", "--json")

    assert code == 2 and "NOPE" in out["error"]


def test_ls_human_lines_and_truncation(home, capsys) -> None:
    made = _ls_seed(capsys)

    code, text = _run(capsys, "memory", "ls", "--limit", "2")
    _, json_out = _run(capsys, "memory", "ls", "--limit", "2", "--json")

    lines = text.splitlines()
    assert code == 0 and len(lines) == 3
    assert all(line.startswith(tuple(m["slug"] for m in made.values())) for line in lines[:2])
    assert lines[2] == "Truncated: showing the first 2."
    assert json_out["truncated"] is True and len(json_out["memories"]) == 2


def test_ls_empty_says_no_memories(home, capsys) -> None:
    _seed()

    code, text = _run(capsys, "memory", "ls")
    _, out = _run(capsys, "memory", "ls", "--json")

    assert code == 0 and text.strip() == "No memories."
    assert out == {"memories": [], "truncated": False}


@pytest.mark.parametrize("argv", [["--limit", "0"], ["--limit", "201"], ["--limit", "many"]])
def test_ls_limit_must_be_1_to_200(home, capsys, argv) -> None:
    _seed()

    code, out = _run(capsys, "memory", "ls", *argv, "--json")

    assert code == 2 and out["error"].endswith("limit must be an integer from 1 to 200")


def test_ls_rejects_unknown_state(home, capsys) -> None:
    _seed()

    code, out = _run(capsys, "memory", "ls", "--state", "maybe", "--json")

    assert code == 2 and "maybe" in out["error"]
