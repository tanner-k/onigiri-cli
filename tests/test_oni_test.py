import json
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import stubs

from onigiri import cli, config, db, items, repos, runner

PY = stubs.PY
TARGET = "tests/test_auth.py::test_login"

CONFIG_GREEN = stubs.config(test=stubs.stub(stubs.one_case(TARGET)))
CONFIG_RED = stubs.config(test=stubs.stub(stubs.one_case(TARGET, failed=True)))
# Exit 0 having run nothing: the false green this whole design exists to stop.
CONFIG_NO_EVIDENCE = stubs.config(test=stubs.stub(stubs.one_case("some/other::test")))
CONFIG_NO_REPORT = stubs.config(test=stubs.stub(None))
CONFIG_SLOW = stubs.config(
    test=f"{PY} -c " + shlex.quote("import time; time.sleep(60)") + " {report} {target}",
    extra="\n[limits]\ntimeout = 1\n",
)
CONFIG_NO_TEST = '[project]\nkey = "AUTH"\n'


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path / "home"))
    return tmp_path


def run(*args: str) -> int:
    argv = list(args)
    command = next((arg for arg in argv if arg in {"set", "mv", "claim", "renew", "release", "test"}), None)
    if command is not None and "--expected-revision" not in argv:
        key = argv[argv.index(command) + 1]
        conn = db.connect(config.db_path())
        try:
            item = items.get_item(conn, key)
        finally:
            conn.close()
        if item is not None:
            argv.extend(("--expected-revision", str(item.revision)))
    return cli.main(argv)


def _task(conn, *, slug: str = "AUTH"):
    project = items.create_item(conn, kind="project", title="Auth", project_slug=slug)
    epic = items.create_item(conn, kind="epic", title="v1", parent_key=project.key)
    story = items.create_item(conn, kind="story", title="Login", parent_key=epic.key)
    return items.create_item(conn, kind="task", title="Log in", parent_key=story.key)


@pytest.fixture
def managed(home, tmp_path):
    """A registered repo with a task whose target points into it."""
    d = tmp_path / "auth"
    (d / "tests").mkdir(parents=True)
    (d / "tests" / "test_auth.py").write_text("def test_login(): pass\n")
    (d / ".onigiri.toml").write_text(CONFIG_GREEN, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    subprocess.run(["git", "-C", str(d), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(d), "-c", "user.email=test@example.com",
         "-c", "user.name=Test", "commit", "-qm", "initial"], check=True,
    )

    run("repo", "add", str(d))
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH",
        "--repo", str(d))
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    run("add", "--kind", "task", "--title", "Log in", "--parent", "AUTH-2",
        "--repo", str(d), "--test", TARGET)
    return d


# --- repo resolution -------------------------------------------------------

def test_repo_for_item_walks_up_to_an_ancestor(conn, tmp_path: Path) -> None:
    d = tmp_path / "auth"
    d.mkdir()
    repo = repos.add_repo(conn, d)
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    items.update_item(conn, "AUTH", expected_revision=items.require_item(conn, "AUTH").revision, repo_id=repo.id)
    items.create_item(conn, kind="epic", title="v1", parent_key="AUTH")
    items.create_item(conn, kind="story", title="Login", parent_key="AUTH-1")
    items.create_item(conn, kind="task", title="Log in", parent_key="AUTH-2")
    # Only the project is attached; the task inherits through the path.
    assert repos.repo_for_item(conn, "AUTH-3").id == repo.id


def test_repo_for_item_is_none_when_nothing_is_attached(conn) -> None:
    task = _task(conn, slug="UNREG")
    assert repos.repo_for_item(conn, task.key) is None


# --- record_test_result ----------------------------------------------------

def test_record_test_result_stamps_status_and_time(conn) -> None:
    it = _task(conn)
    run_result = runner.TestRun(
        status="green", argv=("pytest", "x"), returncode=0,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
    )
    after = items.record_test_result(conn, it.key, run_result, expected_revision=items.require_item(conn, it.key).revision, actor="agent:claude")
    assert after.test_status == "green"
    assert after.test_ran_at is not None
    row = conn.execute(
        "SELECT old, new, actor FROM event WHERE item_key = ? AND field = 'test_status'",
        (it.key,),
    ).fetchone()
    assert row["old"] == "none" and row["new"] == "green"
    assert row["actor"] == "agent:claude"


def test_record_test_result_keeps_one_structured_check_event(conn) -> None:
    it = _task(conn)
    run_result = runner.TestRun(
        status="green", argv=("pytest", "x"), returncode=0,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
    )
    after = items.record_test_result(
        conn, it.key, run_result, expected_revision=it.revision,
    )
    assert after.last_check is not None
    evidence = json.loads(after.last_check)
    assert evidence["source"] == "local"
    assert evidence["outcome"] == "green"
    assert evidence["observed_item_revision"] == it.revision
    assert evidence["recorded_item_revision"] == after.revision
    event = conn.execute(
        "SELECT new FROM event WHERE item_key = ? AND field = 'check_result'", (it.key,)
    ).fetchone()
    assert event is not None and json.loads(event["new"]) == evidence


