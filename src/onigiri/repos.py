"""Managed repositories: identity, registration, and lookup.

A repo's identity is its ``origin`` remote URL when it has one, and its
absolute path otherwise. The remote is the better identity because it survives
the directory being moved or cloned to a second machine; the path is the honest
fallback for a repo that was never pushed anywhere.
"""

from __future__ import annotations

import sqlite3
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

from onigiri import keys
from onigiri.models import Repo
from onigiri.runner import REPORT_SLOT

GIT_TIMEOUT = 10  # seconds; `git remote get-url` is local and instant
CONFIG_NAME = ".onigiri.toml"
DEFAULT_TIMEOUT = 300  # seconds
COMMANDS: tuple[str, ...] = ("test", "collect", "lint")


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
        expanded = Path(ident).expanduser()
        # add_repo stores the resolved path, so a path typed through a symlink
        # (/tmp on macOS is /private/tmp) has to be resolved to match it.
        row = conn.execute(
            "SELECT * FROM repo WHERE path = ? OR path = ? OR path = ?",
            (ident, str(expanded), str(expanded.resolve())),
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
        return repo_for_item(conn, ident)
    return Repo.from_row(row)


def repo_for_item(conn: sqlite3.Connection, key: str) -> Repo | None:
    """The repo attached to this item, or to its nearest attached ancestor.

    Repos are normally attached at the project, while targets live on tasks, so
    the lookup has to walk up. The materialized ``path`` column makes that a
    single read plus a lookup per level instead of a recursive query.
    """
    row = conn.execute("SELECT path FROM item WHERE key = ?", (key,)).fetchone()
    if row is None:
        return None
    for ancestor in reversed(row["path"].split("/")):
        found = conn.execute(
            "SELECT r.* FROM repo r JOIN item i ON i.repo_id = r.id WHERE i.key = ?",
            (ancestor,),
        ).fetchone()
        if found is not None:
            return Repo.from_row(found)
    return None


def require_repo(conn: sqlite3.Connection, ident: str) -> Repo:
    """The repo matching ``ident``.

    Raises:
        KeyError: no repo matches. Register one with ``oni repo add PATH``.
    """
    repo = get_repo(conn, ident)
    if repo is None:
        raise KeyError(f"no repo matching {ident!r}; add one with `oni repo add PATH`")
    return repo


class ConfigError(Exception):
    """A repo's ``.onigiri.toml`` is missing, malformed, or incomplete."""


@dataclass(frozen=True, slots=True)
class RepoConfig:
    """The git-tracked half of the trust boundary.

    Every field here came from a file in the repo, not from the database. No
    agent, voice memo, or CLI flag can change what ends up in ``test``.
    """

    key: str | None
    test: str | None
    collect: str | None
    lint: str | None
    timeout: int


def config_path(repo: Repo) -> Path:
    """Where this repo's config lives."""
    return Path(repo.path) / CONFIG_NAME


def load_config(repo: Repo) -> RepoConfig:
    """Parse ``.onigiri.toml`` at the repo root.

    Raises:
        ConfigError: the file is absent, unreadable, not valid TOML, or has a
            field of the wrong type. Every message names both the file and the
            repo, because the caller is usually looking at neither.
    """
    path = config_path(repo)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise ConfigError(
            f"{path} not found — repo {repo.identity} has no {CONFIG_NAME}"
        ) from None
    except OSError as exc:
        raise ConfigError(f"{path} unreadable ({exc}) — repo {repo.identity}") from exc

    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path} is not valid TOML ({exc}) — repo {repo.identity}") from exc

    project = data.get("project", {})
    commands = data.get("commands", {})
    limits = data.get("limits", {})
    for name, table in (("project", project), ("commands", commands), ("limits", limits)):
        if not isinstance(table, dict):
            raise ConfigError(f"{path}: [{name}] must be a table — repo {repo.identity}")

    resolved: dict[str, str | None] = {}
    for name in COMMANDS:
        value = commands.get(name)
        if value is not None and not isinstance(value, str):
            raise ConfigError(
                f"{path}: commands.{name} must be a string — repo {repo.identity}"
            )
        resolved[name] = value

    # The `test` command is the one whose result is believed, so it is the one
    # that must produce evidence. Rejected here rather than at run time: a
    # config that cannot yield a trustworthy verdict is broken the moment it is
    # read, and finding that out at the Done gate is three days too late.
    test = resolved["test"]
    if test and REPORT_SLOT not in test:
        raise ConfigError(
            f"{path}: commands.test has no {REPORT_SLOT} slot — repo {repo.identity}."
            f" Onigiri reads the verdict from the target's testcase in a JUnit"
            f" report, because an exit code is not evidence the target ran."
            f" Write it as e.g. `uv run pytest --junitxml={REPORT_SLOT} {{target}}`"
        )

    timeout = limits.get("timeout", DEFAULT_TIMEOUT)
    # bool is a subclass of int; `timeout = true` would otherwise become 1 second.
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        raise ConfigError(
            f"{path}: limits.timeout must be a positive integer, got {timeout!r}"
            f" — repo {repo.identity}"
        )

    key = project.get("key")
    if key is not None and not isinstance(key, str):
        raise ConfigError(f"{path}: project.key must be a string — repo {repo.identity}")

    return RepoConfig(
        key=key,
        test=resolved["test"],
        collect=resolved["collect"],
        lint=resolved["lint"],
        timeout=timeout,
    )


def require_command(repo: Repo, cfg: RepoConfig, name: str) -> str:
    """The named command template.

    Raises:
        ConfigError: the repo does not configure it. Onigiri refuses rather than
            guessing a default — a guessed test command is a command nobody
            reviewed, which is the whole thing this design exists to prevent.
    """
    if name not in COMMANDS:
        raise ValueError(f"unknown command {name!r}; expected one of {COMMANDS}")
    template = getattr(cfg, name)
    if not template:
        raise ConfigError(
            f"repo {repo.identity} has no [commands].{name} in {config_path(repo)};"
            f" add one — Onigiri will not guess a command"
        )
    return template
