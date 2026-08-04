import json
import shlex
import sys
import time
from pathlib import Path

import pytest
import stubs

from onigiri import runner

PY = shlex.quote(sys.executable)

# Writes its own argv (everything after the output filename) to argv.json.
ARGV_DUMP = (
    f"{PY} -c "
    + shlex.quote(
        "import sys, json, pathlib; "
        "pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]))"
    )
    + " argv.json {target}"
)


# --- build_argv ------------------------------------------------------------

def test_build_argv_substitutes_the_target_element() -> None:
    argv = runner.build_argv("uv run pytest {target}", "tests/test_auth.py::test_login")
    assert argv == ["uv", "run", "pytest", "tests/test_auth.py::test_login"]


def test_build_argv_keeps_a_dangerous_target_as_one_element() -> None:
    nasty = "tests/test_auth.py::test_login; rm -rf /"
    argv = runner.build_argv("pytest {target}", nasty)
    assert argv == ["pytest", nasty]
    assert len(argv) == 2  # the target was never re-split


def test_build_argv_does_not_re_split_a_target_with_spaces() -> None:
    argv = runner.build_argv("jest -t {target}", "renders the login form")
    assert argv == ["jest", "-t", "renders the login form"]


def test_build_argv_replaces_every_target_slot() -> None:
    argv = runner.build_argv("cmd {target} --also {target}", "x")
    assert argv == ["cmd", "x", "--also", "x"]


def test_build_argv_rejects_a_template_with_no_target() -> None:
    with pytest.raises(runner.CommandError) as exc:
        runner.build_argv("uv run pytest", "tests/test_auth.py::test_login")
    message = str(exc.value)
    assert "{target}" in message
    assert "uv run pytest" in message


def test_build_argv_rejects_an_embedded_target_slot() -> None:
    # `--junitxml={target}` is one argv element after splitting, so substituting
    # it would mean string interpolation — exactly what this design forbids.
    with pytest.raises(runner.CommandError, match=r"standalone"):
        runner.build_argv("pytest --junitxml={target}", "x")


def test_build_argv_rejects_an_empty_template() -> None:
    with pytest.raises(runner.CommandError, match="empty"):
        runner.build_argv("   ", "x")


def test_build_argv_rejects_an_unparseable_template() -> None:
    with pytest.raises(runner.CommandError, match="could not be parsed"):
        runner.build_argv("pytest 'unbalanced {target}", "x")


# --- run_test --------------------------------------------------------------

def test_exit_zero_is_green(tmp_path: Path) -> None:
    run = runner.run_test(tmp_path, f"{PY} -c pass {{target}}", "ignored", timeout=30)
    assert run.status == "green"
    assert run.returncode == 0
    assert run.timed_out is False


def test_non_zero_exit_is_red(tmp_path: Path) -> None:
    template = f"{PY} -c " + shlex.quote("import sys; sys.exit(3)") + " {target}"
    run = runner.run_test(tmp_path, template, "ignored", timeout=30)
    assert run.status == "red"
    assert run.returncode == 3


def test_the_command_runs_in_the_repo_directory(tmp_path: Path) -> None:
    template = (
        f"{PY} -c "
        + shlex.quote("import pathlib; pathlib.Path('here.txt').write_text('x')")
        + " {target}"
    )
    runner.run_test(tmp_path, template, "ignored", timeout=30)
    assert (tmp_path / "here.txt").exists()


def test_output_is_captured(tmp_path: Path) -> None:
    template = f"{PY} -c " + shlex.quote("print('hello from the suite')") + " {target}"
    run = runner.run_test(tmp_path, template, "ignored", timeout=30)
    assert "hello from the suite" in run.stdout


def test_output_is_truncated(tmp_path: Path) -> None:
    template = (
        f"{PY} -c " + shlex.quote(f"print('x' * {runner.MAX_OUTPUT * 2})") + " {target}"
    )
    run = runner.run_test(tmp_path, template, "ignored", timeout=30)
    assert len(run.stdout) <= runner.MAX_OUTPUT + 200


