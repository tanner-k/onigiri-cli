import io
import json

import pytest

from onigiri import cli
from onigiri.cli.common import _emit, _summary

KEYS = ["key", "kind", "status", "title", "revision", "path", "due",
        "test_status", "claim_owner", "next"]
BODY = "Done when: x\nNext: first\nmore\nNext:  last step  \ntrailer"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    return tmp_path


def call(capsys, *argv: str):
    assert cli.main(list(argv)) == 0
    return capsys.readouterr().out


@pytest.fixture
def store(home, capsys):
    """AUTH project > epic > story AUTH-2 (working, with body) > task."""
    for argv in (
        ("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH"),
        ("add", "--kind", "epic", "--parent", "AUTH", "--title", "Rel"),
        ("add", "--kind", "story", "--parent", "AUTH-1", "--title", "Story",
         "--body", BODY, "--due", "2000-01-01"),
        ("add", "--kind", "task", "--parent", "AUTH-2", "--title", "Task", "--body", "no marker"),
    ):
        call(capsys, *argv)
    call(capsys, "set", "AUTH-2", "--status", "working", "--expected-revision", "1")
    return home


def assert_summary(row: dict) -> None:
    assert list(row) == KEYS
    assert "body" not in row


def test_summary_next_takes_the_last_next_line() -> None:
    class It:
        key = kind = status = title = path = "x"
        revision = 1
        due = test_status = claim_owner = None
        body = BODY

    assert _summary(It)["next"] == "last step"
    It.body = "nothing here\nnext: lowercase is not a marker"
    assert _summary(It)["next"] is None
    It.body = ""
    assert _summary(It)["next"] is None


def test_show_children_json_summarizes_children_but_not_the_parent(store, capsys) -> None:
    out = json.loads(call(capsys, "show", "AUTH-1", "--children", "--json"))
    assert "body" in out["item"]
    assert [list(c) for c in out["children"]] == [KEYS]
    out = json.loads(call(capsys, "show", "AUTH-2", "--children", "--json"))
    assert_summary(out["children"][0])
    full = json.loads(call(capsys, "show", "AUTH-2", "--json"))
    assert "body" in full and full["body"] == BODY


def test_ls_and_tree_json_are_summaries(store, capsys) -> None:
    rows = json.loads(call(capsys, "ls", "--json"))
    assert len(rows) == 4
    for row in rows:
        assert_summary(row)
    story = next(r for r in rows if r["key"] == "AUTH-2")
    assert story["next"] == "last step" and story["due"] == "2000-01-01"
    tree = json.loads(call(capsys, "tree", "AUTH", "--json"))
    for row in tree:
        assert list(row) == ["depth", *KEYS]


def test_brief_and_digest_json_lists_are_summaries(store, capsys) -> None:
    brief = json.loads(call(capsys, "brief", "--json"))["brief"]
    assert [r["key"] for r in brief["working"]] == ["AUTH-2"]
    for name in ("due", "working", "red"):
        for row in brief[name]:
            assert_summary(row)
    assert brief["due"]
    call(capsys, "set", "AUTH-3", "--status", "done", "--expected-revision", "1",
         "--force", "--reason", "test")
    digest = json.loads(call(capsys, "digest", "--json"))["digest"]
    assert digest["done"]
    for name in ("done", "red"):
        for row in digest[name]:
            assert_summary(row)


def test_context_ancestors_are_summaries(store, capsys) -> None:
    packet = json.loads(call(capsys, "context", "AUTH-3", "--json"))
    for row in packet["ancestors"]["items"]:
        assert_summary(row)
    assert packet["task"]["key"] == "AUTH-3"


def test_single_item_outputs_stay_full(store, capsys) -> None:
    assert "body" in json.loads(call(capsys, "next", "--json"))
    assert "body" in json.loads(call(capsys, "set", "AUTH-3", "--status", "working",
                                     "--expected-revision", "1", "--json"))


def test_human_show_prints_header_and_body(store, capsys) -> None:
    lines = call(capsys, "show", "AUTH-2").split("\n")
    assert lines[0].startswith("AUTH-2")
    assert lines[1] == "revision 2  unclaimed  test none"
    assert lines[2] == ""
    assert "\n".join(lines[3:]).rstrip("\n") == BODY


def test_human_show_with_empty_body_has_no_blank_line(store, capsys) -> None:
    out = call(capsys, "show", "AUTH-1")
    assert out.splitlines()[1].startswith("revision 1")
    assert len(out.splitlines()) == 2 and "\n\n" not in out


def test_human_show_children_lists_after_the_body(store, capsys) -> None:
    out = call(capsys, "show", "AUTH-2", "--children")
    assert out.rstrip("\n").endswith(f"{BODY}\n\n  AUTH-3       task     backlog  Task")


def test_human_show_reports_a_claim(store, capsys) -> None:
    call(capsys, "claim", "AUTH-3", "--session", "s1",
         "--expected-revision", "1", "--actor", "agent:t")
    line = call(capsys, "show", "AUTH-3").splitlines()[1]
    assert "agent:t" in line and "until" in line and "unclaimed" not in line


def test_json_is_compact_and_unescaped(capsys) -> None:
    _emit({"a": [1, 2], "t": "a · b — c"}, True, "")
    out = capsys.readouterr().out
    assert out == '{"a":[1,2],"t":"a · b — c"}\n'


def test_emit_survives_a_stdout_that_cannot_encode_utf8(monkeypatch) -> None:
    import sys
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="ascii", errors="backslashreplace"))
    _emit({"t": "·"}, True, "")
    sys.stdout.flush()
    assert raw.getvalue() == b'{"t":"\\xb7"}\n'
