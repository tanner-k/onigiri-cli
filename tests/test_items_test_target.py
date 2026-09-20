from pathlib import Path

import pytest

from onigiri import items, repos, runner


@pytest.fixture
def repo(conn, tmp_path: Path):
    d = tmp_path / "auth"
    (d / "tests").mkdir(parents=True)
    (d / "tests" / "test_auth.py").write_text("def test_login(): pass\n")
    return repos.add_repo(conn, d)


@pytest.fixture
def task(conn, repo):
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    items.create_item(conn, kind="epic", title="v1", parent_key="AUTH")
    items.create_item(conn, kind="story", title="Login", parent_key="AUTH-1")
    it = items.create_item(conn, kind="task", title="Log in", parent_key="AUTH-2")
    return items.update_item(conn, it.key, expected_revision=items.require_item(conn, it.key).revision, repo_id=repo.id)


def _parent(conn) -> str:
    project = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    epic = items.create_item(conn, kind="epic", title="v1", parent_key=project.key)
    return items.create_item(conn, kind="story", title="Login", parent_key=epic.key).key


def test_create_item_rejects_a_chained_target(conn) -> None:
    parent = _parent(conn)
    with pytest.raises(runner.TargetError, match="shell metacharacter"):
        items.create_item(
            conn,
            kind="task",
            title="Log in",
            parent_key=parent,
            test_target="tests/test_auth.py::test_login; rm -rf /",
        )


def test_create_item_writes_nothing_when_the_target_is_rejected(conn) -> None:
    parent = _parent(conn)
    before_items = conn.execute("SELECT count(*) c FROM item").fetchone()["c"]
    before_events = conn.execute("SELECT count(*) c FROM event").fetchone()["c"]
    with pytest.raises(runner.TargetError):
        items.create_item(
            conn, kind="task", title="Log in", parent_key=parent,
            test_target="foo.py::t; rm -rf /",
        )
    assert conn.execute("SELECT count(*) c FROM item").fetchone()["c"] == before_items
    assert conn.execute("SELECT count(*) c FROM event").fetchone()["c"] == before_events


def test_update_item_rejects_a_chained_target(conn, task) -> None:
    with pytest.raises(runner.TargetError, match="shell metacharacter"):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, test_target="foo.py::t; rm -rf /")


def test_update_item_writes_nothing_when_the_target_is_rejected(conn, task) -> None:
    before_events = conn.execute("SELECT count(*) c FROM event").fetchone()["c"]
    with pytest.raises(runner.TargetError):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, test_target="foo.py::t; rm -rf /")
    after = items.require_item(conn, task.key)
    assert after.test_target is None
    assert conn.execute("SELECT count(*) c FROM event").fetchone()["c"] == before_events


def test_update_item_rejects_a_dot_dot_escape(conn, task) -> None:
    with pytest.raises(runner.TargetError, match=r"\.\."):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, test_target="../../etc/passwd::test_x")


def test_update_item_rejects_a_target_outside_the_repo(conn, task) -> None:
    with pytest.raises(runner.TargetError, match="outside the repo"):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, test_target="/etc/passwd::test_x")


def test_update_item_accepts_a_target_inside_the_repo(conn, task) -> None:
    it = items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, test_target="tests/test_auth.py::test_login")
    assert it.test_target == "tests/test_auth.py::test_login"


def test_containment_is_checked_against_a_repo_attached_in_the_same_call(
    conn, repo
) -> None:
    parent = _parent(conn)
    task = items.create_item(conn, kind="task", title="Loose", parent_key=parent)
    with pytest.raises(runner.TargetError, match="outside the repo"):
        items.update_item(
            conn, task.key, expected_revision=items.require_item(conn, task.key).revision, repo_id=repo.id, test_target="/etc/passwd::test_x"
        )


def test_an_item_with_no_repo_gets_syntax_checks_only(conn) -> None:
    task = items.create_item(conn, kind="task", title="Loose", parent_key=_parent(conn))
    # No repo attached, so containment cannot be checked — but syntax still is.
    it = items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, test_target="tests/test_x.py::test_y")
    assert it.test_target == "tests/test_x.py::test_y"
    with pytest.raises(runner.TargetError):
        items.update_item(conn, task.key, expected_revision=items.require_item(conn, task.key).revision, test_target="a.py::t; rm -rf /")
