"""``oni orient`` end to end through ``cli.main``: output, logging, and quiet failure."""

from __future__ import annotations

import io
import json
import sqlite3
import time
from pathlib import Path

import pytest
from orient_helpers import make_repo, project, store

from onigiri import cli, config, db, items, orient, recall

ORIGIN = "git@github.com:Acme/App.git"


@pytest.fixture(autouse=True)
def private_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / "state"
    monkeypatch.setattr(orient, "state_root", lambda: state)
    return state


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    path = make_repo(tmp_path / "app", ORIGIN)
    conn = store()
    p = project(conn, "APP", "App", repo=path)
    epic = items.create_item(conn, kind="epic", title="Session hooks", parent_key=p.key)
    items.create_item(conn, kind="story", title="Orient command", parent_key=epic.key)
    conn.close()
    return path


def _hook(monkeypatch: pytest.MonkeyPatch, *argv: str, **fields: object) -> int:
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(json.dumps(fields).encode())))
    return cli.main(["orient", "--hook", *argv])


def _start(monkeypatch: pytest.MonkeyPatch, cwd: Path, *argv: str) -> int:
    return _hook(monkeypatch, *argv, session_id="s-1", cwd=str(cwd),
                 hook_event_name="SessionStart", source="startup")


def _prompt(monkeypatch: pytest.MonkeyPatch, cwd: Path, text: str, *argv: str) -> int:
    return _hook(monkeypatch, *argv, session_id="s-1", cwd=str(cwd),
                 hook_event_name="UserPromptSubmit", prompt=text)


def _log() -> list[recall.RecallLogEntry]:
    conn = db.connect(config.home() / "onigiri.db", read_only=True)
    try:
        return recall.read_log(conn)
    finally:
        conn.close()


# --- Direct use -------------------------------------------------------------


def test_orient_prints_the_block_for_a_folder(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["orient", "--cwd", str(repo)]) == 0
    assert capsys.readouterr().out.startswith("Onigiri — project APP (App).")
    assert _log() == []  # direct use is not hook use


