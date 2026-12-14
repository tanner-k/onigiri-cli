"""`oni set --append` and `oni set --release`."""

import json
import sqlite3
from contextlib import closing

import pytest

from onigiri import cli, config, db, items


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    return tmp_path


def _rev(key: str) -> int:
    with closing(db.connect(config.db_path())) as conn:
        return items.require_item(conn, key).revision


def run(*args: str, rev: int | None = None) -> int:
    key = args[1]
    return cli.main([*args, "--expected-revision", str(_rev(key) if rev is None else rev)])


def _body(key: str) -> str:
    with closing(db.connect(config.db_path())) as conn:
        return items.require_item(conn, key).body


def _fields(key: str) -> list[str]:
    with closing(db.connect(config.db_path())) as conn:
        return [r[0] for r in conn.execute(
            "SELECT field FROM event WHERE item_key = ? ORDER BY id", (key,))]


@pytest.fixture
def proj(home, capsys) -> str:
    cli.main(["add", "--kind", "project", "--title", "Auth", "--slug", "AUTH"])
    capsys.readouterr()
    return "AUTH"


def _claim(capsys) -> str:
    assert run("claim", "AUTH", "--session", "s1", "--actor", "agent:a", "--json") == 0
    return json.loads(capsys.readouterr().out)["claim_token"]


def test_append_to_empty_body_is_the_text(proj) -> None:
    assert run("set", proj, "--append", "\n\nhello\n\n") == 0
    assert _body(proj) == "hello"


def test_append_to_body_adds_exactly_one_blank_line(proj) -> None:
    run("set", proj, "--body", "first  \n\n\n")
    assert run("set", proj, "--append", "\n second\n\n") == 0
    assert _body(proj) == "first\n\n second"


def test_append_with_status_and_writes_body_event(proj, capsys) -> None:
    run("set", proj, "--body", "a")
    capsys.readouterr()
    assert run("set", proj, "--append", "b", "--status", "working", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["body"] == "a\n\nb" and out["status"] == "working"
    with closing(db.connect(config.db_path())) as conn:
        row = conn.execute(
            "SELECT old, new FROM event WHERE item_key = ? AND field = 'body' ORDER BY id DESC",
            (proj,)).fetchone()
    assert tuple(row) == ("a", "a\n\nb")


def test_append_with_stale_revision_fails_and_changes_nothing(proj, capsys) -> None:
    stale = _rev(proj)
    run("set", proj, "--body", "a")
    before = _fields(proj)
    assert run("set", proj, "--append", "b", rev=stale) != 0
    assert _body(proj) == "a" and _fields(proj) == before


def test_append_on_claimed_item_without_credentials_fails(proj, capsys) -> None:
    _claim(capsys)
    assert run("set", proj, "--append", "b", "--actor", "agent:a") != 0
    assert _body(proj) == ""


def test_append_with_body_is_an_error(proj) -> None:
    assert run("set", proj, "--append", "b", "--body", "c") != 0
    assert _body(proj) == ""


def test_release_after_set_takes_one_revision_bump(proj, capsys) -> None:
    """claim (rev 2) -> set+release is ONE update: final revision is 3, not 4."""
    token = _claim(capsys)
    assert _rev(proj) == 2
    assert run("set", proj, "--append", "done", "--release", "--session", "s1",
               "--claim-token", token, "--actor", "agent:a", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["revision"] == 3 and out["claim_owner"] is None
    assert _body(proj) == "done"
    assert "claim_released" in _fields(proj)


def test_release_without_holding_claim_fails_and_changes_nothing(proj, capsys) -> None:
    token = _claim(capsys)
    before = _fields(proj)
    assert run("set", proj, "--append", "x", "--release", "--session", "s1",
               "--claim-token", token + "x", "--actor", "agent:a") != 0
    assert _body(proj) == "" and _fields(proj) == before and _rev(proj) == 2


def test_release_on_unclaimed_item_fails_and_changes_nothing(proj) -> None:
    assert run("set", proj, "--append", "x", "--release", "--session", "s1",
               "--claim-token", "t", "--actor", "agent:a") != 0
    assert _body(proj) == "" and _rev(proj) == 1


def test_release_alone_is_a_plain_release(proj, capsys) -> None:
    token = _claim(capsys)
    assert run("set", proj, "--release", "--session", "s1", "--claim-token", token,
               "--actor", "agent:a", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["claim_owner"] is None and out["revision"] == 3
