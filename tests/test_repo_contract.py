from pathlib import Path
import subprocess

import pytest
import stubs

from onigiri import cli, config, db, items

TARGET = "tests/test_auth.py::test_login"
CONFIG = '[project]\nkey = "AUTH"\n\n' + stubs.config(
    test=stubs.stub(stubs.one_case(TARGET))
)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path / "home"))
    return tmp_path


def run(*args: str) -> int:
    argv = list(args)
    if argv and argv[0] in {"set", "mv", "claim", "renew", "release", "test"} and "--expected-revision" not in argv:
        conn = db.connect(config.db_path())
        try:
            item = items.get_item(conn, argv[1])
        finally:
            conn.close()
        if item is not None:
            argv.extend(("--expected-revision", str(item.revision)))
    return cli.main(argv)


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
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    subprocess.run(["git", "-C", str(d), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(d), "-c", "user.email=test@example.com",
         "-c", "user.name=Test", "commit", "-qm", "initial"], check=True,
    )

    run("repo", "add", str(d))
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH", "--repo", str(d))
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    run("add", "--kind", "task", "--title", "Log in", "--parent", "AUTH-2",
        "--repo", str(d), "--test", TARGET)

    before = _snapshot(d)
    assert run("test", "AUTH-3") == 0
    assert run("set", "AUTH-3", "--status", "done") == 0
    assert run("set", "AUTH-3", "--priority", "5") == 0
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
