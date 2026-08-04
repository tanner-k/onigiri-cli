import subprocess
from pathlib import Path

import pytest

from onigiri import ci, items, repos

PYTEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="4" failures="1" errors="1" skipped="1">
    <testcase classname="tests.test_auth" name="test_login"
              file="tests/test_auth.py" time="0.01"/>
    <testcase classname="tests.test_auth" name="test_logout"
              file="tests/test_auth.py" time="0.01">
      <failure message="assert False">tests/test_auth.py:12</failure>
    </testcase>
    <testcase classname="tests.test_auth" name="test_boom"
              file="tests/test_auth.py" time="0.01">
      <error message="ZeroDivisionError">boom</error>
    </testcase>
    <testcase classname="tests.test_auth" name="test_skipped"
              file="tests/test_auth.py" time="0.00">
      <skipped message="no db"/>
    </testcase>
    <testcase classname="tests.test_auth.TestSession" name="test_expiry"
              file="tests/test_auth.py" time="0.02"/>
  </testsuite>
</testsuites>
"""

VITEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites name="vitest">
  <testsuite name="src/auth.test.ts">
    <testcase classname="src/auth.test.ts" name="renders the login form"/>
    <testcase classname="src/auth.test.ts" name="rejects a bad password">
      <failure message="expected 401"/>
    </testcase>
  </testsuite>
</testsuites>
"""


def _xml(tmp_path: Path, name: str, body: str) -> Path:
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    return p


# --- parse_junit -----------------------------------------------------------

def test_parse_junit_maps_pass_and_fail(tmp_path: Path) -> None:
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert results["tests/test_auth.py::test_login"] == "green"
    assert results["tests/test_auth.py::test_logout"] == "red"


def test_parse_junit_treats_an_error_as_red(tmp_path: Path) -> None:
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert results["tests/test_auth.py::test_boom"] == "red"


def test_parse_junit_omits_skipped_tests(tmp_path: Path) -> None:
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert "tests/test_auth.py::test_skipped" not in results


def test_parse_junit_handles_a_class_based_node_id(tmp_path: Path) -> None:
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert results["tests/test_auth.py::TestSession::test_expiry"] == "green"


def test_parse_junit_handles_a_file_less_reporter(tmp_path: Path) -> None:
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", VITEST_XML)])
    assert results["src/auth.test.ts::renders the login form"] == "green"
    assert results["src/auth.test.ts::rejects a bad password"] == "red"


def test_parse_junit_prefers_red_on_a_colliding_bare_name(tmp_path: Path) -> None:
    body = """<testsuites><testsuite name="s">
      <testcase classname="a" name="test_x" file="a.py"/>
      <testcase classname="b" name="test_x" file="b.py"><failure/></testcase>
    </testsuite></testsuites>"""
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", body)])
    assert results["a.py::test_x"] == "green"
    assert results["b.py::test_x"] == "red"
    assert results["test_x"] == "red", "an ambiguous bare name must fail safe"


def test_parse_junit_rejects_malformed_xml(tmp_path: Path) -> None:
    with pytest.raises(ci.CIError, match="not valid XML"):
        ci.parse_junit([_xml(tmp_path, "junit.xml", "<testsuites")])


def test_parse_junit_rejects_an_empty_file_list() -> None:
    with pytest.raises(ci.CIError, match="no JUnit XML"):
        ci.parse_junit([])


# --- the gh boundary -------------------------------------------------------

@pytest.fixture
def repo(conn, tmp_path: Path):
    d = tmp_path / "auth"
    d.mkdir()
    return repos.add_repo(conn, d)


def test_a_missing_gh_binary_is_a_clear_error(repo, monkeypatch) -> None:
    def boom(*a, **k):
        raise FileNotFoundError(2, "No such file or directory", "gh")

    monkeypatch.setattr(ci.subprocess, "run", boom)
    with pytest.raises(ci.CIError, match="gh"):
        ci.latest_run_id(repo)


def test_a_gh_failure_is_a_clear_error(repo, monkeypatch) -> None:
    def failed(*a, **k):
        return subprocess.CompletedProcess(a[0], 1, "", "could not determine repo")

    monkeypatch.setattr(ci.subprocess, "run", failed)
    with pytest.raises(ci.CIError, match="could not determine repo"):
        ci.latest_run_id(repo)


def test_no_runs_at_all_is_a_clear_error(repo, monkeypatch) -> None:
    def empty(*a, **k):
        return subprocess.CompletedProcess(a[0], 0, "[]", "")

    monkeypatch.setattr(ci.subprocess, "run", empty)
    with pytest.raises(ci.CIError, match="no workflow runs"):
        ci.latest_run_id(repo)