def test_record_test_result_appends_an_event_even_when_unchanged(conn) -> None:
    it = _task(conn)
    red = runner.TestRun(
        status="red", argv=("pytest", "x"), returncode=1,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
    )
    items.record_test_result(conn, it.key, red, expected_revision=items.require_item(conn, it.key).revision)
    items.record_test_result(conn, it.key, red, expected_revision=items.require_item(conn, it.key).revision)
    count = conn.execute(
        "SELECT count(*) c FROM event WHERE item_key = ? AND field = 'test_status'",
        (it.key,),
    ).fetchone()["c"]
    assert count == 2, "every run is a data point; time-in-red derives from these"


def test_record_test_result_records_the_reason_a_verdict_defied_the_exit_code(
    conn,
) -> None:
    it = _task(conn)
    no_evidence = runner.TestRun(
        status="red", argv=("pytest", "x"), returncode=0,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
        reason="'tests/test_auth.py::test_typo' matched no executed test",
    )
    items.record_test_result(conn, it.key, no_evidence, expected_revision=items.require_item(conn, it.key).revision)
    row = conn.execute(
        "SELECT new FROM event WHERE item_key = ? AND field = 'test_reason'", (it.key,)
    ).fetchone()
    assert row is not None and "matched no executed test" in row["new"]


def test_record_test_result_records_no_reason_event_for_an_ordinary_result(conn) -> None:
    it = _task(conn)
    plain = runner.TestRun(
        status="green", argv=("pytest", "x"), returncode=0,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
    )
    items.record_test_result(conn, it.key, plain, expected_revision=items.require_item(conn, it.key).revision)
    count = conn.execute(
        "SELECT count(*) c FROM event WHERE item_key = ? AND field = 'test_reason'",
        (it.key,),
    ).fetchone()["c"]
    assert count == 0


def test_record_test_result_records_a_timeout_event(conn) -> None:
    it = _task(conn)
    timed_out = runner.TestRun(
        status="red", argv=("pytest", "x"), returncode=None,
        stdout="", stderr="timed out after 1s and was killed",
        timed_out=True, duration_s=1.0,
    )
    items.record_test_result(conn, it.key, timed_out, expected_revision=items.require_item(conn, it.key).revision)
    row = conn.execute(
        "SELECT new FROM event WHERE item_key = ? AND field = 'test_timeout'", (it.key,)
    ).fetchone()
    assert row is not None and "killed" in row["new"]


# --- the CLI ---------------------------------------------------------------

def test_oni_test_green_exits_0_and_records_green(managed, capsys) -> None:
    capsys.readouterr()
    assert run("test", "AUTH-3") == 0
    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    assert json.loads(capsys.readouterr().out)["test_status"] == "green"


def test_oni_test_red_exits_1_and_records_red(managed, capsys) -> None:
    (managed / ".onigiri.toml").write_text(CONFIG_RED, encoding="utf-8")
    capsys.readouterr()
    assert run("test", "AUTH-3") == 1
    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    assert json.loads(capsys.readouterr().out)["test_status"] == "red"


def test_a_green_run_opens_the_done_gate(managed, capsys) -> None:
    assert run("set", "AUTH-3", "--status", "done") == 2
    assert run("test", "AUTH-3") == 0
    assert run("set", "AUTH-3", "--status", "done") == 0


def test_oni_test_timeout_is_red_not_a_crash(managed, capsys) -> None:
    (managed / ".onigiri.toml").write_text(CONFIG_SLOW, encoding="utf-8")
    capsys.readouterr()
    assert run("test", "AUTH-3") == 1
    out = capsys.readouterr()
    assert "timed out" in (out.out + out.err)


def test_oni_test_without_a_test_command_exits_2_naming_the_file(managed, capsys) -> None:
    (managed / ".onigiri.toml").write_text(CONFIG_NO_TEST, encoding="utf-8")
    capsys.readouterr()
    assert run("test", "AUTH-3") == 2
    err = capsys.readouterr().err
    assert "[commands].test" in err and ".onigiri.toml" in err


def test_oni_test_without_a_target_exits_2(managed, capsys) -> None:
    capsys.readouterr()
    assert run("test", "AUTH-1") == 2  # the epic has no test_target
    assert "no test target" in capsys.readouterr().err


def test_oni_test_on_an_unregistered_item_exits_2(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Loose", "--slug", "INBOX")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "INBOX")
    run("add", "--kind", "story", "--title", "Loose", "--parent", "INBOX-1")
    run("add", "--kind", "task", "--title", "Loose", "--parent", "INBOX-2")
    capsys.readouterr()
    assert run("test", "INBOX-3") == 2


def test_oni_test_json_reports_the_argv_that_ran(managed, capsys) -> None:
    capsys.readouterr()
    assert run("--json", "test", "AUTH-3") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["run"]["argv"][-1] == TARGET
    assert out["item"]["test_status"] == "green"


def test_oni_test_records_local_source_identity(managed, capsys) -> None:
    capsys.readouterr()
    assert run("test", "AUTH-3") == 0
    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    evidence = json.loads(json.loads(capsys.readouterr().out)["last_check"])
    assert evidence["source"] == "local"
    assert evidence["target"] == TARGET
    assert evidence["repository"]
    assert evidence["worktree"] == str(managed.resolve())
    assert evidence["source_fingerprint_before"] == evidence["source_fingerprint_after"]


def test_source_fingerprint_distinguishes_dirty_content(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "tracked.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "tracked.py"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=test@example.com",
         "-c", "user.name=Test", "commit", "-qm", "initial"],
        check=True,
    )
    clean = runner.capture_source_identity(repo)
    (repo / "tracked.py").write_text("value = 2\n", encoding="utf-8")
    dirty = runner.capture_source_identity(repo)
    assert clean["dirty"] is False
    assert dirty["dirty"] is True
    assert clean["fingerprint"] != dirty["fingerprint"]


