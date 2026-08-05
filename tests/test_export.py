import sqlite3
import subprocess
from pathlib import Path

import pytest

from onigiri import docs, export, items, repos


def _git(directory: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(directory), *args],
        check=True, capture_output=True, text=True,
    )


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    """An empty git repo to export into. Not a managed repo — that is the point."""
    directory = tmp_path / "vault"
    directory.mkdir()
    _git(directory, "init", "--quiet")
    _git(directory, "config", "user.email", "test@example.invalid")
    _git(directory, "config", "user.name", "Test")
    return directory


def _seed(conn: sqlite3.Connection) -> None:
    """One project with a full chain, plus a note and a loose task."""
    items.create_item(
        conn, kind="project", title="Auth", project_slug="AUTH",
        at="2026-08-04T09:00:00",
    )
    epic = items.create_item(
        conn, kind="epic", title="v1", parent_key="AUTH", at="2026-08-04T09:00:00"
    ).key
    story = items.create_item(
        conn, kind="story", title="Login", parent_key=epic, at="2026-08-04T09:00:00"
    ).key
    items.create_item(
        conn, kind="task", title="Write the parser", parent_key=story,
        due="2026-08-09", at="2026-08-04T09:00:00",
    )
    items.create_item(
        conn, kind="task", title="Loose end", project_slug="INBOX",
        at="2026-08-04T09:00:00",
    )
    docs.create_note(conn, title="A decision", body="we chose sqlite",
                     kind="decision", at="2026-08-04T09:00:00")


def test_index_lists_every_project(conn: sqlite3.Connection) -> None:
    _seed(conn)
    text = export.render_index(conn, at="2026-08-04T18:00:00")
    assert "# Onigiri — 2026-08-04" in text
    assert "AUTH" in text
    assert "Auth" in text


def test_index_counts_open_and_red_work(conn: sqlite3.Connection) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-3", test_status="red", at="2026-08-04T10:00:00")
    text = export.render_index(conn, at="2026-08-04T18:00:00")
    # epic + story + task are open, one of them is red
    assert "| 3 | 1 |" in text


def test_index_lists_unfiled_work(conn: sqlite3.Connection) -> None:
    _seed(conn)
    text = export.render_index(conn, at="2026-08-04T18:00:00")
    assert "Loose end" in text
    assert "A decision" in text


def test_project_file_renders_the_whole_tree(conn: sqlite3.Connection) -> None:
    _seed(conn)
    text = export.render_project(conn, "AUTH")
    assert "# AUTH — Auth" in text
    assert "AUTH-1" in text and "AUTH-2" in text and "AUTH-3" in text
    assert "due 2026-08-09" in text


def test_project_file_indents_by_depth(conn: sqlite3.Connection) -> None:
    _seed(conn)
    lines = export.render_project(conn, "AUTH").splitlines()
    epic = next(x for x in lines if "AUTH-1" in x)
    task = next(x for x in lines if "AUTH-3" in x)
    assert len(task) - len(task.lstrip()) > len(epic) - len(epic.lstrip())


def test_note_file_keeps_the_body_verbatim(conn: sqlite3.Connection) -> None:
    note = docs.create_note(conn, title="A decision", body="line one\nline two",
                            at="2026-08-04T09:00:00")
    text = export.render_note(note)
    assert "# A decision" in text
    assert "line one\nline two" in text