def test_orient_json_names_the_projects(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["orient", "--cwd", str(repo), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["projects"] == ["APP"] and out["text"].startswith("Onigiri —")


def test_orient_prompt_prints_matches(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["orient", "--cwd", str(repo), "--prompt", "session hooks"]) == 0
    assert "Matches in APP" in capsys.readouterr().out


def test_orient_in_an_untracked_folder_prints_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store().close()
    assert cli.main(["orient", "--cwd", str(tmp_path)]) == 0
    assert capsys.readouterr().out == ""


# --- Hooks ----------------------------------------------------------------------


@pytest.mark.parametrize(("host", "actor"), [("claude", "agent:claude"), ("codex", "agent:codex")])
def test_session_start_prints_the_envelope_and_logs_the_trigger(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
    host: str, actor: str,
) -> None:
    assert _start(monkeypatch, repo, "--host", host) == 0
    printed = capsys.readouterr().out.removesuffix("\n")
    context = json.loads(printed)["hookSpecificOutput"]
    assert context["hookEventName"] == "SessionStart"
    assert context["additionalContext"].startswith("Onigiri — project APP")
    (entry,) = _log()
    assert (entry.trigger, entry.actor, entry.mode, entry.project, entry.query) == \
        ("session-start", actor, "recall", "APP", None)
    assert entry.chars == len(context["additionalContext"])


def test_the_default_host_is_claude(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _start(monkeypatch, repo) == 0
    assert _log()[0].actor == "agent:claude"


def test_the_first_prompt_logs_its_query_and_later_prompts_add_nothing(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _prompt(monkeypatch, repo, "how do session hooks work") == 0
    assert "Matches in APP" in json.loads(capsys.readouterr().out)[
        "hookSpecificOutput"]["additionalContext"]
    assert _prompt(monkeypatch, repo, "session hooks again") == 0
    assert capsys.readouterr().out == ""
    (entry,) = _log()
    assert (entry.trigger, entry.query) == ("first-prompt", "how do session hooks work")


def test_a_first_prompt_without_matches_is_logged_but_prints_nothing(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _prompt(monkeypatch, repo, "zzqx unrelated") == 0
    assert capsys.readouterr().out == ""
    (entry,) = _log()
    assert (entry.trigger, entry.returned, entry.chars) == ("first-prompt", [], 0)


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_compaction_context_survives_a_telemetry_failure(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    assert _prompt(monkeypatch, repo, "session hooks", "--host", host) == 0
    capsys.readouterr()

    def fail_log(*args: object, **kwargs: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(orient, "log_uses", fail_log)
    assert _hook(monkeypatch, "--host", host, session_id="s-1", cwd=str(repo),
                 hook_event_name="SessionStart", source="compact") == 0
    output = capsys.readouterr()
    envelope = json.loads(output.out)["hookSpecificOutput"]
    assert envelope["hookEventName"] == "SessionStart"
    assert "Previous retrieval topic; current records" in envelope["additionalContext"]
    assert "Matches in APP" in envelope["additionalContext"]
    assert len(envelope["additionalContext"]) <= 6000
    assert "hook use not logged" in output.err
    assert _prompt(monkeypatch, repo, "session hooks", "--host", host) == 0
    assert "Matches in APP" in capsys.readouterr().out


def test_a_locked_store_still_prints_the_context_and_skips_the_log(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = sqlite3.connect(config.home() / "onigiri.db")
    writer.execute("BEGIN EXCLUSIVE")
    try:
        started = time.monotonic()
        assert _start(monkeypatch, repo) == 0
        elapsed = time.monotonic() - started
    finally:
        writer.rollback()
        writer.close()
    out = capsys.readouterr()
    assert json.loads(out.out)["hookSpecificOutput"]["additionalContext"].startswith("Onigiri")
    assert "not logged" in out.err and out.err.count("\n") == 1
    assert elapsed < 1.5
    assert _log() == []


def test_a_store_without_the_trigger_column_gains_it_from_the_first_hook(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = sqlite3.connect(config.home() / "onigiri.db")
    conn.execute("ALTER TABLE recall_log DROP COLUMN trigger")
    conn.commit()
    conn.close()
    assert _start(monkeypatch, repo) == 0
    assert _log()[0].trigger == "session-start"


def test_orient_never_migrates_or_backs_up_the_store(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = sqlite3.connect(config.home() / "onigiri.db")
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()
    assert _start(monkeypatch, repo) == 0
    assert capsys.readouterr().out == ""
    conn = sqlite3.connect(config.home() / "onigiri.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    conn.close()
    assert list(config.home().glob("*.bak")) == []


# --- Failure is silent and exits 0 ---------------------------------------------


def test_a_missing_store_prints_nothing_and_creates_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "app", ORIGIN)
    home = tmp_path / "fresh-home"
    monkeypatch.setenv("ONIGIRI_HOME", str(home))
    assert _start(monkeypatch, repo) == 0
    assert cli.main(["orient", "--cwd", str(repo)]) == 0
    assert capsys.readouterr().out == ""
    assert not home.exists()


@pytest.mark.parametrize("contents", [b"this is not a database" * 100, b"\x00" * 4096])
def test_a_corrupt_store_prints_nothing_and_warns_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch,
    contents: bytes,
) -> None:
    repo = make_repo(tmp_path / "app", ORIGIN)
    (config.home() / "onigiri.db").write_bytes(contents)
    assert _start(monkeypatch, repo) == 0
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.count("\n") <= 1


@pytest.mark.parametrize("raw", [b"{broken", b"[1, 2]", b"\xff"])
def test_corrupt_hook_input_prints_nothing(
    raw: bytes, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(raw)))
    assert cli.main(["orient", "--hook"]) == 0
    assert capsys.readouterr().out == ""


def test_an_unexpected_error_still_exits_zero(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("something broke\nacross lines")

    monkeypatch.setattr(orient, "handle_hook", boom)
    assert _start(monkeypatch, repo) == 0
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.count("\n") == 1 and "something broke" in out.err