# --- the security cases ----------------------------------------------------

def test_an_injected_target_reaching_the_runner_executes_nothing(tmp_path: Path) -> None:
    """The belt-and-braces case: validation is bypassed, the runner still holds.

    `validate_target` would have rejected this at write time. Suppose a future
    caller forgets to call it — the target must still land as one inert argv
    element, and the shell must never see it.
    """
    nasty = "tests/test_auth.py::test_login; touch pwned.txt"
    run = runner.run_test(tmp_path, ARGV_DUMP, nasty, timeout=30)

    assert run.status == "green"  # the dumper itself succeeded
    seen = json.loads((tmp_path / "argv.json").read_text())
    assert seen == [nasty], "the target must arrive as exactly one argv element"
    assert not (tmp_path / "pwned.txt").exists(), "the shell interpreted the target"


@pytest.mark.parametrize(
    "nasty",
    [
        "a.py::t; touch pwned.txt",
        "a.py::t && touch pwned.txt",
        "a.py::t | touch pwned.txt",
        "$(touch pwned.txt)",
        "`touch pwned.txt`",
        "a.py::t\ntouch pwned.txt",
        "*",
    ],
)
def test_no_metacharacter_form_ever_creates_the_canary(tmp_path: Path, nasty: str) -> None:
    run = runner.run_test(tmp_path, ARGV_DUMP, nasty, timeout=30)
    assert json.loads((tmp_path / "argv.json").read_text()) == [nasty]
    assert not (tmp_path / "pwned.txt").exists()
    assert run.status == "green"


def test_a_hung_process_is_killed_at_the_timeout_and_recorded_red(tmp_path: Path) -> None:
    template = f"{PY} -c " + shlex.quote("import time; time.sleep(60)") + " {target}"
    started = time.monotonic()
    run = runner.run_test(tmp_path, template, "ignored", timeout=1)
    elapsed = time.monotonic() - started

    assert run.timed_out is True
    assert run.status == "red"
    assert run.returncode is None
    assert "timed out after 1s" in run.stderr
    assert elapsed < 20, f"the runner did not return promptly ({elapsed:.1f}s)"


def test_a_missing_binary_is_red_not_a_traceback(tmp_path: Path) -> None:
    run = runner.run_test(tmp_path, "definitely-not-a-real-binary {target}", "x", timeout=30)
    assert run.status == "red"
    assert run.returncode is None
    assert "definitely-not-a-real-binary" in run.stderr


def test_run_test_never_uses_a_shell() -> None:
    source = Path(runner.__file__).read_text(encoding="utf-8")
    assert "shell=True" not in source


# --- the verdict comes from the report, not the exit code ------------------
#
# Exit 0 is not proof a test ran. `go test -run`, `jest -t` and `cargo test`
# all exit 0 having matched nothing, so a stale target would mark a task green
# on no evidence. Every case below pins the report as the source of truth.

TARGET = "tests/test_auth.py::test_login"


def test_report_slot_is_interpolated_inside_an_element() -> None:
    # `{report}` is a path Onigiri generates, never a database field, so unlike
    # `{target}` it is allowed to sit inside a larger argument.
    argv = runner.build_argv("pytest --junitxml={report} {target}", TARGET, "/tmp/r.xml")
    assert argv == ["pytest", "--junitxml=/tmp/r.xml", TARGET]


def test_report_slot_is_left_alone_when_no_report_was_generated() -> None:
    argv = runner.build_argv("pytest --junitxml={report} {target}", TARGET)
    assert argv == ["pytest", "--junitxml={report}", TARGET]


def test_a_passing_target_in_the_report_is_green(tmp_path: Path) -> None:
    template = stubs.stub(stubs.one_case(TARGET))
    run = runner.run_test(tmp_path, template, TARGET, timeout=30)
    assert run.status == "green"
    assert run.reason is None


def test_a_failing_target_in_the_report_is_red(tmp_path: Path) -> None:
    # Exit 0 while the report says the test failed: the report wins.
    template = stubs.stub(stubs.one_case(TARGET, failed=True), exit_code=0)
    run = runner.run_test(tmp_path, template, TARGET, timeout=30)
    assert run.status == "red"