def test_write_creates_the_expected_layout(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    _seed(conn)
    written = export.write_markdown(conn, tmp_path / "out", at="2026-08-04T18:00:00")
    names = sorted(p.relative_to(tmp_path / "out").as_posix() for p in written)
    assert names == ["index.md", "notes/a-decision.md", "projects/AUTH.md"]


def test_regenerating_produces_identical_files(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """Spec §15: deleting a derived artifact must be a rebuild, never a change."""
    _seed(conn)
    target = tmp_path / "out"
    first = {
        p.relative_to(target).as_posix(): p.read_bytes()
        for p in export.write_markdown(conn, target, at="2026-08-04T18:00:00")
    }
    for path in sorted(target.rglob("*.md")):
        path.unlink()
    second = {
        p.relative_to(target).as_posix(): p.read_bytes()
        for p in export.write_markdown(conn, target, at="2026-08-04T18:00:00")
    }
    assert second == first


def test_a_stale_file_is_removed(conn: sqlite3.Connection, tmp_path: Path) -> None:
    _seed(conn)
    target = tmp_path / "out"
    export.write_markdown(conn, target, at="2026-08-04T18:00:00")
    stale = target / "projects" / "GONE.md"
    stale.write_text("a project that no longer exists", encoding="utf-8")
    export.write_markdown(conn, target, at="2026-08-04T18:00:00")
    assert not stale.exists()


def test_a_file_outside_the_managed_directories_survives(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    target = tmp_path / "out"
    # write_markdown first, establishing ownership (the marker) — only then is
    # planting a foreign file into an Onigiri-owned directory the scenario this
    # test means to cover, rather than a directory nobody has claimed yet.
    export.write_markdown(conn, target, at="2026-08-04T18:00:00")
    handwritten = target / "README.md"
    handwritten.write_text("mine", encoding="utf-8")
    export.write_markdown(conn, target, at="2026-08-04T18:00:00")
    assert handwritten.read_text(encoding="utf-8") == "mine"


def test_a_non_empty_unmarked_directory_is_refused(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """The Critical fix: Onigiri must not prune .md files in a directory it has
    never exported into before — a notes vault most of all, since `notes/` is
    among the most common subdirectory names a markdown vault has."""
    target = tmp_path / "vault"
    (target / "notes").mkdir(parents=True)
    (target / "notes" / "2026-standup.md").write_text("mine", encoding="utf-8")
    (target / "projects").mkdir()
    (target / "projects" / "roadmap.md").write_text("mine too", encoding="utf-8")
    (target / "README.md").write_text("also mine", encoding="utf-8")

    with pytest.raises(export.ExportError, match="not empty"):
        export.write_markdown(conn, target, at="2026-08-04T18:00:00")

    assert (target / "notes" / "2026-standup.md").read_text(encoding="utf-8") == "mine"
    assert (target / "projects" / "roadmap.md").read_text(encoding="utf-8") == "mine too"
    assert (target / "README.md").read_text(encoding="utf-8") == "also mine"
    assert not (target / "index.md").exists()


def test_writing_into_a_managed_repo_is_refused(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    code = tmp_path / "code"
    code.mkdir()
    repos.add_repo(conn, code, at="2026-08-04T09:00:00")
    with pytest.raises(export.ExportError, match="managed repo"):
        export.write_markdown(conn, code, at="2026-08-04T18:00:00")


def test_writing_below_a_managed_repo_is_refused(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    code = tmp_path / "code"
    (code / "docs").mkdir(parents=True)
    repos.add_repo(conn, code, at="2026-08-04T09:00:00")
    with pytest.raises(export.ExportError, match="managed repo"):
        export.write_markdown(conn, code / "docs", at="2026-08-04T18:00:00")


def test_git_commit_returns_the_new_sha(
    conn: sqlite3.Connection, vault: Path
) -> None:
    _seed(conn)
    export.write_markdown(conn, vault, at="2026-08-04T18:00:00")
    sha = export.git_commit(vault, message="export 2026-08-04")
    assert sha is not None and len(sha) == 40


def test_git_commit_is_a_no_op_when_nothing_changed(
    conn: sqlite3.Connection, vault: Path
) -> None:
    export.write_markdown(conn, vault, at="2026-08-04T18:00:00")
    export.git_commit(vault, message="first")
    assert export.git_commit(vault, message="second") is None


def test_git_commit_refuses_a_directory_that_is_not_a_repo(tmp_path: Path) -> None:
    with pytest.raises(export.ExportError, match="not a git repository"):
        export.git_commit(tmp_path, message="nope")


def _git_out(directory: Path, *args: str) -> str:
    """Like _git, but hands back stdout — the local _git returns None."""
    return subprocess.run(
        ["git", "-C", str(directory), *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def test_git_init_sets_a_repo_local_identity(tmp_path: Path) -> None:
    """`git commit` fails outright when no user.name/user.email resolves.

    Relying on the machine's global config made the nightly export work on a
    developer laptop and fail on a fresh CI runner with "empty ident name".
    git_init sets the identity in the repo it creates, so the unattended agent
    does not depend on how the machine happens to be configured.
    """
    directory = tmp_path / "export"
    export.git_init(directory)
    assert _git_out(directory, "config", "--local", "user.name") == export.COMMIT_NAME
    assert _git_out(directory, "config", "--local", "user.email") == export.COMMIT_EMAIL


def test_git_init_keeps_the_identity_repo_local(tmp_path: Path) -> None:
    """Onigiri never edits the user's global git config, only the repo it made."""
    directory = tmp_path / "export"
    export.git_init(directory)
    # --local reads .git/config and nothing else, so a hit proves repo scope.
    assert "onigiri" in (directory / ".git" / "config").read_text()
