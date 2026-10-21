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
