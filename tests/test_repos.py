import subprocess
from pathlib import Path

import pytest

from onigiri import items, repos


def _git(path: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """A directory that is a git repo with an origin remote."""
    p = tmp_path / "auth"
    p.mkdir()
    _git(p, "init", "-q")
    _git(p, "remote", "add", "origin", "https://github.com/example/auth.git")
    return p


@pytest.fixture
def plain_dir(tmp_path: Path) -> Path:
    """A directory that is not a git repo. tmp_path has no git repo above it."""
    p = tmp_path / "plain"
    p.mkdir()
    return p


def test_identity_is_the_origin_remote(git_repo: Path) -> None:
    assert repos.identity_of(git_repo) == "https://github.com/example/auth.git"


def test_identity_falls_back_to_the_absolute_path(plain_dir: Path) -> None:
    assert repos.identity_of(plain_dir) == str(plain_dir.resolve())


def test_add_repo_stores_identity_and_absolute_path(conn, git_repo: Path) -> None:
    repo = repos.add_repo(conn, git_repo)
    assert repo.identity == "https://github.com/example/auth.git"
    assert repo.path == str(git_repo.resolve())
    assert repo.added_at


def test_add_repo_is_idempotent_on_identity(conn, git_repo: Path) -> None:
    first = repos.add_repo(conn, git_repo)
    second = repos.add_repo(conn, git_repo)
    assert first.id == second.id
    assert len(repos.list_repos(conn)) == 1


def test_add_repo_refreshes_the_path_when_a_repo_moves(
    conn, git_repo: Path, tmp_path: Path
) -> None:
    original = repos.add_repo(conn, git_repo)
    moved = tmp_path / "auth-moved"
    git_repo.rename(moved)
    again = repos.add_repo(conn, moved)
    assert again.id == original.id
    assert again.path == str(moved.resolve())


def test_add_repo_rejects_a_path_that_is_not_a_directory(conn, tmp_path: Path) -> None:
    missing = tmp_path / "nope"
    with pytest.raises(ValueError, match="not a directory"):
        repos.add_repo(conn, missing)


def test_list_repos_is_ordered_by_path(conn, tmp_path: Path) -> None:
    for name in ("zeta", "alpha"):
        d = tmp_path / name
        d.mkdir()
        repos.add_repo(conn, d)
    found = repos.list_repos(conn)
    assert [Path(r.path).name for r in found] == ["alpha", "zeta"]


def test_get_repo_by_identity_path_or_basename(conn, git_repo: Path) -> None:
    added = repos.add_repo(conn, git_repo)
    assert repos.get_repo(conn, added.identity).id == added.id
    assert repos.get_repo(conn, str(git_repo.resolve())).id == added.id
    assert repos.get_repo(conn, "auth").id == added.id


def test_get_repo_returns_none_for_an_unknown_ident(conn) -> None:
    assert repos.get_repo(conn, "nothing-like-this") is None


def test_require_repo_raises_with_the_ident_in_the_message(conn) -> None:
    with pytest.raises(KeyError, match="nothing-like-this"):
        repos.require_repo(conn, "nothing-like-this")


def test_get_repo_resolves_an_item_key_to_its_repo(conn, git_repo: Path) -> None:
    added = repos.add_repo(conn, git_repo)
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    items.update_item(conn, "AUTH", expected_revision=items.require_item(conn, "AUTH").revision, repo_id=added.id)
    assert repos.get_repo(conn, "AUTH").id == added.id


def test_update_item_records_a_repo_id_event(conn, git_repo: Path) -> None:
    added = repos.add_repo(conn, git_repo)
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    it = items.update_item(conn, "AUTH", expected_revision=items.require_item(conn, "AUTH").revision, repo_id=added.id, actor="human")
    assert it.repo_id == added.id
    row = conn.execute(
        "SELECT field, new FROM event WHERE item_key = 'AUTH' AND field = 'repo_id'"
    ).fetchone()
    assert row["new"] == str(added.id)


def test_get_repo_matches_a_path_typed_through_a_symlink(conn, tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    added = repos.add_repo(conn, real)
    link = tmp_path / "link"
    link.symlink_to(real)
    assert repos.get_repo(conn, str(link)).id == added.id
