import shlex
import sys
from pathlib import Path

import pytest

from onigiri import cli

PY = shlex.quote(sys.executable)
CONFIG = (
    "[project]\n"
    'key = "AUTH"\n\n'
    "[commands]\n"
    f'test = "{PY} -c pass {{target}}"\n'
)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path / "home"))
    return tmp_path


def run(*args: str) -> int:
    return cli.main(list(args))


def _snapshot(root: Path) -> dict[str, float]:
    return {
        str(p.relative_to(root)): p.stat().st_mtime
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_onigiri_never_writes_into_a_managed_repo(home, tmp_path) -> None:
    """Planner state in the repo is the failure mode this rule exists to stop.

    Status on disk and status in the database disagree, and a dispatcher loops
    forever on work it already finished. Repo to planner is a name; planner to
    repo is nothing at all.
    """
    d = tmp_path / "auth"
    (d / "tests").mkdir(parents=True)
    (d / "tests" / "test_auth.py").write_text("def test_login(): pass\n")
    (d / ".onigiri.toml").write_text(CONFIG, encoding="utf-8")

    run("repo", "add", str(d))
    run("add", "--kind", "task", "--title", "Log in", "--slug", "AUTH",
        "--repo", str(d), "--test", "tests/test_auth.py::test_login")

    before = _snapshot(d)
    assert run("test", "AUTH-1") == 0
    assert run("set", "AUTH-1", "--status", "done") == 0
    assert run("set", "AUTH-1", "--priority", "5") == 0
    assert _snapshot(d) == before, "Onigiri wrote into the managed repo"


def test_the_project_key_is_read_but_never_written(home, tmp_path) -> None:
    d = tmp_path / "auth"
    d.mkdir()
    (d / ".onigiri.toml").write_text(CONFIG, encoding="utf-8")
    original = (d / ".onigiri.toml").read_text(encoding="utf-8")

    run("repo", "add", str(d))
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH",
        "--repo", str(d))
    assert (d / ".onigiri.toml").read_text(encoding="utf-8") == original