def test_a_target_matching_nothing_is_red_not_green(tmp_path: Path) -> None:
    """The bug this whole change exists for. Exit 0, report full of other tests."""
    template = stubs.stub(stubs.one_case("tests/test_auth.py::test_something_else"))
    run = runner.run_test(tmp_path, template, TARGET, timeout=30)
    assert run.status == "red", "exit 0 with no matching testcase must not be green"
    assert run.returncode == 0, "the exit code is still recorded for diagnostics"
    assert run.reason is not None
    assert TARGET in run.reason
    assert "matched no" in run.reason


def test_a_skipped_target_is_red(tmp_path: Path) -> None:
    body = (
        '<testsuites><testsuite name="stub">'
        f'<testcase classname="stub" name="{TARGET}"><skipped message="no db"/></testcase>'
        "</testsuite></testsuites>"
    )
    run = runner.run_test(tmp_path, stubs.stub(body), TARGET, timeout=30)
    assert run.status == "red"
    assert run.reason is not None and "matched no" in run.reason


def test_a_run_that_writes_no_report_is_red(tmp_path: Path) -> None:
    run = runner.run_test(tmp_path, stubs.stub(None), TARGET, timeout=30)
    assert run.status == "red"
    assert run.reason is not None and "no JUnit report" in run.reason


def test_an_unreadable_report_is_red(tmp_path: Path) -> None:
    run = runner.run_test(tmp_path, stubs.stub("<testsuites"), TARGET, timeout=30)
    assert run.status == "red"
    assert run.reason is not None and "report" in run.reason


def test_a_sibling_failure_does_not_turn_our_target_red(tmp_path: Path) -> None:
    """Reading our own testcase means the process exit code cannot false-red us."""
    body = (
        '<testsuites><testsuite name="stub">'
        f'<testcase classname="stub" name="{TARGET}"/>'
        '<testcase classname="stub" name="unrelated"><failure/></testcase>'
        "</testsuite></testsuites>"
    )
    run = runner.run_test(tmp_path, stubs.stub(body, exit_code=1), TARGET, timeout=30)
    assert run.status == "green"
    assert run.returncode == 1


def test_a_dotted_classname_report_still_matches_a_path_target(tmp_path: Path) -> None:
    body = (
        '<testsuites><testsuite name="stub">'
        '<testcase classname="tests.test_auth" name="test_login"/>'
        "</testsuite></testsuites>"
    )
    run = runner.run_test(tmp_path, stubs.stub(body), TARGET, timeout=30)
    assert run.status == "green"


def test_the_report_is_written_outside_the_repo_and_cleaned_up(tmp_path: Path) -> None:
    before = set(tmp_path.rglob("*"))
    runner.run_test(tmp_path, stubs.stub(stubs.one_case(TARGET)), TARGET, timeout=30)
    assert set(tmp_path.rglob("*")) == before, "the runner littered in the repo"


def test_a_timeout_with_a_report_slot_is_still_red(tmp_path: Path) -> None:
    slow = f"{PY} -c " + shlex.quote("import time; time.sleep(60)") + " {report} {target}"
    run = runner.run_test(tmp_path, slow, TARGET, timeout=1)
    assert run.status == "red"
    assert run.timed_out is True
    assert run.reason is not None and "timed out" in run.reason


def test_a_missing_binary_with_a_report_slot_is_red(tmp_path: Path) -> None:
    run = runner.run_test(tmp_path, "not-a-real-binary {report} {target}", "x", timeout=30)
    assert run.status == "red"
    assert run.returncode is None


def test_a_template_without_a_report_slot_still_uses_the_exit_code(tmp_path: Path) -> None:
    # `collect` is a dry run, not a test run: it has no report to read and its
    # exit code is all there is.
    run = runner.run_test(tmp_path, f"{PY} -c pass {{target}}", "ignored", timeout=30)
    assert run.status == "green" and run.reason is None