def test_oni_test_marks_a_tracked_mode_change_during_the_run_unsuitable(managed, capsys) -> None:
    command = (
        "import os, pathlib, sys; os.chmod('tests/test_auth.py', 0o755); "
        f"pathlib.Path(sys.argv[1]).write_text({stubs.one_case(TARGET)!r})"
    )
    (managed / ".onigiri.toml").write_text(
        stubs.config(test=f"{PY} -c {shlex.quote(command)} {{report}} {{target}}"),
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q", str(managed)], check=True)
    subprocess.run(["git", "-C", str(managed), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(managed), "-c", "user.email=test@example.com",
         "-c", "user.name=Test", "commit", "-qm", "initial"],
        check=True,
    )

    assert run("test", "AUTH-3") == 0
    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    evidence = json.loads(json.loads(capsys.readouterr().out)["last_check"])
    assert evidence["source_fingerprint_before"] != evidence["source_fingerprint_after"]
    assert evidence["provenance_suitable"] is False


def test_oni_test_marks_an_initialized_repository_without_head_unsuitable(managed, capsys) -> None:
    shutil.rmtree(managed / ".git")
    subprocess.run(["git", "init", "-q", str(managed)], check=True)
    subprocess.run(["git", "-C", str(managed), "add", "."], check=True)

    assert run("test", "AUTH-3") == 0
    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    evidence = json.loads(json.loads(capsys.readouterr().out)["last_check"])
    assert evidence["commit"] is None
    assert evidence["source_fingerprint_before"] is None
    assert evidence["source_fingerprint_after"] is None
    assert evidence["provenance_suitable"] is False


def test_oni_test_records_explicit_not_applicable_reason(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Loose", "--slug", "INBOX")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "INBOX")
    run("add", "--kind", "story", "--title", "Loose", "--parent", "INBOX-1")
    run("add", "--kind", "task", "--title", "Docs", "--parent", "INBOX-2")
    capsys.readouterr()
    assert run("test", "INBOX-3", "--not-applicable", "--reason", "documentation only") == 0
    capsys.readouterr()
    run("show", "INBOX-3", "--json")
    evidence = json.loads(json.loads(capsys.readouterr().out)["last_check"])
    assert evidence["source"] == "not_applicable"
    assert evidence["outcome"] == "not_applicable"
    assert evidence["reason"] == "documentation only"


# --- exit 0 having run nothing --------------------------------------------

def test_a_target_that_ran_nothing_is_red_and_keeps_the_gate_shut(managed, capsys):
    """The whole bug, end to end: the command succeeds, the target ran nothing."""
    (managed / ".onigiri.toml").write_text(CONFIG_NO_EVIDENCE, encoding="utf-8")
    capsys.readouterr()
    assert run("test", "AUTH-3") == 1
    err = capsys.readouterr().err
    assert TARGET in err and "matched no executed test" in err

    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    assert json.loads(capsys.readouterr().out)["test_status"] == "red"
    assert run("set", "AUTH-3", "--status", "done") == 2, "the Done gate opened"


def test_a_run_with_no_report_is_red_naming_the_missing_report(managed, capsys):
    (managed / ".onigiri.toml").write_text(CONFIG_NO_REPORT, encoding="utf-8")
    capsys.readouterr()
    assert run("test", "AUTH-3") == 1
    assert "no JUnit report" in capsys.readouterr().err


def test_a_test_command_without_a_report_slot_exits_2_naming_the_file(managed, capsys):
    (managed / ".onigiri.toml").write_text(
        '[commands]\ntest = "pytest {target}"\n', encoding="utf-8"
    )
    capsys.readouterr()
    assert run("test", "AUTH-3") == 2, "a config that cannot prove a pass is an error"
    err = capsys.readouterr().err
    assert "{report}" in err and ".onigiri.toml" in err


def test_the_reason_a_verdict_defied_the_exit_code_is_on_the_event_log(managed, capsys):
    (managed / ".onigiri.toml").write_text(CONFIG_NO_EVIDENCE, encoding="utf-8")
    run("test", "AUTH-3")
    capsys.readouterr()
    conn = db.connect(config.db_path())
    try:
        row = conn.execute(
            "SELECT new FROM event WHERE item_key = 'AUTH-3' AND field = 'test_reason'"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None and "matched no executed test" in row["new"]
