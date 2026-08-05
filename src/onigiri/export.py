"""The markdown projection: one index, one file per project, one per note.

A build artifact, not a store. Nothing reads these files back, and deleting them
is a rebuild — which is only true because the output is ordered by key and slug
rather than by row order, and because the one time-dependent byte comes from the
injected clock.

It never writes into a managed repo. Repo to planner is a name; planner to repo
is nothing (``docs/testing.md`` §6).
"""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path

from onigiri import config, keys, query, repos
from onigiri.brief import CLOSED
from onigiri.models import Item, Note

#: Ceiling on rows read per query. An export that hits this is an export that
#: needs pagination, not a bigger constant.
LIMIT = 5000

GIT_TIMEOUT = 30  # seconds; every git call here is local

#: Subdirectories this module owns outright. Files it did not just write are
#: removed from these and from nowhere else, so a hand-written README survives.
MANAGED: tuple[str, ...] = ("projects", "notes")

#: Presence of this file in a directory means Onigiri already owns it: a prior
#: export ran there, so pruning ``MANAGED`` subdirectories on future runs is
#: expected rather than surprising. A directory without it is somebody else's —
#: a notes vault, an Obsidian folder — and a `.md`-pruning tool has no business
#: guessing that it may write there.
OWNERSHIP_MARKER = ".onigiri-export"


class ExportError(Exception):
    """The export cannot be written where it was asked to go."""


def default_dir() -> Path:
    """Where ``oni export --md`` writes when given no directory."""
    return config.home() / "export"


def _guard(conn: sqlite3.Connection, directory: Path) -> None:
    """Refuse to write into, or under, a registered repo.

    Raises:
        ExportError: ``directory`` is a managed repo or lives inside one.
    """
    resolved = directory.resolve()
    for repo in repos.list_repos(conn):
        root = Path(repo.path).resolve()
        if resolved == root or root in resolved.parents:
            raise ExportError(
                f"refusing to export into {resolved}: it is the managed repo"
                f" {repo.identity}, or inside it. Onigiri writes nothing into a"
                f" repo it tests — a status in two places is a status that"
                f" disagrees with itself."
            )


def _check_ownership(target: Path) -> None:
    """Refuse a non-empty directory this module does not already own.

    Raises:
        ExportError: ``target`` exists, is non-empty, and carries no
            :data:`OWNERSHIP_MARKER`. Writing anyway would prune ``.md`` files
            under ``projects/`` and ``notes/`` inside someone else's directory —
            a notes vault most of all, since ``notes/`` is one of the most
            common subdirectory names there is.
    """
    if not target.exists() or (target / OWNERSHIP_MARKER).exists():
        return
    # Dotfiles don't count: a freshly `git init`-ed destination for --commit has
    # nothing in it but `.git`, and that is not a reason to refuse.
    visible = [p for p in target.iterdir() if not p.name.startswith(".")]
    if visible:
        raise ExportError(
            f"refusing to export into {target}: it is not empty and Onigiri has"
            f" not exported there before. Onigiri prunes .md files under"
            f" projects/ and notes/ in a directory it owns — pointed at your"
            f" own files, that is data loss. Point --md at an empty directory,"
            f" or one Onigiri already exported into."
        )


def _flag(item: Item) -> str:
    return f" [{item.test_status}]" if item.test_status != "none" else ""


def _due(item: Item) -> str:
    return f" — due {item.due}" if item.due else ""


def render_project(conn: sqlite3.Connection, key: str) -> str:
    """One project and its whole subtree, indented by depth.

    Raises:
        KeyError: no item with that key.
    """
    rows = query.tree(conn, key)
    root = rows[0][1]
    lines = [f"# {root.key} — {root.title}", ""]
    for depth, item in rows[1:]:
        indent = "  " * (depth - 1)
        lines.append(
            f"{indent}- {item.key} {item.kind} {item.status}"
            f"{_flag(item)} {item.title}{_due(item)}"
        )
    lines.append("")
    return "\n".join(lines)


def render_note(note: Note) -> str:
    """One note, body verbatim. The storage format is already markdown."""
    meta = f"kind: {note.kind or 'note'} · created: {note.created_at}"
    return f"# {note.title}\n\n{meta}\n\n{note.body}\n"


def render_index(conn: sqlite3.Connection, *, at: str | None = None) -> str:
    """The summary page: every project, what is red, what is unfiled."""
    ts = at or keys.now()
    projects = sorted(
        query.list_items(conn, kind="project", limit=LIMIT), key=lambda i: i.key
    )
    lines = [
        f"# Onigiri — {ts[:10]}",
        "",
        "Generated from the database. Nothing reads this file back.",
        "",
        "## Projects",
        "",
        "| Key | Title | Status | Open | Red |",
        "|---|---|---|---|---|",
    ]
    for project in projects:
        descendants = [item for _, item in query.tree(conn, project.key)[1:]]
        open_count = sum(1 for i in descendants if i.status not in CLOSED)
        red_count = sum(1 for i in descendants if i.test_status == "red")
        lines.append(
            f"| [{project.key}](projects/{project.key}.md) | {project.title} "
            f"| {project.status} | {open_count} | {red_count} |"
        )

    unfiled = query.unfiled(conn)
    lines += ["", "## Unfiled", ""]
    entries = [
        *(f"- item `{i.key}` {i.title}" for i in unfiled["items"]),
        *(f"- note [{n.title}](notes/{n.slug}.md)" for n in unfiled["notes"]),
        *(f"- goal `{g.slug}` {g.title}" for g in unfiled["goals"]),
    ]
    lines += entries or ["- nothing"]
    lines.append("")
    return "\n".join(lines)


