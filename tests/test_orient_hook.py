"""Hook input handling: event routing, once-per-session prompts, and hostile input.

``handle_hook`` gets the raw stdin bytes of a Claude Code or Codex hook. Each
test gives it a private ``state_dir`` for first-prompt markers.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest
from orient_helpers import make_repo, project, store

from onigiri import config, items, orient

ORIGIN = "git@github.com:Acme/App.git"


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    path = make_repo(tmp_path / "app", ORIGIN)
    conn = store()
    p = project(conn, "APP", "App", repo=path)
    epic = items.create_item(conn, kind="epic", title="Session hooks", parent_key=p.key)
    items.create_item(conn, kind="story", title="Orient command", parent_key=epic.key)
    conn.close()
    return path


@pytest.fixture()
def state(tmp_path: Path) -> Path:
    return tmp_path / "state"


def _raw(**fields: object) -> bytes:
    return json.dumps(fields).encode()


def _start(cwd: Path, source: str | None = "startup", **extra: object) -> bytes:
    fields: dict[str, object] = {"session_id": "s-1", "cwd": str(cwd),
                                 "hook_event_name": "SessionStart", **extra}
    if source is not None:
        fields["source"] = source
    return _raw(**fields)


def _prompt(cwd: Path, prompt: str = "how do session hooks work", session: object = "s-1") -> bytes:
    return _raw(session_id=session, cwd=str(cwd), hook_event_name="UserPromptSubmit",
                prompt=prompt)


# --- SessionStart -----------------------------------------------------------


@pytest.mark.parametrize("source", ["startup", "clear", "compact", None])
def test_session_start_orients(repo: Path, state: Path, source: str | None) -> None:
    outcome = orient.handle_hook(_start(repo, source), "claude", state_dir=state)
    assert outcome is not None
    assert outcome.trigger == "session-start" and outcome.query is None
    assert json.loads(orient.envelope(outcome)) == {"hookSpecificOutput": {
        "hookEventName": "SessionStart", "additionalContext": outcome.orientation.text}}
    assert outcome.orientation.text.startswith("Onigiri — project APP (App).")


@pytest.mark.parametrize("source", ["resume", "fork"])
def test_a_resumed_or_forked_session_already_has_its_context(
    repo: Path, state: Path, source: str
) -> None:
    assert orient.handle_hook(_start(repo, source), "claude", state_dir=state) is None


# --- UserPromptSubmit: once per session ---------------------------------------


def test_the_first_prompt_recalls_and_later_prompts_stay_quiet(repo: Path, state: Path) -> None:
    first = orient.handle_hook(_prompt(repo), "claude", state_dir=state)
    assert first is not None and first.trigger == "first-prompt"
    assert "Matches in APP" in first.orientation.text
    assert first.query == "how do session hooks work"
    assert json.loads(orient.envelope(first))["hookSpecificOutput"]["hookEventName"] \
        == "UserPromptSubmit"
    assert orient.handle_hook(_prompt(repo, "and the orient command?"), "claude",
                              state_dir=state) is None
    assert orient.handle_hook(_prompt(repo, session="s-2"), "claude", state_dir=state) is not None


def test_concurrent_deliveries_of_one_prompt_recall_exactly_once(repo: Path, state: Path) -> None:
    results: list[object] = []
    barrier = threading.Barrier(8)

    def deliver() -> None:
        barrier.wait()
        results.append(orient.handle_hook(_prompt(repo), "codex", state_dir=state))

    threads = [threading.Thread(target=deliver) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sum(r is not None for r in results) == 1


@pytest.mark.parametrize("quiet", ["", "   ", "/clear", "/model opus", "?!"])
def test_quiet_prompts_do_not_use_up_the_first_prompt(repo: Path, state: Path, quiet: str) -> None:
    assert orient.handle_hook(_prompt(repo, quiet), "claude", state_dir=state) is None
    assert orient.handle_hook(_prompt(repo), "claude", state_dir=state) is not None


def test_a_prompt_with_no_matches_still_counts_as_the_first(repo: Path, state: Path) -> None:
    first = orient.handle_hook(_prompt(repo, "zzqx nothing matches"), "claude", state_dir=state)
    assert first is not None and first.orientation.text == ""  # logged, not printed
    assert orient.handle_hook(_prompt(repo), "claude", state_dir=state) is None


def test_each_host_has_its_own_first_prompt(repo: Path, state: Path) -> None:
    assert orient.handle_hook(_prompt(repo), "claude", state_dir=state) is not None
    assert orient.handle_hook(_prompt(repo), "codex", state_dir=state) is not None


@pytest.mark.parametrize("session", [None, 7, "", "a b", "line\nbreak", "../../etc/passwd",
                                     "x" * 201, "ünïcode"])
def test_an_unusable_session_id_stays_quiet(repo: Path, state: Path, session: object) -> None:
    raw = _prompt(repo, session=session) if session is not None else _raw(
        cwd=str(repo), hook_event_name="UserPromptSubmit", prompt="session hooks")
    assert orient.handle_hook(raw, "claude", state_dir=state) is None
    assert not state.exists() or list(state.rglob("*")) == [] or all(
        p.is_dir() for p in state.rglob("*"))


def test_markers_are_hashed_names_in_private_folders(repo: Path, state: Path) -> None:
    assert orient.handle_hook(_prompt(repo, session="../../escape"), "claude",
                              state_dir=state) is None
    assert orient.handle_hook(_prompt(repo, session="abc-123"), "claude", state_dir=state)
    (marker,) = [p for p in state.rglob("*") if p.is_file()]
    assert marker.parent == state / "claude"
    assert len(marker.name) == 64 and set(marker.name) <= set("0123456789abcdef")
    for folder in (state, state / "claude"):
        assert folder.stat().st_mode & 0o777 == 0o700


def test_a_symlinked_state_folder_is_refused(repo: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    link = tmp_path / "state-link"
    link.symlink_to(elsewhere)
    assert orient.handle_hook(_prompt(repo), "claude", state_dir=link) is None
    assert list(elsewhere.rglob("*")) == []


def test_a_shared_state_folder_is_refused(repo: Path, tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    assert orient.handle_hook(_prompt(repo), "claude", state_dir=shared) is None


def test_a_planted_marker_symlink_is_never_followed(repo: Path, state: Path, tmp_path: Path) -> None:
    assert orient.handle_hook(_prompt(repo, session="seed"), "claude", state_dir=state)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    name = orient.marker_name("claude", "s-1")
    (state / "claude" / name).symlink_to(victim)
    assert orient.handle_hook(_prompt(repo), "claude", state_dir=state) is None
    assert victim.read_text() == "keep me"


# --- Input that is not a usable hook -----------------------------------------


@pytest.mark.parametrize("raw", [
    b"", b"not json", b"[]", b'"string"', b"\xff\xfe",
    json.dumps({"hook_event_name": "SessionStart", "cwd": 5}).encode(),
    json.dumps({"hook_event_name": "Stop", "cwd": "/tmp"}).encode(),
    json.dumps({"hook_event_name": "UserPromptSubmit", "cwd": "/tmp", "session_id": "s",
                "prompt": ["list"]}).encode(),
])
def test_malformed_hook_input_stays_quiet(raw: bytes, state: Path) -> None:
    assert orient.handle_hook(raw, "claude", state_dir=state) is None


def test_oversized_hook_input_stays_quiet(repo: Path, state: Path) -> None:
    raw = _prompt(repo, "session " * (orient.MAX_HOOK_INPUT // 8 + 1))
    assert len(raw) > orient.MAX_HOOK_INPUT
    assert orient.handle_hook(raw, "claude", state_dir=state) is None


def test_an_untracked_repo_prints_nothing_and_leaves_no_marker(tmp_path: Path, state: Path) -> None:
    untracked = make_repo(tmp_path / "other", "git@github.com:Acme/Other.git")
    store().close()
    assert orient.handle_hook(_start(untracked), "claude", state_dir=state) is None
    assert orient.handle_hook(_prompt(untracked), "claude", state_dir=state) is None
    assert not state.exists()


@pytest.mark.parametrize("cwd", ["relative/path", "/does/not/exist"])
def test_a_cwd_that_is_not_a_folder_stays_quiet(state: Path, cwd: str) -> None:
    raw = _raw(session_id="s", cwd=cwd, hook_event_name="SessionStart", source="startup")
    assert orient.handle_hook(raw, "claude", state_dir=state) is None


def test_a_missing_store_is_never_created(
    tmp_path: Path, state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "app", ORIGIN)
    home = tmp_path / "no-home-yet"
    monkeypatch.setenv("ONIGIRI_HOME", str(home))
    assert orient.handle_hook(_start(repo), "claude", state_dir=state) is None
    assert not home.exists()
    assert config.home() == home and not os.path.exists(home / "onigiri.db")
