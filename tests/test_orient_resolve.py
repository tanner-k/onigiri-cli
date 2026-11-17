"""Which Onigiri projects a folder belongs to: registered repo identity only."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from orient_helpers import add_worktree, git, make_repo, project, store

from onigiri import orient

ORIGIN = "git@github.com:Acme/App.git"


@pytest.mark.parametrize("url", [
    "git@github.com:Acme/App.git",
    "https://github.com/Acme/App",
    "https://github.com/Acme/App.git/",
    "ssh://git@github.com/Acme/App.git",
    "https://GitHub.com/Acme/App.git",
    "git+ssh://git@github.com:22/Acme/App",
])
def test_remote_url_forms_normalize_together(url: str) -> None:
    assert orient.normalize_remote(url) == "github.com/Acme/App"


@pytest.mark.parametrize("url", ["github.com:Acme/App.git", "github.com:Acme/App"])
def test_scp_form_without_a_user_normalizes_too(url: str) -> None:
    assert orient.normalize_remote(url) == "github.com/Acme/App"


def test_a_default_port_is_dropped_and_any_other_kept() -> None:
    assert orient.normalize_remote("ssh://git@host:22/team/repo") == "host/team/repo"
    assert orient.normalize_remote("https://host:443/team/repo") == "host/team/repo"
    assert orient.normalize_remote("ssh://git@host:2222/team/repo.git") == "host:2222/team/repo"
    assert orient.normalize_remote("ssh://git@host:2222/team/repo") \
        != orient.normalize_remote("ssh://git@host:3333/team/repo")


def test_a_local_path_remote_keeps_its_name() -> None:
    # /srv/app.git and /srv/app are different directories.
    assert orient.normalize_remote("/srv/app.git/") == "/srv/app.git"


def _keys(cwd: Path) -> list[str]:
    checkout = orient.locate(cwd)
    if checkout is None:
        return []
    conn = store()
    try:
        return [p.key for p in orient.tracked_projects(conn, checkout)]
    finally:
        conn.close()


def test_a_non_git_folder_is_not_a_checkout(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    assert orient.locate(tmp_path / "plain") is None


def test_a_checkout_matches_its_registered_origin_in_any_url_form(tmp_path: Path) -> None:
    registered = make_repo(tmp_path / "registered", "https://github.com/Acme/App")
    conn = store()
    project(conn, "APP", repo=registered)
    conn.close()
    other_clone = make_repo(tmp_path / "clone", ORIGIN)
    assert _keys(other_clone) == ["APP"]


def test_a_worktree_and_a_subfolder_resolve_to_the_same_project(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "app", ORIGIN)
    conn = store()
    project(conn, "APP", repo=repo)
    conn.close()
    (repo / "src" / "deep").mkdir(parents=True)
    tree = add_worktree(repo, tmp_path / "app-wt")
    assert _keys(tree) == ["APP"]
    assert _keys(repo / "src" / "deep") == ["APP"]


def test_a_repo_without_origin_resolves_by_its_main_root(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "local")
    conn = store()
    project(conn, "LOC", repo=repo)
    conn.close()
    (repo / "sub").mkdir()
    tree = add_worktree(repo, tmp_path / "local-wt")
    assert _keys(repo) == ["LOC"]
    assert _keys(repo / "sub") == ["LOC"]
    assert _keys(tree) == ["LOC"]


def test_a_repo_holding_several_projects_lists_each(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "portfolio", ORIGIN)
    conn = store()
    project(conn, "LPS", repo=repo)
    project(conn, "JDRC", repo=repo)
    project(conn, "ELSE")  # not linked
    conn.close()
    assert _keys(repo) == ["JDRC", "LPS"]


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_closed_projects_are_left_out(tmp_path: Path, status: str) -> None:
    repo = make_repo(tmp_path / "app", ORIGIN)
    conn = store()
    project(conn, "OLD", repo=repo, status=status)
    project(conn, "NEW", repo=repo, status="working")
    conn.close()
    assert _keys(repo) == ["NEW"]


def test_an_unregistered_repo_is_untracked_whatever_its_config_says(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "app", ORIGIN)
    (repo / ".onigiri.toml").write_text('[project]\nkey = "APP"\n')
    conn = store()
    project(conn, "APP")  # exists, but no repo links to it
    conn.close()
    assert _keys(repo) == []


def test_the_store_not_the_config_names_the_project(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "portfolio", ORIGIN)
    (repo / ".onigiri.toml").write_text('[project]\nkey = "FDE"\n')
    conn = store()
    project(conn, "LPS", repo=repo)
    project(conn, "FDE")
    conn.close()
    assert _keys(repo) == ["LPS"]


def test_a_git_that_hangs_resolves_to_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "app", ORIGIN)

    def hang(*args: object, **kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd="git", timeout=kwargs.get("timeout", 0))

    monkeypatch.setattr(orient.subprocess, "run", hang)
    assert orient.locate(repo) is None


def test_git_is_given_a_short_deadline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "app", ORIGIN)
    seen: list[float] = []
    real = subprocess.run

    def spy(*args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        seen.append(kwargs.get("timeout"))  # type: ignore[arg-type]
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(orient.subprocess, "run", spy)
    checkout = orient.locate(repo)
    monkeypatch.undo()
    assert checkout is not None and checkout.origin == git(repo, "remote", "get-url", "origin")
    assert len(seen) == 2 and all(t is not None and t <= orient.GIT_TIMEOUT <= 1.0 for t in seen)


def test_repos_on_different_ports_of_one_host_stay_apart(tmp_path: Path) -> None:
    first = make_repo(tmp_path / "first", "ssh://git@host:2222/team/repo.git")
    second = make_repo(tmp_path / "second", "ssh://git@host:3333/team/repo.git")
    conn = store()
    project(conn, "ONE", repo=first)
    project(conn, "TWO", repo=second)
    conn.close()
    clone = make_repo(tmp_path / "clone", "ssh://git@host:3333/team/repo")
    assert _keys(clone) == ["TWO"]


# --- Review fix (2026-11-05): no-origin repo registered from a worktree ----------


@pytest.fixture()
def registered_from_worktree(tmp_path: Path) -> dict[str, Path]:
    main = make_repo(tmp_path / "local")
    first = add_worktree(main, tmp_path / "local-wt1", "one")
    second = add_worktree(main, tmp_path / "local-wt2", "two")
    conn = store()
    project(conn, "LOC", repo=first)  # identity is first's path: no origin
    conn.close()
    return {"main": main, "first": first, "second": second}


@pytest.mark.parametrize("where", ["main", "first", "second"])
def test_a_repo_registered_from_a_worktree_resolves_from_every_checkout(
    registered_from_worktree: dict[str, Path], where: str
) -> None:
    assert _keys(registered_from_worktree[where]) == ["LOC"]


def test_resolving_never_rewrites_the_registry(registered_from_worktree: dict[str, Path]) -> None:
    conn = store()
    before = [tuple(r) for r in conn.execute("SELECT * FROM repo")]
    conn.close()
    assert _keys(registered_from_worktree["main"]) == ["LOC"]
    conn = store()
    assert [tuple(r) for r in conn.execute("SELECT * FROM repo")] == before
    conn.close()


def test_worktrees_are_listed_only_when_a_path_identity_needs_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "app", ORIGIN)
    conn = store()
    project(conn, "APP", repo=repo)
    conn.close()
    untracked = make_repo(tmp_path / "other", "git@github.com:Acme/Other.git")
    calls: list[list[str]] = []
    real = subprocess.run

    def spy(args, *rest, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(list(args))
        return real(args, *rest, **kwargs)

    monkeypatch.setattr(orient.subprocess, "run", spy)
    assert _keys(repo) == ["APP"]        # matched on the first pass
    assert _keys(untracked) == []        # only URL identities are registered
    assert not any("worktree" in call for call in calls)


def test_projects_registered_through_main_and_a_worktree_show_from_every_checkout(
    tmp_path: Path,
) -> None:
    # Re-review P2-5: a direct match on main hid the project registered via a worktree.
    main = make_repo(tmp_path / "local")
    first = add_worktree(main, tmp_path / "local-wt1", "one")
    second = add_worktree(main, tmp_path / "local-wt2", "two")
    conn = store()
    project(conn, "LOC", repo=first)
    project(conn, "MAIN", repo=main)
    conn.close()
    assert _keys(main) == _keys(first) == _keys(second) == ["LOC", "MAIN"]