def write_markdown(
    conn: sqlite3.Connection,
    directory: Path | str | None = None,
    *,
    at: str | None = None,
) -> list[Path]:
    """Render the whole export, removing anything stale it owns.

    Args:
        conn: Open database connection.
        directory: Destination. Defaults to :func:`default_dir`.
        at: Injected clock, for the index header.

    Returns:
        Every file written, sorted.

    Raises:
        ExportError: the destination is a managed repo, or inside one, or is a
            non-empty directory Onigiri does not already own.
    """
    target = Path(directory) if directory is not None else default_dir()
    _guard(conn, target)
    _check_ownership(target)

    target.mkdir(parents=True, exist_ok=True)
    (target / OWNERSHIP_MARKER).touch()
    for name in MANAGED:
        (target / name).mkdir(parents=True, exist_ok=True)

    written: list[Path] = []

    index = target / "index.md"
    index.write_text(render_index(conn, at=at), encoding="utf-8")
    written.append(index)

    for project in query.list_items(conn, kind="project", limit=LIMIT):
        path = target / "projects" / f"{project.key}.md"
        path.write_text(render_project(conn, project.key), encoding="utf-8")
        written.append(path)

    for row in conn.execute("SELECT * FROM note ORDER BY slug"):
        note = Note.from_row(row)
        path = target / "notes" / f"{note.slug}.md"
        path.write_text(render_note(note), encoding="utf-8")
        written.append(path)

    # Anything left in a directory this module owns belonged to a row that is
    # gone. Without this the second run is not identical to the first, and the
    # rebuild invariant is a claim rather than a fact.
    keep = set(written)
    for name in MANAGED:
        for stale in (target / name).glob("*.md"):
            if stale not in keep:
                stale.unlink()

    return sorted(written)


#: Author of the export repo's commits. Set repo-locally by :func:`git_init`,
#: never globally. These commits are made by Onigiri on a schedule, not by the
#: human, so attributing them here is honest as well as convenient.
COMMIT_NAME = "onigiri"
COMMIT_EMAIL = "onigiri@localhost"


def git_init(directory: Path) -> None:
    """Initialize ``directory`` as a git repository, with an identity to commit as.

    Only ever called on :func:`default_dir` — Onigiri's own export directory,
    where nothing else could have set up a repo, so doing it here is not
    presumptuous. A user-supplied ``DIR`` never reaches this: :func:`git_commit`
    keeps refusing those with its existing error, which is correct for a
    directory that belongs to the user.

    The identity is set **repo-locally** because `git commit` fails outright
    with "Author identity unknown" when no `user.name`/`user.email` can be
    resolved. Relying on the machine's global config would make the nightly
    export agent work on a developer's laptop and fail on a fresh machine — in
    a log nobody reads, which is the failure this whole path exists to avoid.
    Nothing is written to the user's global config, and nothing pushes from
    this repo.
    """
    directory.mkdir(parents=True, exist_ok=True)
    _git(directory, "init", "--quiet")
    _git(directory, "config", "user.email", COMMIT_EMAIL)
    _git(directory, "config", "user.name", COMMIT_NAME)


def _git(directory: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """One local git call, argv only, never a shell.

    Raises:
        ExportError: git is missing, timed out, or exited non-zero.
    """
    try:
        return subprocess.run(
            ["git", "-C", str(directory), *args],
            shell=False,
            check=True,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
        )
    except FileNotFoundError as exc:
        raise ExportError("git is not on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise ExportError(f"git {' '.join(args)} timed out in {directory}") from exc
    except subprocess.CalledProcessError as exc:
        raise ExportError(
            f"git {' '.join(args)} failed in {directory}: {exc.stderr.strip()}"
        ) from exc


def git_commit(directory: Path, *, message: str) -> str | None:
    """Stage and commit everything under ``directory``.

    Args:
        directory: A git work tree. Never a managed repo — :func:`write_markdown`
            has already refused those before anything reaches here.
        message: Commit message.

    Returns:
        The new commit SHA, or None when there was nothing to commit.

    Raises:
        ExportError: ``directory`` is not a git repository, or git failed.
    """
    if not (directory / ".git").exists():
        raise ExportError(
            f"{directory} is not a git repository;"
            f" run `git -C {directory} init` first, or drop --commit"
        )
    _git(directory, "add", "--all")
    if not _git(directory, "status", "--porcelain").stdout.strip():
        return None
    _git(directory, "commit", "--message", message)
    return _git(directory, "rev-parse", "HEAD").stdout.strip()