def test_latest_run_id_reads_the_database_id(repo, monkeypatch) -> None:
    def ok(*a, **k):
        return subprocess.CompletedProcess(a[0], 0, '[{"databaseId": 987}]', "")

    monkeypatch.setattr(ci.subprocess, "run", ok)
    assert ci.latest_run_id(repo) == "987"


def test_gh_is_never_invoked_through_a_shell() -> None:
    source = Path(ci.__file__).read_text(encoding="utf-8")
    assert "shell=True" not in source


def test_a_missing_artifact_names_the_artifact(repo, monkeypatch, tmp_path) -> None:
    def failed(*a, **k):
        return subprocess.CompletedProcess(a[0], 1, "", "no artifact matches junit")

    monkeypatch.setattr(ci.subprocess, "run", failed)
    with pytest.raises(ci.CIError, match="junit"):
        ci.download_artifact(repo, "987", tmp_path / "dl")


def test_an_artifact_with_no_xml_is_a_clear_error(repo, monkeypatch, tmp_path) -> None:
    dest = tmp_path / "dl"

    def ok(*a, **k):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "readme.txt").write_text("not xml")
        return subprocess.CompletedProcess(a[0], 0, "", "")

    monkeypatch.setattr(ci.subprocess, "run", ok)
    with pytest.raises(ci.CIError, match="no .xml"):
        ci.download_artifact(repo, "987", dest)


# --- sync ------------------------------------------------------------------

@pytest.fixture
def board(conn, repo):
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    items.update_item(conn, "AUTH", repo_id=repo.id)
    items.create_item(conn, kind="epic", title="v1", parent_key="AUTH")
    items.create_item(conn, kind="story", title="Login", parent_key="AUTH-1")
    items.create_item(conn, kind="task", title="Log in", parent_key="AUTH-2",
                      test_target="tests/test_auth.py::test_login")
    items.create_item(conn, kind="task", title="Log out", parent_key="AUTH-2",
                      test_target="tests/test_auth.py::test_logout")
    items.create_item(conn, kind="task", title="Untargeted", parent_key="AUTH-2")
    return conn


def _stub_gh(monkeypatch, tmp_path: Path, body: str) -> None:
    monkeypatch.setattr(ci, "latest_run_id", lambda repo, branch=None: "987")
    monkeypatch.setattr(
        ci, "download_artifact",
        lambda repo, run_id, dest, name=ci.ARTIFACT_NAME: [
            _xml(tmp_path, "junit.xml", body)
        ],
    )


def test_sync_updates_matching_targets(board, repo, monkeypatch, tmp_path) -> None:
    _stub_gh(monkeypatch, tmp_path, PYTEST_XML)
    updated = ci.sync(board, repo)
    assert dict(updated) == {"AUTH-3": "green", "AUTH-4": "red"}
    assert items.require_item(board, "AUTH-3").test_status == "green"
    assert items.require_item(board, "AUTH-4").test_status == "red"


def test_sync_records_one_event_per_item_with_a_ci_actor(
    board, repo, monkeypatch, tmp_path
) -> None:
    _stub_gh(monkeypatch, tmp_path, PYTEST_XML)
    ci.sync(board, repo)
    rows = board.execute(
        "SELECT item_key, new, actor FROM event"
        " WHERE field = 'test_status' AND actor = 'ci' ORDER BY item_key"
    ).fetchall()
    assert [(r["item_key"], r["new"]) for r in rows] == [
        ("AUTH-3", "green"), ("AUTH-4", "red")
    ]


def test_sync_leaves_unmatched_and_untargeted_items_alone(
    board, repo, monkeypatch, tmp_path
) -> None:
    _stub_gh(monkeypatch, tmp_path, VITEST_XML)
    assert ci.sync(board, repo) == []
    assert items.require_item(board, "AUTH-5").test_status == "none"


def test_sync_does_not_touch_items_from_another_repo(
    board, repo, monkeypatch, tmp_path
) -> None:
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other = repos.add_repo(board, other_dir)
    items.create_item(board, kind="task", title="Elsewhere", project_slug="OTHER",
                      test_target="tests/test_auth.py::test_login")
    items.update_item(board, "OTHER-1", repo_id=other.id)
    _stub_gh(monkeypatch, tmp_path, PYTEST_XML)
    ci.sync(board, repo)
    assert items.require_item(board, "OTHER-1").test_status == "none"


def test_sync_never_opens_the_done_gate_by_itself(
    board, repo, monkeypatch, tmp_path
) -> None:
    _stub_gh(monkeypatch, tmp_path, PYTEST_XML)
    ci.sync(board, repo)
    # AUTH-4 came back red, so it is still refused.
    with pytest.raises(items.DoneGateError):
        items.update_item(board, "AUTH-4", status="done")
    # AUTH-3 came back green, so it is now allowed.
    assert items.update_item(board, "AUTH-3", status="done").status == "done"
