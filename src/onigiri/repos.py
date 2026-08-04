"""Managed repositories: identity, registration, and lookup.

A repo's identity is its ``origin`` remote URL when it has one, and its
absolute path otherwise. The remote is the better identity because it survives
the directory being moved or cloned to a second machine; the path is the honest
fallback for a repo that was never pushed anywhere.
"""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path

from onigiri import keys
from onigiri.models import Repo

GIT_TIMEOUT = 10  # seconds; `git remote get-url` is local and instant


def identity_of(path: Path) -> str:
    """Stable identity for the repo at ``path``.

    The ``origin`` remote URL when git can produce one, else the absolute path.
    A missing ``git`` binary, a directory that is not a repo, and a repo with no
    ``origin`` all fall back the same way — none of them is an error.
    """
    resolved = path.resolve()
    try:
        done = subprocess.run(
            ["git", "-C", str(resolved), "remote", "get-url", "origin"],
            shell=False,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return str(resolved)
    url = done.stdout.strip()
    return url if done.returncode == 0 and url else str(resolved)


def add_repo(
    conn: sqlite3.Connection, path: Path | str, *, at: str | None = None
) -> Repo:
    """Register a repo, or refresh the stored path of one already registered.

    Returns:
        The registered repo.

    Raises:
        ValueError: ``path`` is not an existing directory.
    """
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_dir():
        raise ValueError(f"not a directory: {resolved}")

    identity = identity_of(resolved)
    row = conn.execute(
        "SELECT * FROM repo WHERE identity = ?", (identity,)
    ).fetchone()
    if row is not None:
        if row["path"] != str(resolved):
            conn.execute(
                "UPDATE repo SET path = ? WHERE id = ?", (str(resolved), row["id"])
            )
            conn.commit()
        return require_repo(conn, identity)

    conn.execute(
        "INSERT INTO repo (identity, path, added_at) VALUES (?,?,?)",
        (identity, str(resolved), at or keys.now()),
    )
    conn.commit()
    return require_repo(conn, identity)


def list_repos(conn: sqlite3.Connection) -> list[Repo]:
    """Every registered repo, ordered by path so the listing is stable."""
    rows = conn.execute("SELECT * FROM repo ORDER BY path").fetchall()
    return [Repo.from_row(r) for r in rows]


def get_repo(conn: sqlite3.Connection, ident: str) -> Repo | None:
    """Find a repo by identity, absolute path, directory name, or item key.

    Four lookups because four things get typed at this argument: the remote URL
    from `oni repo ls`, a path from a shell tab-complete, the bare directory
    name, and a project key like ``AUTH`` from the rest of the CLI.
    """
    row = conn.execute("SELECT * FROM repo WHERE identity = ?", (ident,)).fetchone()
    if row is None:
        expanded = str(Path(ident).expanduser())
        row = conn.execute(
            "SELECT * FROM repo WHERE path = ? OR path = ?",
            (ident, expanded),
        ).fetchone()
    if row is None:
        # Basename match. LIKE would need escaping; comparing the last segment
        # in SQL is not worth it, so filter in Python over a tiny table.
        matches = [r for r in list_repos(conn) if Path(r.path).name == ident]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return None
    if row is None:
        # Raw SQL rather than importing items — repos must not depend on items.
        row = conn.execute(
            "SELECT r.* FROM repo r JOIN item i ON i.repo_id = r.id WHERE i.key = ?",
            (ident,),
        ).fetchone()
    return Repo.from_row(row) if row else None


def require_repo(conn: sqlite3.Connection, ident: str) -> Repo:
    """The repo matching ``ident``.

    Raises:
        KeyError: no repo matches. Register one with ``oni repo add PATH``.
    """
    repo = get_repo(conn, ident)
    if repo is None:
        raise KeyError(f"no repo matching {ident!r}; add one with `oni repo add PATH`")
    return repo
