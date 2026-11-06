"""Fixtures shared by the ``oni orient`` tests: real Git checkouts and a seeded store.

Every store is the conftest ``ONIGIRI_HOME`` temp directory.
"""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path

from onigiri import config, db, items, repos
from onigiri.models import Item

_IDENTITY = ["-c", "user.email=test@example.com", "-c", "user.name=Test"]


def git(path: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(path), *args], check=True,
                          capture_output=True, text=True)
    return done.stdout.strip()


def make_repo(path: Path, origin: str | None = None) -> Path:
    """A Git repo with one empty commit, so worktrees can branch from it."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q")
    git(path, *_IDENTITY, "commit", "-q", "--allow-empty", "-m", "init")
    if origin is not None:
        git(path, "remote", "add", "origin", origin)
    return path


def add_worktree(repo: Path, dest: Path, branch: str = "wt") -> Path:
    git(repo, "worktree", "add", "-q", "-b", branch, str(dest))
    return dest


def store() -> sqlite3.Connection:
    """A writable connection to the test store, schema applied."""
    conn = db.connect(config.db_path())
    db.init_schema(conn)
    return conn


def project(
    conn: sqlite3.Connection,
    key: str,
    title: str | None = None,
    *,
    repo: Path | None = None,
    status: str | None = None,
) -> Item:
    """A project, linked to the repo registered at ``repo`` when given."""
    item = items.create_item(conn, kind="project", title=title or key, project_slug=key)
    if repo is not None:
        registered = repos.add_repo(conn, repo)
        item = items.update_item(conn, item.key, repo_id=registered.id,
                                 expected_revision=item.revision)
    if status is not None:
        item = items.update_item(conn, item.key, status=status,
                                 expected_revision=item.revision)
    return item
