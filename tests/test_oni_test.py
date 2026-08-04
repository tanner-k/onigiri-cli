import json
import shlex
import sys
from pathlib import Path

import pytest

from onigiri import cli, items, repos, runner

PY = shlex.quote(sys.executable)

CONFIG_GREEN = f'[commands]\ntest = "{PY} -c pass {{target}}"\n'
CONFIG_RED = (
    "[commands]\n"
    f'test = "{PY} -c ' + shlex.quote("import sys; sys.exit(1)") + ' {target}"\n'
)
CONFIG_SLOW = (
    "[commands]\n"
    f'test = "{PY} -c ' + shlex.quote("import time; time.sleep(60)") + ' {target}"\n'
    "\n[limits]\ntimeout = 1\n"
)
CONFIG_NO_TEST = '[project]\nkey = "AUTH"\n'


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path / "home"))
    return tmp_path


def run(*args: str) -> int:
    return cli.main(list(args))


@pytest.fixture
def managed(home, tmp_path):
    """A registered repo with a task whose target points into it."""
    d = tmp_path / "auth"
    (d / "tests").mkdir(parents=True)
    (d / "tests" / "test_auth.py").write_text("def test_login(): pass\n")
    (d / ".onigiri.toml").write_text(CONFIG_GREEN, encoding="utf-8")

    run("repo", "add", str(d))
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH",
        "--repo", str(d))
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    run("add", "--kind", "task", "--title", "Log in", "--parent", "AUTH-2",
        "--repo", str(d), "--test", "tests/test_auth.py::test_login")
    return d


# --- repo resolution -------------------------------------------------------

def test_repo_for_item_walks_up_to_an_ancestor(conn, tmp_path: Path) -> None:
    d = tmp_path / "auth"
    d.mkdir()
    repo = repos.add_repo(conn, d)
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    items.update_item(conn, "AUTH", repo_id=repo.id)
    items.create_item(conn, kind="epic", title="v1", parent_key="AUTH")
    items.create_item(conn, kind="story", title="Login", parent_key="AUTH-1")
    items.create_item(conn, kind="task", title="Log in", parent_key="AUTH-2")
    # Only the project is attached; the task inherits through the path.
    assert repos.repo_for_item(conn, "AUTH-3").id == repo.id


def test_repo_for_item_is_none_when_nothing_is_attached(conn) -> None:
    items.create_item(conn, kind="task", title="Loose", project_slug="INBOX")
    assert repos.repo_for_item(conn, "INBOX-1") is None


# --- record_test_result ----------------------------------------------------

def test_record_test_result_stamps_status_and_time(conn) -> None:
    it = items.create_item(conn, kind="task", title="Log in", project_slug="AUTH")
    run_result = runner.TestRun(
        status="green", argv=("pytest", "x"), returncode=0,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
    )
    after = items.record_test_result(conn, it.key, run_result, actor="agent:claude")
    assert after.test_status == "green"
    assert after.test_ran_at is not None
    row = conn.execute(
        "SELECT old, new, actor FROM event WHERE item_key = ? AND field = 'test_status'",
        (it.key,),
    ).fetchone()
    assert row["old"] == "none" and row["new"] == "green"
    assert row["actor"] == "agent:claude"


def test_record_test_result_appends_an_event_even_when_unchanged(conn) -> None:
    it = items.create_item(conn, kind="task", title="Log in", project_slug="AUTH")
    red = runner.TestRun(
        status="red", argv=("pytest", "x"), returncode=1,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
    )
    items.record_test_result(conn, it.key, red)
    items.record_test_result(conn, it.key, red)
    count = conn.execute(
        "SELECT count(*) c FROM event WHERE item_key = ? AND field = 'test_status'",
        (it.key,),
    ).fetchone()["c"]
    assert count == 2, "every run is a data point; time-in-red derives from these"


def test_record_test_result_records_the_reason_a_verdict_defied_the_exit_code(
    conn,
) -> None:
    it = items.create_item(conn, kind="task", title="Log in", project_slug="AUTH")
    no_evidence = runner.TestRun(
        status="red", argv=("pytest", "x"), returncode=0,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
        reason="'tests/test_auth.py::test_typo' matched no executed test",
    )
    items.record_test_result(conn, it.key, no_evidence)
    row = conn.execute(
        "SELECT new FROM event WHERE item_key = ? AND field = 'test_reason'", (it.key,)
    ).fetchone()
    assert row is not None and "matched no executed test" in row["new"]


def test_record_test_result_records_no_reason_event_for_an_ordinary_result(conn) -> None:
    it = items.create_item(conn, kind="task", title="Log in", project_slug="AUTH")
    plain = runner.TestRun(
        status="green", argv=("pytest", "x"), returncode=0,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
    )
    items.record_test_result(conn, it.key, plain)
    count = conn.execute(
        "SELECT count(*) c FROM event WHERE item_key = ? AND field = 'test_reason'",
        (it.key,),
    ).fetchone()["c"]
    assert count == 0


def test_record_test_result_records_a_timeout_event(conn) -> None:
    it = items.create_item(conn, kind="task", title="Log in", project_slug="AUTH")
    timed_out = runner.TestRun(
        status="red", argv=("pytest", "x"), returncode=None,
        stdout="", stderr="timed out after 1s and was killed",
        timed_out=True, duration_s=1.0,
    )
    items.record_test_result(conn, it.key, timed_out)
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
    run("add", "--kind", "task", "--title", "Loose", "--slug", "INBOX")
    capsys.readouterr()
    assert run("test", "INBOX-1") == 2


def test_oni_test_json_reports_the_argv_that_ran(managed, capsys) -> None:
    capsys.readouterr()
    assert run("--json", "test", "AUTH-3") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["run"]["argv"][-1] == "tests/test_auth.py::test_login"
    assert out["item"]["test_status"] == "green"
