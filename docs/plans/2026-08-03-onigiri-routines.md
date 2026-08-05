# Onigiri Routines Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Onigiri tell you what to do in the morning and what happened by evening — a persisted brief and digest pushed to your phone, a subscribable calendar of everything with a due date, and launchd agents that fire all of it on schedule.

**Architecture:** Every routine writes to SQLite **first** and pushes **second**. The brief and the digest are `note` rows before a single byte reaches the network, so a dead ntfy server costs you a notification and never a record. The `.ics` file is a derived artifact — hand-rolled RFC 5545 text from stdlib string formatting, regenerable at any time, read by nobody. The launchd plists are generated with `plistlib` and **printed by default**; `~/Library/LaunchAgents/` is only touched behind an explicit `--write`.

**Tech Stack:** Python 3.12+, stdlib only — `tomllib`, `urllib.request`, `hashlib`, `plistlib`, `http.server`, `socketserver`, `datetime`, `dataclasses`, `sqlite3`, `argparse`. **Zero new runtime dependencies.** No `requests`. No `icalendar`. No time-freezing library. `pytest` for tests, `uv` for packaging.

**Spec:** `docs/spec.md` §§3, 6, 8, 14, 15.

**Prerequisite:** Plan 1 (`docs/plans/2026-08-03-onigiri-core.md`) is complete — `db.py`, `keys.py`, `models.py`, `items.py`, `docs.py`, `events.py`, `query.py`, `links.py`, `search.py`, `repos.py`, `cli.py` all exist on disk and are the signatures this plan was written against. Plan 2 (test gate) is **not** required; this plan touches none of its modules.

## Global Constraints

- **Repo root:** `/Users/tannerkunz/coding/onigiri`. Every path below is relative to it.
- **Runtime dependencies: zero.** `[project.dependencies]` stays `[]`. `urllib.request`, `hashlib`, `plistlib`, `http.server`, `tomllib`, `datetime` are stdlib.
- **Never add `requests`.** One `urllib.request.Request` + `urlopen` is the whole HTTP client.
- **Never add `icalendar`.** The RFC 5545 subset needed here is `VCALENDAR`/`VEVENT`/`UID`/`SEQUENCE`/`DTSTAMP`/`DTSTART`/`DTEND`/`SUMMARY`/`DESCRIPTION`/`STATUS`, and hand-rolling it is ~80 lines.
- **New modules:** `src/onigiri/brief.py`, `src/onigiri/notify.py`, `src/onigiri/ics.py`, `src/onigiri/export.py`, `src/onigiri/agents.py`. 200–400 lines each, 800 hard maximum.
- **Import direction is one-way:** `config` imports stdlib only. `notify` imports `config` and stdlib. `agents` imports `config` and stdlib. `ics` imports `config`, `db`, `keys`, `query`, `models`. `brief` imports `query`, `docs`, `events`, `models`, `keys`, `notify`. `export` imports `config`, `keys`, `query`, `repos`, `models`, and `brief` for the one `CLOSED` constant. Nothing imports `cli`.
- **This plan overrides spec §8 in two places, deliberately, and the spec has been amended to match.** No `icalendar` package and no FastAPI — the `.ics` is hand-rolled stdlib text served by `http.server`, because the dependency floor here is zero. And the hourly `calendar-export` agent becomes a KeepAlive server rendering per request, because a file regenerated hourly is a file that is stale for up to an hour. Task 5 carries the reasoning; do not re-litigate it mid-task.
- **The export never writes into a managed repo** (spec §13, `docs/testing.md` §6). Repo to planner is a name; planner to repo is nothing. `export.write_markdown` refuses rather than trusting its caller.
- **The persistence invariant (spec §8, §15):** every brief and every digest is committed as a `note` row **before** any push is attempted, and survives the push failing. A notification service is never the system of record. This lives in exactly one function, `brief.publish`, so both CLI commands hit the same ordering.
- **`notify.push` never raises.** Network failure returns a `PushResult` with `ok=False` and is recorded as an event. A phone that is off must not fail a launchd job.
- **The ntfy topic comes from config, never from source.** No default topic. No topic in a test fixture that resembles a real one.
- **The clock is injected, never frozen.** Every function that needs the time takes `at: str | None = None` and falls back to `keys.now()` — the pattern already used by `items.py`, `docs.py`, and `events.py`. Do **not** add `freezegun`, `time-machine`, or a `monkeypatch` of `datetime`.
- **Tests never touch the network.** `notify.push` takes an injectable `opener`. The only socket any test opens is a `ThreadingHTTPServer` the test itself started on `127.0.0.1` port 0.
- **Tests never write to `~/Library/LaunchAgents/`.** `agents.install` takes `target_dir`; every test passes `tmp_path`.
- **Tests never write to the real `ONIGIRI_HOME`.** Set `monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))` before calling anything in `config`.
- **`.ics` line endings are CRLF and folding is on octets**, not characters. A multi-byte character is never split across a fold. Both are tested explicitly — they are the two things every hand-rolled iCalendar gets wrong.
- **Timestamps:** `keys.now()` returns `YYYY-MM-DDTHH:MM:SS` in UTC. `due` is a bare `YYYY-MM-DD` date. `DTSTAMP` is always UTC in iCalendar's `YYYYMMDDTHHMMSSZ` basic format.
- **Attribution:** an actor is an agent when `actor.startswith("agent")`, otherwise human. `--actor agent:claude` is the documented agent form (`CLAUDE.md`).
- **Type hints on every function signature and every dataclass attribute.**
- **Dataclasses are `frozen=True, slots=True`.** Nothing mutates; builders return new objects.
- **Coverage:** `--cov-fail-under=80`, currently 97%. Every task adds tests alongside its code; no task may lower the number.
- **Commits:** conventional commits (`feat:`, `fix:`, `test:`, `chore:`, `docs:`). No attribution trailer.

## File Structure

| File | Responsibility |
|---|---|
| `src/onigiri/config.py` (modify) | Where data lives, plus `Settings` loaded from `config.toml`. The only place a ntfy topic or an ics port is read. |
| `src/onigiri/brief.py` (create) | Build, render, and persist the morning brief and the evening digest. Owns the persist-before-push ordering. |
| `src/onigiri/notify.py` (create) | One ntfy POST over `urllib.request`. Injectable opener. Never raises. |
| `src/onigiri/ics.py` (create) | RFC 5545 text generation — folding, escaping, UID, SEQUENCE — plus the loopback server that Apple Calendar subscribes to. |
| `src/onigiri/export.py` (create) | The markdown projection, and the git commit that follows it. Owns the refusal to write into a managed repo. |
| `src/onigiri/agents.py` (create) | launchd plist generation with `plistlib`. Prints by default, writes behind `--write`. |
| `src/onigiri/query.py` (modify) | `list_items` gains `done_on`, so the digest can ask for one day's closures in SQL. |
| `src/onigiri/cli.py` (modify) | `brief`, `digest`, `export --ics/--md/--commit`, `serve-ics`, `install-agents` subcommands. |
| `tests/test_config.py` (create) | `Settings` loading and its validation errors. |
| `tests/test_brief.py` (create) | Brief and digest construction, rendering, persistence. |
| `tests/test_notify.py` (create) | Push success, push failure, `Cache: no`, and the persistence-survives-failure invariant. |
| `tests/test_ics.py` (create) | Folding on octets, CRLF, UID stability, SEQUENCE increment, all-day DTEND, the loopback-only bind. |
| `tests/test_export.py` (create) | Byte-identical regeneration, stale-file removal, the managed-repo refusal, the git commit. |
| `tests/test_agents.py` (create) | Plist shape, weekday array, absolute interpreter path, `--write` gate. |
| `tests/test_query.py` (modify) | `done_on` matches one day's closures and nothing else. |
| `tests/test_cli.py` (modify) | One test per new subcommand, plus the exit-2 paths. |

---

### Task 1: Settings — where the ntfy topic comes from

**Files:**
- Modify: `src/onigiri/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: `config.home()` from Plan 1 — `() -> Path`, honours `ONIGIRI_HOME`.
- Produces:
  - `config.Settings(ntfy_server: str, ntfy_topic: str | None, ntfy_cache: bool, ics_port: int)` — frozen, slotted, all fields defaulted.
  - `config.config_path() -> Path` — `home() / "config.toml"`. Creates nothing.
  - `config.load(path: Path | None = None) -> Settings` — missing file yields defaults; a malformed file or a wrong-typed key raises `ValueError` naming the file and the key.

Every later task that needs a topic, a server, or a port calls `config.load()`. Nothing else parses TOML.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_config.py`:

```python
from pathlib import Path

import pytest

from onigiri import config


def test_defaults_when_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    settings = config.load()
    assert settings.ntfy_server == "https://ntfy.sh"
    assert settings.ntfy_topic is None
    assert settings.ntfy_cache is False
    assert settings.ics_port == 8765


def test_config_path_follows_onigiri_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    assert config.config_path() == tmp_path / "config.toml"
    # Reading a path must not create it.
    assert not (tmp_path / "config.toml").exists()


def test_loads_every_field(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        '[ntfy]\n'
        'server = "https://ntfy.example.invalid"\n'
        'topic = "test-topic-placeholder"\n'
        'cache = true\n'
        '\n'
        '[ics]\n'
        'port = 9999\n',
        encoding="utf-8",
    )
    settings = config.load()
    assert settings.ntfy_server == "https://ntfy.example.invalid"
    assert settings.ntfy_topic == "test-topic-placeholder"
    assert settings.ntfy_cache is True
    assert settings.ics_port == 9999


def test_partial_file_keeps_other_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        '[ntfy]\ntopic = "only-a-topic"\n', encoding="utf-8"
    )
    settings = config.load()
    assert settings.ntfy_topic == "only-a-topic"
    assert settings.ntfy_server == "https://ntfy.sh"
    assert settings.ics_port == 8765


def test_malformed_toml_names_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("[ntfy\ntopic =", encoding="utf-8")
    with pytest.raises(ValueError, match="config.toml"):
        config.load()


def test_wrong_type_names_the_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('[ics]\nport = "8765"\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[ics\]\.port"):
        config.load()


def test_bool_is_not_accepted_as_an_int(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # isinstance(True, int) is True in Python. An exact type check is what
    # keeps `port = true` from becoming port 1.
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("[ics]\nport = true\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[ics\]\.port"):
        config.load()


def test_explicit_path_overrides_home(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere.toml"
    elsewhere.write_text('[ntfy]\ntopic = "explicit"\n', encoding="utf-8")
    assert config.load(elsewhere).ntfy_topic == "explicit"


@pytest.mark.parametrize("value", ["0", '""', "false"])
def test_a_falsy_non_table_section_is_still_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # `get(k) or {}` would fold these into an empty table and quietly return
    # defaults, which is the one wrong-typed key that would not raise.
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(f"ntfy = {value}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[ntfy\] must be a table"):
        config.load()


def test_settings_is_frozen() -> None:
    settings = config.Settings()
    with pytest.raises(Exception):
        settings.ntfy_topic = "nope"  # type: ignore[misc]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_config.py -v --no-cov`

Expected: every test FAILS with `AttributeError: module 'onigiri.config' has no attribute 'Settings'` (or `config_path` / `load`).

- [ ] **Step 3: Write the implementation**

Replace the entire contents of `src/onigiri/config.py` with:

```python
"""Where Onigiri keeps its data, and the settings it reads from disk.

``config.toml`` lives beside the database so ``ONIGIRI_HOME`` relocates both
together — which is also what makes every test in this package hermetic.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_NTFY_SERVER = "https://ntfy.sh"
DEFAULT_ICS_PORT = 8765


def home() -> Path:
    """Onigiri's data directory. ``ONIGIRI_HOME`` overrides the default."""
    env = os.environ.get("ONIGIRI_HOME")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".local" / "share" / "onigiri"


def db_path() -> Path:
    """Path to the database, creating its directory if needed."""
    directory = home()
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "onigiri.db"


def config_path() -> Path:
    """Path to ``config.toml``. Creates nothing — reading is not writing."""
    return home() / "config.toml"


@dataclass(frozen=True, slots=True)
class Settings:
    """Everything Onigiri reads from ``config.toml``.

    ``ntfy_topic`` has no default on purpose: there is no correct topic to
    guess, and guessing one would publish your day to a public address.
    """

    ntfy_server: str = DEFAULT_NTFY_SERVER
    ntfy_topic: str | None = None
    ntfy_cache: bool = False
    ics_port: int = DEFAULT_ICS_PORT


def _typed(
    table: dict[str, object],
    section: str,
    key: str,
    want: type,
    default: object,
    source: Path,
) -> object:
    """One key, exactly typed, or a ValueError naming the file and the key.

    ``type(...) is want`` rather than ``isinstance``: ``isinstance(True, int)``
    is True, so ``port = true`` would otherwise silently become port 1.
    """
    if key not in table:
        return default
    value = table[key]
    if type(value) is not want:
        raise ValueError(
            f"{source}: [{section}].{key} must be {want.__name__}, "
            f"got {type(value).__name__}"
        )
    return value


def load(path: Path | None = None) -> Settings:
    """Read settings from ``config.toml``.

    Args:
        path: File to read. Defaults to :func:`config_path`.

    Returns:
        Parsed settings; every absent key keeps its default.

    Raises:
        ValueError: the file is not valid TOML, or a key has the wrong type.
            The message always names the file.
    """
    source = path or config_path()
    if not source.exists():
        return Settings()
    try:
        with source.open("rb") as handle:
            raw = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{source}: {exc}") from exc

    # `get(k, {})`, not `get(k) or {}`: the second folds a falsy wrong type
    # (ntfy = 0, ics = "") into an empty table and silently applies defaults,
    # instead of reaching the isinstance check below.
    ntfy = raw.get("ntfy", {})
    ics = raw.get("ics", {})
    if not isinstance(ntfy, dict):
        raise ValueError(f"{source}: [ntfy] must be a table")
    if not isinstance(ics, dict):
        raise ValueError(f"{source}: [ics] must be a table")

    return Settings(
        ntfy_server=_typed(  # type: ignore[arg-type]
            ntfy, "ntfy", "server", str, DEFAULT_NTFY_SERVER, source
        ),
        ntfy_topic=_typed(  # type: ignore[arg-type]
            ntfy, "ntfy", "topic", str, None, source
        ),
        ntfy_cache=_typed(  # type: ignore[arg-type]
            ntfy, "ntfy", "cache", bool, False, source
        ),
        ics_port=_typed(  # type: ignore[arg-type]
            ics, "ics", "port", int, DEFAULT_ICS_PORT, source
        ),
    )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_config.py -v --no-cov`

Expected: 12 passed (10 test functions; the falsy-section one is parametrized three ways).

- [ ] **Step 5: Run the full suite to confirm nothing regressed**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest`

Expected: all tests pass, coverage at or above 80%. `home()` and `db_path()` are unchanged, so no existing test should move.

- [ ] **Step 6: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/config.py tests/test_config.py
git commit -m "feat(config): load ntfy and ics settings from config.toml"
```

---

### Task 2: The ntfy push

**Files:**
- Create: `src/onigiri/notify.py`
- Test: `tests/test_notify.py`

**Interfaces:**
- Consumes: `config.Settings(ntfy_server, ntfy_topic, ntfy_cache, ics_port)` from Task 1.
- Produces:
  - `notify.PushResult(ok: bool, status: int | None, error: str | None)` — frozen, slotted.
  - `notify.Opener` — the injectable HTTP callable type alias, `Callable[..., Any]`, invoked as `opener(request, timeout=timeout)`.
  - `notify.push(text: str, *, settings: config.Settings, title: str | None = None, opener: Opener = urllib.request.urlopen, timeout: float = 10.0) -> PushResult` — **never raises**.

Task 3 calls `notify.push` from `brief.publish`. Nothing else in the codebase opens a socket.

Why this shape: a launchd job is unattended. A phone that is off, a laptop on a captive-portal wifi, and a typo'd topic must all end the same way — a recorded failure and exit 0 for the notification itself, never a traceback in a log nobody reads.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_notify.py`:

```python
import urllib.error
from typing import Any

from onigiri import config, notify

SETTINGS = config.Settings(
    ntfy_server="https://ntfy.example.invalid",
    ntfy_topic="topic-under-test",
)


class _FakeResponse:
    """Minimal stand-in for an http.client.HTTPResponse context manager."""

    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


class _Opener:
    """Records the request instead of sending it. No socket is ever opened."""

    def __init__(self, status: int = 200, raises: Exception | None = None) -> None:
        self.status = status
        self.raises = raises
        self.calls = 0
        self.request: Any = None
        self.timeout: float | None = None

    def __call__(self, request: Any, timeout: float | None = None) -> _FakeResponse:
        self.calls += 1
        self.request = request
        self.timeout = timeout
        if self.raises is not None:
            raise self.raises
        return _FakeResponse(self.status)


def test_posts_to_server_slash_topic() -> None:
    opener = _Opener()
    result = notify.push("morning", settings=SETTINGS, opener=opener)
    assert result == notify.PushResult(ok=True, status=200, error=None)
    assert opener.request.full_url == "https://ntfy.example.invalid/topic-under-test"
    assert opener.request.get_method() == "POST"
    assert opener.request.data == b"morning"


def test_trailing_slash_on_server_does_not_double_up() -> None:
    opener = _Opener()
    settings = config.Settings(
        ntfy_server="https://ntfy.example.invalid/", ntfy_topic="t"
    )
    notify.push("x", settings=settings, opener=opener)
    assert opener.request.full_url == "https://ntfy.example.invalid/t"


def test_body_is_utf8() -> None:
    opener = _Opener()
    notify.push("café — naïve", settings=SETTINGS, opener=opener)
    assert opener.request.data == "café — naïve".encode("utf-8")
    # urllib capitalizes header names: "Content-Type" is stored as "Content-type".
    assert opener.request.headers["Content-type"] == "text/plain; charset=utf-8"


def test_cache_no_is_sent_by_default() -> None:
    opener = _Opener()
    notify.push("x", settings=SETTINGS, opener=opener)
    assert opener.request.headers["Cache"] == "no"


def test_cache_header_absent_when_caching_is_opted_into() -> None:
    opener = _Opener()
    settings = config.Settings(
        ntfy_server="https://ntfy.example.invalid",
        ntfy_topic="t",
        ntfy_cache=True,
    )
    notify.push("x", settings=settings, opener=opener)
    assert "Cache" not in opener.request.headers


def test_title_is_sent_and_forced_to_ascii() -> None:
    # http.client encodes headers as latin-1 and raises on anything else.
    # "never raises" has to survive a non-ASCII title.
    opener = _Opener()
    notify.push("x", settings=SETTINGS, title="Brief — café", opener=opener)
    header = opener.request.headers["Title"]
    assert header.encode("ascii")  # does not raise
    assert header.startswith("Brief")


def test_no_title_means_no_title_header() -> None:
    opener = _Opener()
    notify.push("x", settings=SETTINGS, opener=opener)
    assert "Title" not in opener.request.headers


def test_timeout_is_passed_through() -> None:
    opener = _Opener()
    notify.push("x", settings=SETTINGS, opener=opener, timeout=2.5)
    assert opener.timeout == 2.5


def test_missing_topic_never_opens_a_connection() -> None:
    opener = _Opener()
    result = notify.push("x", settings=config.Settings(), opener=opener)
    assert result.ok is False
    assert result.error is not None
    assert "topic" in result.error
    assert opener.calls == 0


def test_non_http_scheme_is_refused_without_opening_it() -> None:
    # config.toml is a trust boundary: a file:// server would make urlopen
    # read a local file instead of pushing anything.
    opener = _Opener()
    settings = config.Settings(ntfy_server="file:///etc/passwd", ntfy_topic="t")
    result = notify.push("x", settings=settings, opener=opener)
    assert result.ok is False
    assert result.error is not None
    assert "scheme" in result.error
    assert opener.calls == 0


def test_network_failure_returns_a_result_instead_of_raising() -> None:
    opener = _Opener(raises=urllib.error.URLError("no route to host"))
    result = notify.push("x", settings=SETTINGS, opener=opener)
    assert result.ok is False
    assert result.status is None
    assert result.error is not None
    assert "no route to host" in result.error


def test_http_error_keeps_the_status_code() -> None:
    opener = _Opener(
        raises=urllib.error.HTTPError(
            url="https://ntfy.example.invalid/t",
            code=503,
            msg="Service Unavailable",
            hdrs=None,  # type: ignore[arg-type]
            fp=None,
        )
    )
    result = notify.push("x", settings=SETTINGS, opener=opener)
    assert result.ok is False
    assert result.status == 503
    assert result.error is not None
    assert "503" in result.error


def test_timeout_is_a_result_not_a_crash() -> None:
    opener = _Opener(raises=TimeoutError("timed out"))
    result = notify.push("x", settings=SETTINGS, opener=opener)
    assert result.ok is False
    assert result.error is not None


def test_push_result_is_frozen() -> None:
    import pytest

    result = notify.PushResult(ok=True)
    with pytest.raises(Exception):
        result.ok = False  # type: ignore[misc]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_notify.py -v --no-cov`

Expected: collection FAILS with `ModuleNotFoundError: No module named 'onigiri.notify'`.

- [ ] **Step 3: Write the implementation**

Create `src/onigiri/notify.py`:

```python
"""Push a line of text to ntfy over one stdlib HTTP POST.

Chosen over iMessage because macOS TCC attaches permission to the *responsible
process* — under launchd that is ``launchd`` itself, which has no usage strings
and cannot display a prompt, so access is denied silently with no error surface.
An HTTP POST has no TCC surface, needs no GUI session, and cannot be broken by
an OS upgrade.

``push`` never raises. Every routine that calls it is unattended, and a phone
that is off is not a reason to fail a scheduled job. Failures come back as a
:class:`PushResult` for the caller to record.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from onigiri import config

ALLOWED_SCHEMES: frozenset[str] = frozenset({"http", "https"})
DEFAULT_TIMEOUT = 10.0

#: The injectable HTTP call. Invoked as ``opener(request, timeout=timeout)``.
Opener = Callable[..., Any]


@dataclass(frozen=True, slots=True)
class PushResult:
    """Outcome of one push. ``ok`` is the only thing a caller must branch on."""

    ok: bool
    status: int | None = None
    error: str | None = None


def _ascii(text: str) -> str:
    """Header-safe text. http.client encodes headers as latin-1 and raises otherwise."""
    return text.encode("ascii", "replace").decode("ascii")


def _build_request(
    text: str, settings: config.Settings, title: str | None
) -> urllib.request.Request:
    url = f"{settings.ntfy_server.rstrip('/')}/{settings.ntfy_topic}"
    headers = {"Content-Type": "text/plain; charset=utf-8"}
    if not settings.ntfy_cache:
        # ntfy caches messages on its server for 12 hours by default. The brief
        # is already persisted as a note, so there is nothing to gain by leaving
        # a copy on someone else's disk.
        headers["Cache"] = "no"
    if title:
        headers["Title"] = _ascii(title)
    return urllib.request.Request(
        url, data=text.encode("utf-8"), headers=headers, method="POST"
    )


def push(
    text: str,
    *,
    settings: config.Settings,
    title: str | None = None,
    opener: Opener = urllib.request.urlopen,
    timeout: float = DEFAULT_TIMEOUT,
) -> PushResult:
    """POST ``text`` to the configured ntfy topic.

    Args:
        text: Message body, sent as UTF-8.
        settings: Provides the server and topic. A topic is never defaulted.
        title: Optional ntfy ``Title`` header, coerced to ASCII.
        opener: HTTP call, injected so tests never touch the network.
        timeout: Socket timeout in seconds.

    Returns:
        A :class:`PushResult`. This function does not raise.
    """
    if not settings.ntfy_topic:
        return PushResult(
            ok=False,
            error=f"no ntfy topic configured; set [ntfy].topic in {config.config_path()}",
        )
    scheme = settings.ntfy_server.split(":", 1)[0].lower()
    if scheme not in ALLOWED_SCHEMES:
        return PushResult(
            ok=False,
            error=f"refusing ntfy server scheme {scheme!r}; must be http or https",
        )

    request = _build_request(text, settings, title)
    try:
        with opener(request, timeout=timeout) as response:
            return PushResult(ok=True, status=getattr(response, "status", None))
    except urllib.error.HTTPError as exc:
        return PushResult(ok=False, status=exc.code, error=f"ntfy returned {exc.code}")
    except (OSError, ValueError) as exc:
        # URLError, TimeoutError, and socket errors are all OSError subclasses;
        # urlopen raises ValueError on a URL it cannot parse.
        return PushResult(ok=False, error=f"{type(exc).__name__}: {exc}")
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_notify.py -v --no-cov`

Expected: 14 passed.

- [ ] **Step 5: Confirm no test opened a socket**

Run: `cd /Users/tannerkunz/coding/onigiri && grep -rn "urlopen\|socket\|ntfy.sh" tests/test_notify.py`

Expected: no match for `urlopen`, none for `socket`, none for `ntfy.sh`. Every test uses `_Opener`. If `urlopen` appears, a test is about to hit the network — fix it before committing.

- [ ] **Step 6: Run the full suite**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest`

Expected: all tests pass, coverage at or above 80%.

- [ ] **Step 7: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/notify.py tests/test_notify.py
git commit -m "feat(notify): push to ntfy over stdlib urllib, never raising"
```

---

### Task 3: The morning brief, persisted before it is pushed

**Files:**
- Create: `src/onigiri/brief.py`
- Modify: `src/onigiri/cli.py` — add the `brief` subcommand
- Test: `tests/test_brief.py`

**Interfaces:**
- Consumes:
  - `query.list_items(conn, *, status=None, kind=None, test_status=None, under=None, due_before=None, limit=200) -> list[Item]`
  - `query.unfiled(conn) -> dict[str, list]` — keys `"items"`, `"notes"`, `"goals"`
  - `docs.create_note(conn, *, title, body="", kind=None, actor="human", at=None) -> Note` — **commits**
  - `docs.get_note(conn, slug) -> Note | None`
  - `events.record(conn, *, field, new, old=None, item_key=None, note_slug=None, actor="human", at=None) -> None` — does **not** commit
  - `keys.now() -> str`
  - `notify.push`, `notify.PushResult`, `config.Settings`, `config.load` from Tasks 1–2
  - `models.Item`, `models.Note`
- Produces:
  - `brief.CLOSED: tuple[str, ...]` — `("done", "dropped")`
  - `brief.Brief(date: str, at: str, due: tuple[Item, ...], working: tuple[Item, ...], red: tuple[Item, ...], unfiled_items: int, unfiled_notes: int, unfiled_goals: int)` — frozen, slotted, with an `unfiled_total: int` property.
  - `brief.build_brief(conn: sqlite3.Connection, *, at: str | None = None) -> Brief`
  - `brief.render_brief(brief: Brief) -> str`
  - `brief.Pusher` — `Callable[..., notify.PushResult]`
  - `brief.publish(conn, *, title: str, body: str, kind: str, push: bool = False, settings: config.Settings | None = None, pusher: Pusher = notify.push, actor: str = "human", at: str | None = None) -> tuple[Note, notify.PushResult | None]`
  - `cli._day_start(date: str | None) -> str | None`

Task 4 reuses `publish` and `_day_start` unchanged for the digest.

**The invariant this task exists to enforce (spec §8, §15):** the note is committed before the pusher is called, and it survives the pusher raising. `docs.create_note` commits, and `publish` calls it before it so much as looks at `settings`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_brief.py`:

```python
import sqlite3
from pathlib import Path

import pytest

from onigiri import brief, config, db, docs, items, notify


def _seed(conn: sqlite3.Connection) -> None:
    """One project with a spread of due dates, statuses, and test states.

    The full chain is required, not decoration: the schema's hierarchy trigger
    only lets a task hang off a story, so project → epic → story comes first.
    That fixes the keys — AUTH is the project, AUTH-1 the epic, AUTH-2 the
    story, and the four tasks are AUTH-3 through AUTH-6.
    """
    made = "2026-08-04T06:00:00"  # pinned, or the seed writes events at the wall clock
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=made)
    epic = items.create_item(
        conn, kind="epic", title="v1", parent_key="AUTH", at=made
    ).key
    story = items.create_item(
        conn, kind="story", title="Login", parent_key=epic, at=made
    ).key
    items.create_item(
        conn, kind="task", title="Overdue thing", parent_key=story,
        due="2026-08-01", at=made,
    )
    items.create_item(
        conn, kind="task", title="Due today", parent_key=story, due="2026-08-04",
        at=made,
    )
    items.create_item(
        conn, kind="task", title="Due next week", parent_key=story,
        due="2026-08-11", at=made,
    )
    items.create_item(
        conn, kind="task", title="No due date", parent_key=story, at=made
    )


def test_due_includes_today_and_overdue_but_not_the_future(
    conn: sqlite3.Connection,
) -> None:
    _seed(conn)
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    titles = {i.title for i in result.due}
    assert titles == {"Overdue thing", "Due today"}


def test_date_is_derived_from_the_injected_clock(conn: sqlite3.Connection) -> None:
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert result.date == "2026-08-04"
    assert result.at == "2026-08-04T07:00:00"


def test_closed_items_are_not_in_the_brief(conn: sqlite3.Connection) -> None:
    _seed(conn)
    # Green first, then done: the Done gate reads the item as it was *before*
    # the call, so a green submitted alongside `done` is not evidence.
    items.update_item(conn, "AUTH-3", test_status="green")
    items.update_item(conn, "AUTH-3", status="done")
    items.update_item(conn, "AUTH-4", status="dropped")
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert result.due == ()


def test_working_items_are_listed(conn: sqlite3.Connection) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-6", status="working")
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert [i.key for i in result.working] == ["AUTH-6"]


def test_red_tests_are_listed_and_closed_ones_are_not(
    conn: sqlite3.Connection,
) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-3", test_status="red")
    items.update_item(conn, "AUTH-4", test_status="red")
    # Closing a red task is possible, but only on the record.
    items.update_item(
        conn, "AUTH-4", status="done", force=True, reason="verified by hand"
    )
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert [i.key for i in result.red] == ["AUTH-3"]


def test_unfiled_counts_cover_all_three_types(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="task", title="Loose task", project_slug="INBOX")
    docs.create_note(conn, title="Loose note")
    docs.create_goal(conn, title="Loose goal")
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    assert result.unfiled_items == 1
    assert result.unfiled_notes == 1
    assert result.unfiled_goals == 1
    assert result.unfiled_total == 3


def test_brief_is_frozen(conn: sqlite3.Connection) -> None:
    result = brief.build_brief(conn, at="2026-08-04T07:00:00")
    with pytest.raises(Exception):
        result.date = "1999-01-01"  # type: ignore[misc]


def test_render_names_every_section_even_when_empty(
    conn: sqlite3.Connection,
) -> None:
    text = brief.render_brief(brief.build_brief(conn, at="2026-08-04T07:00:00"))
    assert "Brief 2026-08-04" in text
    assert "Due (0)" in text
    assert "In progress (0)" in text
    assert "Red tests (0)" in text
    assert "Unfiled: 0 items, 0 notes, 0 goals" in text
    assert "none" in text


def test_render_shows_key_status_title_and_due(conn: sqlite3.Connection) -> None:
    _seed(conn)
    text = brief.render_brief(brief.build_brief(conn, at="2026-08-04T07:00:00"))
    assert "AUTH-3" in text
    assert "Overdue thing" in text
    assert "due 2026-08-01" in text


def test_publish_persists_without_pushing(conn: sqlite3.Connection) -> None:
    note, result = brief.publish(
        conn, title="Brief 2026-08-04", body="the body", kind="brief",
        at="2026-08-04T07:00:00",
    )
    assert result is None
    stored = docs.get_note(conn, note.slug)
    assert stored is not None
    assert stored.body == "the body"
    assert stored.kind == "brief"


def test_publish_does_not_read_config_when_not_pushing(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A broken config.toml must not stop you reading your own brief.
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("[ntfy\n", encoding="utf-8")
    note, result = brief.publish(
        conn, title="Brief", body="b", kind="brief", at="2026-08-04T07:00:00"
    )
    assert result is None
    assert docs.get_note(conn, note.slug) is not None


def test_publish_pushes_after_persisting(conn: sqlite3.Connection) -> None:
    seen: list[tuple[str, str | None]] = []

    def pusher(text: str, *, settings: config.Settings, title: str | None = None):
        seen.append((text, title))
        return notify.PushResult(ok=True, status=200)

    note, result = brief.publish(
        conn, title="Brief 2026-08-04", body="the body", kind="brief",
        push=True, settings=config.Settings(ntfy_topic="t"), pusher=pusher,
        at="2026-08-04T07:00:00",
    )
    assert seen == [("the body", "Brief 2026-08-04")]
    assert result is not None and result.ok is True
    assert docs.get_note(conn, note.slug) is not None


def test_the_note_is_on_disk_before_the_push_is_attempted(tmp_path: Path) -> None:
    """The spec invariant, tested the only way that actually proves ordering:
    the pusher reads the database on a second connection and finds the row."""
    path = tmp_path / "brief.db"
    conn = db.connect(path)
    db.init_schema(conn)
    seen: list[str] = []

    def peeking(text: str, *, settings: config.Settings, title: str | None = None):
        other = db.connect(path, read_only=True)
        try:
            seen.extend(r["slug"] for r in other.execute("SELECT slug FROM note"))
        finally:
            other.close()
        raise RuntimeError("ntfy is on fire")

    try:
        note, result = brief.publish(
            conn, title="Brief 2026-08-04", body="body", kind="brief",
            push=True, settings=config.Settings(ntfy_topic="t"), pusher=peeking,
            at="2026-08-04T07:00:00",
        )
        assert seen == [note.slug]
        assert result is not None and result.ok is False
        assert docs.get_note(conn, note.slug) is not None
    finally:
        conn.close()


def test_a_raising_pusher_does_not_lose_the_brief(conn: sqlite3.Connection) -> None:
    def exploding(text: str, *, settings: config.Settings, title: str | None = None):
        raise RuntimeError("ntfy is on fire")

    note, result = brief.publish(
        conn, title="Brief 2026-08-04", body="body", kind="brief",
        push=True, settings=config.Settings(ntfy_topic="t"), pusher=exploding,
        at="2026-08-04T07:00:00",
    )
    assert result is not None
    assert result.ok is False
    assert result.error is not None and "ntfy is on fire" in result.error
    stored = docs.get_note(conn, note.slug)
    assert stored is not None and stored.body == "body"


def test_a_failed_push_is_recorded_as_an_event(conn: sqlite3.Connection) -> None:
    def failing(text: str, *, settings: config.Settings, title: str | None = None):
        return notify.PushResult(ok=False, error="URLError: no route to host")

    note, _ = brief.publish(
        conn, title="Brief 2026-08-04", body="body", kind="brief",
        push=True, settings=config.Settings(ntfy_topic="t"), pusher=failing,
        at="2026-08-04T07:00:00",
    )
    rows = conn.execute(
        "SELECT field, new FROM event WHERE note_slug = ? AND field = 'push'",
        (note.slug,),
    ).fetchall()
    assert len(rows) == 1
    assert "no route to host" in rows[0]["new"]


def test_a_successful_push_is_recorded_too(conn: sqlite3.Connection) -> None:
    def ok(text: str, *, settings: config.Settings, title: str | None = None):
        return notify.PushResult(ok=True, status=200)

    note, _ = brief.publish(
        conn, title="Brief 2026-08-04", body="body", kind="brief",
        push=True, settings=config.Settings(ntfy_topic="t"), pusher=ok,
        at="2026-08-04T07:00:00",
    )
    row = conn.execute(
        "SELECT new FROM event WHERE note_slug = ? AND field = 'push'", (note.slug,)
    ).fetchone()
    assert row["new"] == "ok"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_brief.py -v --no-cov`

Expected: collection FAILS with `ModuleNotFoundError: No module named 'onigiri.brief'`.

- [ ] **Step 3: Write the implementation**

Create `src/onigiri/brief.py`:

```python
"""The morning brief: what is due, what is moving, what is red, what is unfiled.

A brief is a ``note`` row before it is a notification. ``publish`` commits the
row first and pushes second, so a dead ntfy server costs you a phone alert and
never a record — a notification service is never the system of record.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from onigiri import config, docs, events, keys, notify, query
from onigiri.models import Item, Note

#: Statuses that keep an item out of the brief. Its work is over.
CLOSED: tuple[str, ...] = ("done", "dropped")

#: Ceiling on the rows the brief scans. Closed items are filtered in Python,
#: so a vault with more than this many items due could crowd out a live one.
#: Raise it, or push the exclusion into SQL, if that day ever arrives.
SCAN_LIMIT = 500

#: The injectable push. Called as ``pusher(body, settings=..., title=...)``.
Pusher = Callable[..., notify.PushResult]


@dataclass(frozen=True, slots=True)
class Brief:
    """One morning's snapshot. Every field is derived; nothing here is stored."""

    date: str
    at: str
    due: tuple[Item, ...]
    working: tuple[Item, ...]
    red: tuple[Item, ...]
    unfiled_items: int
    unfiled_notes: int
    unfiled_goals: int

    @property
    def unfiled_total(self) -> int:
        """Everything awaiting triage, across items, notes, and goals."""
        return self.unfiled_items + self.unfiled_notes + self.unfiled_goals


def _open(rows: list[Item]) -> tuple[Item, ...]:
    return tuple(i for i in rows if i.status not in CLOSED)


def build_brief(conn: sqlite3.Connection, *, at: str | None = None) -> Brief:
    """Assemble the brief for the day containing ``at``.

    ``due`` is everything due on that day **or earlier** and not closed —
    overdue work is exactly what a morning brief exists to surface.

    Args:
        conn: Open database connection.
        at: Injected clock, ``YYYY-MM-DDTHH:MM:SS``. Defaults to now.
    """
    ts = at or keys.now()
    day = ts[:10]
    unfiled = query.unfiled(conn)
    return Brief(
        date=day,
        at=ts,
        due=_open(query.list_items(conn, due_before=day, limit=SCAN_LIMIT)),
        working=tuple(query.list_items(conn, status="working", limit=SCAN_LIMIT)),
        red=_open(query.list_items(conn, test_status="red", limit=SCAN_LIMIT)),
        unfiled_items=len(unfiled["items"]),
        unfiled_notes=len(unfiled["notes"]),
        unfiled_goals=len(unfiled["goals"]),
    )


def _item_line(item: Item) -> str:
    due = f"  due {item.due}" if item.due else ""
    return f"  {item.key:<12} {item.status:<8} {item.title}{due}"


def _section(heading: str, rows: tuple[Item, ...]) -> list[str]:
    body = [_item_line(i) for i in rows] or ["  none"]
    return [f"{heading} ({len(rows)})", *body, ""]


def render_brief(brief: Brief) -> str:
    """Plain text, suitable for a terminal and for an ntfy body."""
    lines = [f"Brief {brief.date}", ""]
    lines += _section("Due", brief.due)
    lines += _section("In progress", brief.working)
    lines += _section("Red tests", brief.red)
    lines.append(
        f"Unfiled: {brief.unfiled_items} items, "
        f"{brief.unfiled_notes} notes, {brief.unfiled_goals} goals"
    )
    return "\n".join(lines)


def publish(
    conn: sqlite3.Connection,
    *,
    title: str,
    body: str,
    kind: str,
    push: bool = False,
    settings: config.Settings | None = None,
    pusher: Pusher = notify.push,
    actor: str = "human",
    at: str | None = None,
) -> tuple[Note, notify.PushResult | None]:
    """Persist ``body`` as a note, then optionally push it.

    The ordering is the point. ``docs.create_note`` commits, so by the time
    ``pusher`` runs the row is on disk and no failure downstream can take it
    back. Config is only read when ``push`` is true, so a malformed
    ``config.toml`` cannot stop you reading your own brief.

    Args:
        conn: Open database connection.
        title: Note title, and the ntfy ``Title`` header.
        body: Note body, and the ntfy message.
        kind: Note kind — ``"brief"`` or ``"digest"``.
        push: Send to ntfy after persisting.
        settings: Overrides :func:`config.load`. Only consulted when pushing.
        pusher: Injected push, so tests never touch the network.
        actor: Attribution for the events written here.
        at: Injected clock.

    Returns:
        The persisted note, and the push outcome (``None`` when not pushing).
    """
    ts = at or keys.now()
    note = docs.create_note(conn, title=title, body=body, kind=kind, actor=actor, at=ts)
    if not push:
        return note, None

    resolved = settings if settings is not None else config.load()
    try:
        result = pusher(body, settings=resolved, title=title)
    except Exception as exc:  # noqa: BLE001
        # notify.push is contracted never to raise, but publish must not depend
        # on that holding: an unattended launchd job losing the brief to a
        # surprise exception is the failure this whole ordering exists to stop.
        # Not swallowed — recorded as an event the digest surfaces (spec §14).
        result = notify.PushResult(ok=False, error=f"{type(exc).__name__}: {exc}")

    events.record(
        conn,
        field="push",
        new="ok" if result.ok else (result.error or "failed"),
        note_slug=note.slug,
        actor=actor,
        at=ts,
    )
    conn.commit()
    return note, result
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_brief.py -v --no-cov`

Expected: 16 passed.

- [ ] **Step 5: Wire the `brief` subcommand into the CLI**

In `src/onigiri/cli.py`, extend the import at line 17 to include the new modules:

```python
from onigiri import brief, config, db, docs, items, links, query, repos, search
```

Add this helper immediately after `_repo_line` (before `_build_parser`):

```python
def _day_start(date: str | None) -> str | None:
    """``YYYY-MM-DD`` to a midnight timestamp, or None for "now".

    Raises:
        ValueError: ``date`` is not a valid ISO date. ``main`` turns that into
            exit code 2.
    """
    if date is None:
        return None
    datetime.date.fromisoformat(date)
    return f"{date}T00:00:00"
```

and add `import datetime` to the stdlib imports at the top of the file, keeping them alphabetical:

```python
import argparse
import dataclasses
import datetime
import json
import sqlite3
import sys
from typing import Any
```

In `_build_parser`, add the subparser immediately before the `triage` line:

```python
    br = sub.add_parser("brief", parents=[common], help="morning brief")
    br.add_argument("--date", help="YYYY-MM-DD; defaults to today")
    br.add_argument("--push", action="store_true", help="also send to ntfy")

    sub.add_parser("triage", parents=[common], help="everything unfiled")
    return p
```

In `_dispatch`, add this `case` immediately before `case "triage":`:

```python
        case "brief":
            snapshot = brief.build_brief(conn, at=_day_start(args.date))
            text = brief.render_brief(snapshot)
            note, push = brief.publish(
                conn, title=f"Brief {snapshot.date}", body=text, kind="brief",
                push=args.push, actor=args.actor, at=snapshot.at,
            )
            _emit(
                {"brief": _d(snapshot), "note": _d(note), "push": _d(push)}, j, text
            )
```

- [ ] **Step 6: Write the CLI tests**

Append to `tests/test_cli.py`:

```python
def test_brief_prints_and_persists(
    capsys: pytest.CaptureFixture[str], oni_home: Path
) -> None:
    assert cli.main(["add", "--kind", "project", "--title", "Auth",
                     "--slug", "AUTH"]) == 0
    capsys.readouterr()
    assert cli.main(["brief", "--date", "2026-08-04"]) == 0
    out = capsys.readouterr().out
    assert "Brief 2026-08-04" in out

    conn = db.connect(config.db_path())
    try:
        rows = conn.execute("SELECT kind, title FROM note").fetchall()
    finally:
        conn.close()
    assert [(r["kind"], r["title"]) for r in rows] == [("brief", "Brief 2026-08-04")]


def test_brief_json_carries_every_section(
    capsys: pytest.CaptureFixture[str], oni_home: Path
) -> None:
    assert cli.main(["brief", "--date", "2026-08-04", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["brief"]["date"] == "2026-08-04"
    assert payload["brief"]["due"] == []
    assert payload["note"]["kind"] == "brief"
    assert payload["push"] is None


def test_brief_rejects_a_bad_date(
    capsys: pytest.CaptureFixture[str], oni_home: Path
) -> None:
    assert cli.main(["brief", "--date", "not-a-date"]) == 2
    assert "error:" in capsys.readouterr().err


def test_brief_survives_a_push_with_no_topic_configured(
    capsys: pytest.CaptureFixture[str], oni_home: Path
) -> None:
    # No config.toml exists, so there is no topic: the push fails and the
    # brief is still in the database.
    assert cli.main(["brief", "--date", "2026-08-04", "--push", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["push"]["ok"] is False
    assert "topic" in payload["push"]["error"]

    conn = db.connect(config.db_path())
    try:
        row = conn.execute("SELECT body FROM note").fetchone()
    finally:
        conn.close()
    assert row is not None and "Brief 2026-08-04" in row["body"]
```

These need three things at the top of `tests/test_cli.py`. Check whether they are already there and add only what is missing:

```python
import json
from pathlib import Path

import pytest

from onigiri import cli, config, db


@pytest.fixture
def oni_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point ONIGIRI_HOME at a temp dir so cli.main uses a throwaway database."""
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    return tmp_path
```

If `tests/test_cli.py` already defines an equivalent fixture under a different name, use that one and drop this; do not define two.

- [ ] **Step 7: Run the CLI tests**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_cli.py -v --no-cov`

Expected: all pass, including the four new `brief` tests.

- [ ] **Step 8: Run the full suite**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest`

Expected: all tests pass, coverage at or above 80%.

- [ ] **Step 9: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/brief.py src/onigiri/cli.py tests/test_brief.py tests/test_cli.py
git commit -m "feat(brief): morning brief persisted as a note before any push"
```

---
### Task 4: The evening digest

**Files:**
- Modify: `src/onigiri/query.py` — `list_items` gains `done_on`
- Modify: `src/onigiri/brief.py` — `Digest`, `build_digest`, `render_digest`
- Modify: `src/onigiri/cli.py` — the `digest` subcommand
- Test: `tests/test_query.py` (append), `tests/test_brief.py` (append), `tests/test_cli.py` (append)

**Interfaces:**
- Consumes:
  - `brief.publish`, `brief.CLOSED`, `brief.SCAN_LIMIT`, `brief._open`, `brief._section` — all from Task 3, same module.
  - `query.list_items(conn, *, status=None, kind=None, test_status=None, under=None, due_before=None, limit=200) -> list[Item]`
  - `events.since(conn, ts: str) -> list[Event]` — events at or after `ts`, oldest first.
  - `models.Event(id, ts, item_key, note_slug, field, old, new, actor)`
  - `cli._day_start(date: str | None) -> str | None` — from Task 3.
- Produces:
  - `query.list_items(..., done_on: str | None = None)` — items whose `done_at` falls on that date.
  - `brief.ATTENTION: tuple[str, ...]` — event fields that mean a human should look.
  - `brief.Digest(date: str, at: str, done: tuple[Item, ...], red: tuple[Item, ...], attention: tuple[Event, ...], human_events: int, agent_events: int)` — frozen, slotted, with a `total_events: int` property.
  - `brief.build_digest(conn: sqlite3.Connection, *, at: str | None = None) -> Digest`
  - `brief.render_digest(digest: Digest) -> str`
  - `cli` gains `case "digest":`.

**Why `done_on` goes in `query.py` rather than a filter in `brief.py`:** done items accumulate forever, and `list_items` caps at `SCAN_LIMIT` ordered by priority. Filtering in Python would let a thousand old closed items crowd out the one closed this afternoon. One SQL clause, mirroring `due_before`, is both smaller and correct.

**What the digest owes the rest of the system:** `items._check_done_gate` already tells the user that a forced Done "shows up in the digest", and spec §14 says every swallowed failure "records an event that the digest surfaces". Those two promises are what `attention` pays.

- [ ] **Step 1: Write the failing query test**

Append to `tests/test_query.py`:

```python
def test_done_on_matches_only_that_days_closures(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    epic = items.create_item(conn, kind="epic", title="v1", parent_key="AUTH").key
    story = items.create_item(conn, kind="story", title="Login", parent_key=epic).key
    for title in ("Yesterday", "Today"):
        items.create_item(conn, kind="task", title=title, parent_key=story)
    items.update_item(conn, "AUTH-3", test_status="green")
    items.update_item(conn, "AUTH-3", status="done", at="2026-08-03T18:00:00")
    items.update_item(conn, "AUTH-4", test_status="green")
    items.update_item(conn, "AUTH-4", status="done", at="2026-08-04T09:00:00")

    got = query.list_items(conn, done_on="2026-08-04")

    assert [i.key for i in got] == ["AUTH-4"]


def test_done_on_ignores_items_that_were_never_closed(
    conn: sqlite3.Connection,
) -> None:
    items.create_item(conn, kind="task", title="Loose", project_slug="INBOX")
    assert query.list_items(conn, done_on="2026-08-04") == []
```

If `tests/test_query.py` does not already import `items` and `query`, add them to its
imports: `from onigiri import items, query`.

- [ ] **Step 2: Run the query tests to verify they fail**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_query.py -k done_on -v --no-cov`

Expected: both FAIL with `TypeError: list_items() got an unexpected keyword argument 'done_on'`.

- [ ] **Step 3: Add `done_on` to `query.list_items`**

In `src/onigiri/query.py`, add the parameter to the signature, immediately after
`due_before`:

```python
def list_items(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    test_status: str | None = None,
    under: str | None = None,
    due_before: str | None = None,
    done_on: str | None = None,
    limit: int = 200,
) -> list[Item]:
```

and add the clause immediately after the `due_before` block, before the `under` block:

```python
    if done_on:
        # done_at is YYYY-MM-DDTHH:MM:SS, so a date prefix is an exact day match.
        # A date contains no LIKE wildcards, so there is nothing to escape.
        sql += " AND done_at IS NOT NULL AND done_at LIKE ? || '%'"
        params.append(done_on)
```

Update the docstring's first line to:

```python
    """Filtered item list, ordered by priority then key."""
```

(unchanged — the parameter needs no new prose, the name says it).

- [ ] **Step 4: Run the query tests to verify they pass**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_query.py -v --no-cov`

Expected: all pass, including the two new ones.

- [ ] **Step 5: Write the failing digest tests**

Append to `tests/test_brief.py`. `_seed` is already defined at the top of that file by
Task 3 — reuse it, do not define a second one.

```python
def _close(conn: sqlite3.Connection, key: str, *, at: str) -> None:
    """Take a task green and then done — the only path the Done gate allows."""
    items.update_item(conn, key, test_status="green", at=at)
    items.update_item(conn, key, status="done", at=at)


def test_digest_lists_what_closed_that_day(conn: sqlite3.Connection) -> None:
    _seed(conn)
    _close(conn, "AUTH-3", at="2026-08-04T15:00:00")
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert [i.key for i in result.done] == ["AUTH-3"]


def test_digest_ignores_what_closed_on_another_day(conn: sqlite3.Connection) -> None:
    _seed(conn)
    _close(conn, "AUTH-3", at="2026-08-03T15:00:00")
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert result.done == ()


def test_digest_carries_the_still_red_tests(conn: sqlite3.Connection) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-4", test_status="red", at="2026-08-04T15:00:00")
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert [i.key for i in result.red] == ["AUTH-4"]


def test_a_forced_done_needs_attention(conn: sqlite3.Connection) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH-3", test_status="red", at="2026-08-04T14:00:00")
    items.update_item(
        conn, "AUTH-3", status="done", force=True,
        reason="flaky runner, verified by hand", at="2026-08-04T15:00:00",
    )
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert [e.field for e in result.attention] == ["done_forced"]
    assert result.attention[0].new == "flaky runner, verified by hand"


def test_a_failed_push_needs_attention(conn: sqlite3.Connection) -> None:
    def failing(text: str, *, settings: config.Settings, title: str | None = None):
        return notify.PushResult(ok=False, error="URLError: no route to host")

    brief.publish(
        conn, title="Brief 2026-08-04", body="body", kind="brief", push=True,
        settings=config.Settings(ntfy_topic="t"), pusher=failing,
        at="2026-08-04T07:00:00",
    )
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert [e.field for e in result.attention] == ["push"]


def test_a_successful_push_does_not_need_attention(conn: sqlite3.Connection) -> None:
    def ok(text: str, *, settings: config.Settings, title: str | None = None):
        return notify.PushResult(ok=True, status=200)

    brief.publish(
        conn, title="Brief 2026-08-04", body="body", kind="brief", push=True,
        settings=config.Settings(ntfy_topic="t"), pusher=ok,
        at="2026-08-04T07:00:00",
    )
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert result.attention == ()


def test_activity_splits_human_from_agent(conn: sqlite3.Connection) -> None:
    items.create_item(
        conn, kind="task", title="Mine", project_slug="INBOX", at="2026-08-04T09:00:00"
    )
    items.create_item(
        conn, kind="task", title="Theirs", project_slug="INBOX",
        actor="agent:claude", at="2026-08-04T10:00:00",
    )
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert (result.human_events, result.agent_events) == (1, 1)
    assert result.total_events == 2


def test_activity_counts_only_that_day(conn: sqlite3.Connection) -> None:
    items.create_item(
        conn, kind="task", title="Old", project_slug="INBOX", at="2026-08-03T09:00:00"
    )
    result = brief.build_digest(conn, at="2026-08-04T18:00:00")
    assert result.total_events == 0


def test_render_digest_names_every_section_even_when_empty(
    conn: sqlite3.Connection,
) -> None:
    text = brief.render_digest(brief.build_digest(conn, at="2026-08-04T18:00:00"))
    assert "Digest 2026-08-04" in text
    assert "Closed (0)" in text
    assert "Red tests (0)" in text
    assert "Needs attention (0)" in text
    assert "Activity: 0 events (0 human, 0 agent)" in text


def test_digest_publishes_under_its_own_kind(conn: sqlite3.Connection) -> None:
    digest = brief.build_digest(conn, at="2026-08-04T18:00:00")
    note, result = brief.publish(
        conn, title=f"Digest {digest.date}", body=brief.render_digest(digest),
        kind="digest", at=digest.at,
    )
    assert result is None
    stored = docs.get_note(conn, note.slug)
    assert stored is not None and stored.kind == "digest"
```

- [ ] **Step 6: Run the digest tests to verify they fail**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_brief.py -k digest -v --no-cov`

Expected: FAIL with `AttributeError: module 'onigiri.brief' has no attribute 'build_digest'`.

- [ ] **Step 7: Add the digest to `src/onigiri/brief.py`**

Extend the models import at the top of the file:

```python
from onigiri.models import Event, Item, Note
```

Append to the module:

```python
#: Event fields that mean something went sideways and a human should look. A
#: failed push is the fourth, but it is identified by its value rather than its
#: field name, so it is handled in :func:`_is_attention`.
ATTENTION: tuple[str, ...] = ("done_forced", "test_timeout", "test_reason")


def _is_attention(event: Event) -> bool:
    """Whether this event is one the digest must surface.

    Spec §14: nothing is silently swallowed — a failure either raises to the
    caller or records an event the digest surfaces. This is that surface.
    """
    if event.field == "push":
        return event.new != "ok"
    return event.field in ATTENTION


@dataclass(frozen=True, slots=True)
class Digest:
    """One evening's snapshot. Every field is derived; nothing here is stored."""

    date: str
    at: str
    done: tuple[Item, ...]
    red: tuple[Item, ...]
    attention: tuple[Event, ...]
    human_events: int
    agent_events: int

    @property
    def total_events(self) -> int:
        """Every event recorded that day, whoever recorded it."""
        return self.human_events + self.agent_events


def build_digest(conn: sqlite3.Connection, *, at: str | None = None) -> Digest:
    """Assemble the digest for the day containing ``at``.

    Args:
        conn: Open database connection.
        at: Injected clock, ``YYYY-MM-DDTHH:MM:SS``. Defaults to now.
    """
    ts = at or keys.now()
    day = ts[:10]
    today = [e for e in events.since(conn, f"{day}T00:00:00") if e.ts[:10] == day]
    # An agent is anything whose actor starts with "agent" — `agent:claude` is
    # the documented form, and the prefix is what CLAUDE.md asks agents to pass.
    agent = sum(1 for e in today if e.actor.startswith("agent"))
    return Digest(
        date=day,
        at=ts,
        done=tuple(query.list_items(conn, done_on=day, limit=SCAN_LIMIT)),
        red=_open(query.list_items(conn, test_status="red", limit=SCAN_LIMIT)),
        attention=tuple(e for e in today if _is_attention(e)),
        human_events=len(today) - agent,
        agent_events=agent,
    )


def _event_line(event: Event) -> str:
    subject = event.item_key or event.note_slug or "?"
    return f"  {event.field:<14} {subject:<12} {event.new or ''}"


def render_digest(digest: Digest) -> str:
    """Plain text, suitable for a terminal and for an ntfy body."""
    lines = [f"Digest {digest.date}", ""]
    lines += _section("Closed", digest.done)
    lines += _section("Red tests", digest.red)
    attention = [_event_line(e) for e in digest.attention] or ["  none"]
    lines += [f"Needs attention ({len(digest.attention)})", *attention, ""]
    lines.append(
        f"Activity: {digest.total_events} events "
        f"({digest.human_events} human, {digest.agent_events} agent)"
    )
    return "\n".join(lines)
```

- [ ] **Step 8: Run the digest tests to verify they pass**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_brief.py -v --no-cov`

Expected: all pass — Task 3's tests plus the 10 new ones.

- [ ] **Step 9: Wire the `digest` subcommand into the CLI**

In `_build_parser`, add the subparser immediately after the `brief` one from Task 3:

```python
    dg = sub.add_parser("digest", parents=[common], help="evening digest")
    dg.add_argument("--date", help="YYYY-MM-DD; defaults to today")
    dg.add_argument("--push", action="store_true", help="also send to ntfy")
```

In `_dispatch`, add this `case` immediately after `case "brief":`:

```python
        case "digest":
            summary = brief.build_digest(conn, at=_day_start(args.date))
            text = brief.render_digest(summary)
            note, push = brief.publish(
                conn, title=f"Digest {summary.date}", body=text, kind="digest",
                push=args.push, actor=args.actor, at=summary.at,
            )
            _emit(
                {"digest": _d(summary), "note": _d(note), "push": _d(push)}, j, text
            )
```

- [ ] **Step 10: Write the CLI tests**

Append to `tests/test_cli.py`:

```python
def test_digest_prints_and_persists(
    capsys: pytest.CaptureFixture[str], oni_home: Path
) -> None:
    assert cli.main(["digest", "--date", "2026-08-04"]) == 0
    assert "Digest 2026-08-04" in capsys.readouterr().out

    conn = db.connect(config.db_path())
    try:
        rows = conn.execute("SELECT kind FROM note").fetchall()
    finally:
        conn.close()
    assert [r["kind"] for r in rows] == ["digest"]


def test_digest_json_carries_the_note_and_no_push(
    capsys: pytest.CaptureFixture[str], oni_home: Path
) -> None:
    assert cli.main(["digest", "--date", "2026-08-04", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["digest"]["date"] == "2026-08-04"
    assert payload["note"]["kind"] == "digest"
    assert payload["push"] is None


def test_digest_rejects_a_malformed_date(
    capsys: pytest.CaptureFixture[str], oni_home: Path
) -> None:
    assert cli.main(["digest", "--date", "the-4th"]) == 2
    assert "the-4th" in capsys.readouterr().err
```

- [ ] **Step 11: Run the CLI tests and then the full suite**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_cli.py -v --no-cov`

Expected: all pass, including the three new `digest` tests.

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest`

Expected: all tests pass, coverage at or above 80%.

- [ ] **Step 12: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/brief.py src/onigiri/query.py src/onigiri/cli.py \
        tests/test_brief.py tests/test_query.py tests/test_cli.py
git commit -m "feat(brief): evening digest surfacing what closed and what needs a look"
```

---

### Task 5: The calendar — RFC 5545 by hand, served on loopback

**Files:**
- Create: `src/onigiri/ics.py`
- Modify: `src/onigiri/cli.py` — the `export --ics` and `serve-ics` subcommands
- Test: `tests/test_ics.py`
- Test: `tests/test_cli.py` (append)

**Interfaces:**
- Consumes: `query.list_items`, `models.Item`, `db.connect`, `db.init_schema`, `config.home`, `config.db_path`, `config.load`, `config.Settings.ics_port`, `keys.now`.
- Produces:
  - `ics.PRODID: str`, `ics.CALENDAR_PATH: str`, `ics.HOST: str`, `ics.LOOPBACK: frozenset[str]`, `ics.LINE_LIMIT: int`, `ics.FAR_FUTURE: str`, `ics.LIMIT: int`
  - `ics.STATUS: dict[str, str]` — item status to VEVENT `STATUS`.
  - `ics.uid(key: str) -> str`
  - `ics.escape(text: str) -> str`
  - `ics.fold(line: str) -> str`
  - `ics.sequence(conn: sqlite3.Connection, key: str) -> int`
  - `ics.event_lines(conn: sqlite3.Connection, item: Item, *, dtstamp: str) -> list[str]`
  - `ics.render(conn: sqlite3.Connection, *, at: str | None = None) -> str`
  - `ics.default_path() -> Path`
  - `ics.write(conn: sqlite3.Connection, path: Path | str | None = None, *, at: str | None = None) -> Path`
  - `ics.make_handler(db_path: Path) -> type[http.server.BaseHTTPRequestHandler]`
  - `ics.serve(*, db_path: Path, port: int, host: str = HOST) -> http.server.ThreadingHTTPServer` — binds and returns; the caller calls `serve_forever`.
  - `cli` gains `case "export":` (the `--ics` half) and `case "serve-ics":`.

**Why this overrides spec §8's stack line.** The spec named the `icalendar` package and "the same FastAPI app". Neither survives contact with this codebase's zero-dependency rule: the RFC 5545 subset a due date needs is `VCALENDAR`/`VEVENT`/`UID`/`SEQUENCE`/`DTSTAMP`/`DTSTART`/`DTEND`/`SUMMARY`/`DESCRIPTION`/`STATUS`, which is the ~90 lines below, and `http.server` binds a loopback port in three. The spec has been amended to match; this note stays so nobody re-litigates it mid-task.

**Why the server renders live instead of serving a file.** Spec §8's table had an hourly `calendar-export` agent rewriting a file the server then served. Rendering from SQLite on each GET deletes both the staleness window and the agent: Calendar.app polls every 5 minutes, and a render is one indexed query. `oni export --ics` still writes a file, because a derived artifact you can look at is worth three lines.

**The two things every hand-rolled iCalendar gets wrong**, both tested below: lines fold at 75 **octets** and a fold must never split a multi-byte character; and an all-day `DTEND` is **exclusive**, so a task due the 4th ends on the 5th.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_ics.py`:

```python
import sqlite3
import threading
import urllib.request
from pathlib import Path

import pytest

from onigiri import db, ics, items


def _due(conn: sqlite3.Connection, title: str, due: str | None) -> str:
    """One unfiled task, which is the shortest path to an item with a due date."""
    return items.create_item(
        conn, kind="task", title=title, project_slug="CAL", due=due,
        at="2026-08-04T09:00:00",
    ).key


def _unfold(text: str) -> str:
    """Reverse RFC 5545 folding: a CRLF followed by one space is not a break."""
    return text.replace("\r\n ", "")


def test_fold_leaves_a_short_line_alone() -> None:
    assert ics.fold("SUMMARY:hello") == "SUMMARY:hello"


def test_fold_breaks_at_75_octets_with_a_leading_space() -> None:
    folded = ics.fold("SUMMARY:" + "a" * 200)
    lines = folded.split("\r\n")
    assert len(lines[0].encode("utf-8")) <= ics.LINE_LIMIT
    assert all(line.startswith(" ") for line in lines[1:])
    assert _unfold(folded) == "SUMMARY:" + "a" * 200


def test_fold_never_splits_a_multibyte_character() -> None:
    # "é" is two octets; a naive 75-character fold splits one in half and the
    # whole calendar becomes undecodable.
    folded = ics.fold("SUMMARY:" + "é" * 100)
    for line in folded.split("\r\n"):
        line.encode("utf-8").decode("utf-8")  # must not raise
    assert _unfold(folded) == "SUMMARY:" + "é" * 100


def test_escape_handles_backslash_semicolon_comma_and_newline() -> None:
    assert ics.escape("a\\b;c,d\ne") == "a\\\\b\\;c\\,d\\ne"


def test_escape_leaves_a_colon_alone() -> None:
    # RFC 5545 escapes ; , \ and newline in TEXT. A colon is not on that list.
    assert ics.escape("see: this") == "see: this"


def test_uid_is_stable_for_a_key() -> None:
    assert ics.uid("AUTH-3") == ics.uid("AUTH-3")


def test_uid_differs_between_keys() -> None:
    assert ics.uid("AUTH-3") != ics.uid("AUTH-4")


def test_sequence_grows_with_the_event_log(conn: sqlite3.Connection) -> None:
    key = _due(conn, "Ship", "2026-08-04")
    before = ics.sequence(conn, key)
    items.update_item(conn, key, title="Ship it", at="2026-08-04T10:00:00")
    assert ics.sequence(conn, key) > before


def test_all_day_dtend_is_the_following_day(conn: sqlite3.Connection) -> None:
    _due(conn, "Ship", "2026-08-04")
    text = ics.render(conn, at="2026-08-04T09:00:00")
    assert "DTSTART;VALUE=DATE:20260804" in text
    assert "DTEND;VALUE=DATE:20260805" in text


def test_status_maps_dropped_to_cancelled(conn: sqlite3.Connection) -> None:
    key = _due(conn, "Ship", "2026-08-04")
    items.update_item(conn, key, status="dropped", at="2026-08-04T10:00:00")
    assert "STATUS:CANCELLED" in ics.render(conn, at="2026-08-04T11:00:00")


def test_status_maps_waiting_to_tentative(conn: sqlite3.Connection) -> None:
    key = _due(conn, "Ship", "2026-08-04")
    items.update_item(conn, key, status="waiting", at="2026-08-04T10:00:00")
    assert "STATUS:TENTATIVE" in ics.render(conn, at="2026-08-04T11:00:00")


def test_render_uses_crlf_throughout(conn: sqlite3.Connection) -> None:
    _due(conn, "Ship", "2026-08-04")
    text = ics.render(conn, at="2026-08-04T09:00:00")
    assert "\r\n" in text
    assert "\n" not in text.replace("\r\n", "")


def test_render_omits_items_with_no_due_date(conn: sqlite3.Connection) -> None:
    _due(conn, "Dated", "2026-08-04")
    _due(conn, "Undated", None)
    text = ics.render(conn, at="2026-08-04T09:00:00")
    assert text.count("BEGIN:VEVENT") == 1
    assert "Undated" not in text


def test_render_is_ordered_by_key(conn: sqlite3.Connection) -> None:
    first = _due(conn, "Alpha", "2026-08-09")
    second = _due(conn, "Beta", "2026-08-04")
    items.update_item(conn, second, priority=9, at="2026-08-04T10:00:00")
    text = ics.render(conn, at="2026-08-04T11:00:00")
    # Priority orders `oni ls`; it must not reorder a file that gets diffed.
    assert text.index(ics.uid(first)) < text.index(ics.uid(second))


def test_regenerating_produces_identical_bytes(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """Spec §15: deleting a derived artifact must be a rebuild, never a change."""
    _due(conn, "Ship", "2026-08-04")
    target = tmp_path / "calendar.ics"
    ics.write(conn, target, at="2026-08-04T09:00:00")
    first = target.read_bytes()
    target.unlink()
    ics.write(conn, target, at="2026-08-04T09:00:00")
    assert target.read_bytes() == first


def test_write_does_not_translate_the_line_endings(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    _due(conn, "Ship", "2026-08-04")
    target = ics.write(conn, tmp_path / "calendar.ics", at="2026-08-04T09:00:00")
    assert b"\r\r\n" not in target.read_bytes()


def test_serve_refuses_a_routable_host(tmp_path: Path) -> None:
    # The Google catch: a subscribable URL Google can reach is a URL anyone can
    # reach, and the payload is your task titles.
    with pytest.raises(ValueError, match="loopback"):
        ics.serve(db_path=tmp_path / "x.db", port=0, host="0.0.0.0")


def test_the_server_returns_the_calendar(tmp_path: Path) -> None:
    path = tmp_path / "serve.db"
    conn = db.connect(path)
    db.init_schema(conn)
    _due(conn, "Ship", "2026-08-04")
    conn.close()

    server = ics.serve(db_path=path, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        url = f"http://{host}:{port}{ics.CALENDAR_PATH}"
        with urllib.request.urlopen(url, timeout=5) as response:
            body = response.read().decode("utf-8")
            content_type = response.headers["Content-Type"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert body.startswith("BEGIN:VCALENDAR")
    assert "Ship" in body
    assert content_type == "text/calendar; charset=utf-8"


def test_the_server_404s_on_any_other_path(tmp_path: Path) -> None:
    path = tmp_path / "serve.db"
    conn = db.connect(path)
    db.init_schema(conn)
    conn.close()

    server = ics.serve(db_path=path, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(f"http://{host}:{port}/secrets", timeout=5)
        assert caught.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
```

Add `import urllib.error` to that file's imports alongside `urllib.request`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_ics.py -v --no-cov`

Expected: collection FAILS with `ModuleNotFoundError: No module named 'onigiri.ics'`.

- [ ] **Step 3: Write the implementation**

Create `src/onigiri/ics.py`:

```python
"""The calendar projection: items with a due date, as RFC 5545 text.

Hand-rolled rather than delegated to a package, because the subset a due date
needs is small and this project has no runtime dependencies. Two details are
where every hand-rolled implementation goes wrong, and both are tested: lines
fold at 75 **octets** and a fold must never split a multi-byte character, and an
all-day ``DTEND`` is **exclusive**.

Nothing reads this back. Deleting the file is a rebuild, never data loss.
"""

from __future__ import annotations

import hashlib
import http.server
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from onigiri import config, db, keys, query
from onigiri.models import Item

PRODID = "-//onigiri//oni//EN"
CALENDAR_PATH = "/calendar.ics"

#: Bind address. Apple Calendar fetches from this machine, so loopback is
#: enough. Google fetches subscribed URLs from Google's servers, where
#: 127.0.0.1 means nothing — reaching it would mean publishing your task titles
#: at a guessable address, so a routable bind is refused rather than configured.
HOST = "127.0.0.1"
LOOPBACK: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

#: RFC 5545 §3.1: content lines are folded at 75 octets, excluding the CRLF.
LINE_LIMIT = 75

#: `due <= FAR_FUTURE` is how "has a due date at all" is spelled with the one
#: filter query.list_items offers. Cheaper than a second parameter nothing else
#: would use.
FAR_FUTURE = "9999-12-31"
LIMIT = 5000

#: VEVENT has no COMPLETED — that value belongs to VTODO. A finished item is
#: still a confirmed event that happened.
STATUS: dict[str, str] = {
    "backlog": "CONFIRMED",
    "working": "CONFIRMED",
    "waiting": "TENTATIVE",
    "done": "CONFIRMED",
    "dropped": "CANCELLED",
}


def uid(key: str) -> str:
    """A stable UID for an item key.

    Subscribed calendars match on UID, so this must not drift: the same task
    must update in place rather than appear twice.
    """
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    return f"{digest}@onigiri.local"


def escape(text: str) -> str:
    """Escape RFC 5545 TEXT. Backslash first, or the other escapes get eaten."""
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def fold(line: str) -> str:
    """Fold one content line at 75 octets, never mid-character.

    Continuation lines begin with a single space, which is not part of the
    value, so each one carries a byte less than the first.
    """
    raw = line.encode("utf-8")
    if len(raw) <= LINE_LIMIT:
        return line
    chunks: list[str] = []
    start = 0
    limit = LINE_LIMIT
    while start < len(raw):
        end = min(start + limit, len(raw))
        # 0b10xxxxxx is a UTF-8 continuation byte: back off until `end` sits on
        # a character boundary.
        while end < len(raw) and (raw[end] & 0xC0) == 0x80:
            end -= 1
        chunks.append(raw[start:end].decode("utf-8"))
        start = end
        limit = LINE_LIMIT - 1
    return "\r\n ".join(chunks)


def sequence(conn: sqlite3.Connection, key: str) -> int:
    """Revision number for an item, derived from its event count.

    The event log is append-only, so this only ever grows — which is exactly
    what SEQUENCE requires, and it needs no column of its own.
    """
    row = conn.execute(
        "SELECT count(*) FROM event WHERE item_key = ?", (key,)
    ).fetchone()
    return int(row[0])


def _description(item: Item) -> str:
    return f"status: {item.status}\ntest: {item.test_status}\npath: {item.path}"


def event_lines(conn: sqlite3.Connection, item: Item, *, dtstamp: str) -> list[str]:
    """One VEVENT, folded.

    Raises:
        ValueError: ``item.due`` is not a valid ISO date.
    """
    assert item.due is not None  # callers filter on `due`; render() is the only one
    start = date.fromisoformat(item.due)
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid(item.key)}",
        f"SEQUENCE:{sequence(conn, item.key)}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART;VALUE=DATE:{start.strftime('%Y%m%d')}",
        # Exclusive, per RFC 5545 §3.8.2.2. A task due the 4th ends on the 5th;
        # the day-early bug is what this line exists to not have.
        f"DTEND;VALUE=DATE:{(start + timedelta(days=1)).strftime('%Y%m%d')}",
        f"SUMMARY:{escape(f'{item.key} {item.title}')}",
        f"DESCRIPTION:{escape(_description(item))}",
        f"STATUS:{STATUS[item.status]}",
        "END:VEVENT",
    ]
    return [fold(line) for line in lines]


def render(conn: sqlite3.Connection, *, at: str | None = None) -> str:
    """The whole calendar as RFC 5545 text, CRLF-terminated.

    Args:
        conn: Open database connection.
        at: Injected clock, used for DTSTAMP. Defaults to now.
    """
    ts = at or keys.now()
    dtstamp = f"{ts.replace('-', '').replace(':', '')}Z"
    rows = sorted(
        query.list_items(conn, due_before=FAR_FUTURE, limit=LIMIT),
        key=lambda i: i.key,  # priority orders `oni ls`; a diffed file wants keys
    )
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Onigiri",
    ]
    for item in rows:
        lines += event_lines(conn, item, dtstamp=dtstamp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def default_path() -> Path:
    """Where ``oni export --ics`` writes when given no path."""
    return config.home() / "calendar.ics"


def write(
    conn: sqlite3.Connection,
    path: Path | str | None = None,
    *,
    at: str | None = None,
) -> Path:
    """Render the calendar to a file. Returns the path written."""
    target = Path(path) if path is not None else default_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    # newline="" or Python translates the \n half of every CRLF again, and the
    # file ships with \r\r\n on any platform whose linesep is not \n.
    target.write_text(render(conn, at=at), encoding="utf-8", newline="")
    return target


def make_handler(db_path: Path) -> type[http.server.BaseHTTPRequestHandler]:
    """A handler that renders the calendar from ``db_path`` on every GET.

    A connection per request, because a sqlite3 connection belongs to the thread
    that made it and this server is threaded. Read-only, because a calendar feed
    has no business writing.
    """

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 — the name http.server dispatches on
            if self.path.split("?", 1)[0] != CALENDAR_PATH:
                self.send_error(404, "no such calendar")
                return
            conn = db.connect(db_path, read_only=True)
            try:
                body = render(conn).encode("utf-8")
            finally:
                conn.close()
            self.send_response(200)
            self.send_header("Content-Type", "text/calendar; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            """Silence. Calendar.app polls every five minutes, forever, and a
            launchd log nobody can read past is the same as no log."""

    return Handler


def serve(
    *, db_path: Path, port: int, host: str = HOST
) -> http.server.ThreadingHTTPServer:
    """Bind the calendar server. The caller runs ``serve_forever``.

    Args:
        db_path: Database to render from.
        port: TCP port. 0 asks the OS for a free one, which is what tests use.
        host: Bind address. Must be loopback.

    Raises:
        ValueError: ``host`` is routable. See :data:`HOST`.
    """
    if host not in LOOPBACK:
        raise ValueError(
            f"refusing to bind {host!r}: the calendar serves loopback only, and a"
            f" reachable feed publishes your task titles at a guessable address"
        )
    return http.server.ThreadingHTTPServer((host, port), make_handler(db_path))
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_ics.py -v --no-cov`

Expected: 19 passed.

- [ ] **Step 5: Wire `export --ics` and `serve-ics` into the CLI**

Extend the import in `src/onigiri/cli.py` to include the new module — Task 3 already
added `brief`:

```python
from onigiri import (
    brief, ci, config, db, docs, ics, items, junit, links, query, repos, runner, search,
)
```

In `_build_parser`, add both subparsers immediately after the `digest` one:

```python
    # nargs="?" is what makes `--ics` and `--ics PATH` both work: absent leaves
    # the default None, present-without-a-value gives the const "", and "" means
    # "use the default path". Two flags instead of four.
    ex = sub.add_parser("export", parents=[common], help="write derived artifacts")
    ex.add_argument("--ics", nargs="?", const="", default=None, metavar="PATH",
                    help="write the calendar; PATH defaults to $ONIGIRI_HOME/calendar.ics")

    sv = sub.add_parser("serve-ics", parents=[common], help="serve the calendar on loopback")
    sv.add_argument("--port", type=int, help="defaults to [ics].port in config.toml")
```

In `_dispatch`, add these two cases immediately after `case "digest":`:

```python
        case "export":
            if args.ics is None:
                print("error: nothing to export; pass --ics", file=sys.stderr)
                return 2
            written = [str(ics.write(conn, args.ics or None))]
            _emit(written, j, "\n".join(written))
        case "serve-ics":
            port = args.port if args.port is not None else config.load().ics_port
            server = ics.serve(db_path=config.db_path(), port=port)
            host, bound = server.server_address[:2]
            print(f"serving http://{host}:{bound}{ics.CALENDAR_PATH}", file=sys.stderr)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
```

Task 6 extends the `export` case with `--md`; the `args.ics is None` guard becomes a
check for both flags there.

- [ ] **Step 6: Write the CLI tests**

Append to `tests/test_cli.py`:

```python
def test_export_ics_writes_the_file(
    capsys: pytest.CaptureFixture[str], oni_home: Path, tmp_path: Path
) -> None:
    target = tmp_path / "out.ics"
    assert cli.main(["export", "--ics", str(target)]) == 0
    assert target.read_text(encoding="utf-8").startswith("BEGIN:VCALENDAR")
    assert str(target) in capsys.readouterr().out


def test_export_ics_with_no_path_uses_onigiri_home(
    capsys: pytest.CaptureFixture[str], oni_home: Path
) -> None:
    assert cli.main(["export", "--ics"]) == 0
    assert (oni_home / "calendar.ics").exists()


def test_export_with_no_flag_is_a_user_error(
    capsys: pytest.CaptureFixture[str], oni_home: Path
) -> None:
    assert cli.main(["export"]) == 2
    assert "nothing to export" in capsys.readouterr().err
```

- [ ] **Step 7: Run the CLI tests and then the full suite**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_cli.py -v --no-cov`

Expected: all pass, including the three new `export` tests.

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest`

Expected: all tests pass, coverage at or above 80%.

- [ ] **Step 8: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/ics.py src/onigiri/cli.py tests/test_ics.py tests/test_cli.py
git commit -m "feat(ics): hand-rolled RFC 5545 calendar served on loopback"
```

---
### Task 6: The markdown export

**Files:**
- Create: `src/onigiri/export.py`
- Modify: `src/onigiri/cli.py` — the `--md` and `--commit` half of `export`
- Test: `tests/test_export.py`
- Test: `tests/test_cli.py` (append)

**Interfaces:**
- Consumes: `query.list_items`, `query.tree`, `query.unfiled`, `repos.list_repos`, `brief.CLOSED`, `keys.now`, `config.home`, `models.Item`, `models.Note`, `models.Goal`.
- Produces:
  - `export.ExportError(Exception)`
  - `export.LIMIT: int`
  - `export.default_dir() -> Path`
  - `export.render_index(conn: sqlite3.Connection, *, at: str | None = None) -> str`
  - `export.render_project(conn: sqlite3.Connection, key: str) -> str`
  - `export.render_note(note: Note) -> str`
  - `export.write_markdown(conn: sqlite3.Connection, directory: Path | str | None = None, *, at: str | None = None) -> list[Path]`
  - `export.git_commit(directory: Path, *, message: str) -> str | None`
  - `cli` gains `--md [DIR]` and `--commit` on the `export` subparser.

**The invariant this task exists to enforce (spec §3, §15):** deleting the export and regenerating produces identical files. That means two things in the code — the output is ordered by key and slug so it never depends on row order, and every time-dependent byte comes from the injected clock — and one thing tests must prove: a stale file left behind by a deleted item is removed, or the second run is not identical to the first.

**Where it may not write (spec §13, `docs/testing.md` §6):** never into a managed repo. Repo to planner is a name; planner to repo is nothing. A status that exists both in the database and in a file inside the repo is a status that disagrees with itself, and a dispatcher that loops forever on finished work. `write_markdown` refuses rather than trusting the caller.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_export.py`:

```python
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
    export.write_markdown(conn, target, at="2026-08-04T18:00:00")
    handwritten = target / "README.md"
    handwritten.write_text("mine", encoding="utf-8")
    export.write_markdown(conn, target, at="2026-08-04T18:00:00")
    assert handwritten.read_text(encoding="utf-8") == "mine"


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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_export.py -v --no-cov`

Expected: collection FAILS with `ModuleNotFoundError: No module named 'onigiri.export'`.

- [ ] **Step 3: Write the implementation**

Create `src/onigiri/export.py`:

```python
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
        ExportError: the destination is a managed repo, or inside one.
    """
    target = Path(directory) if directory is not None else default_dir()
    _guard(conn, target)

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
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_export.py -v --no-cov`

Expected: 16 passed.

- [ ] **Step 5: Wire `--md` into the CLI**

Extend the import in `src/onigiri/cli.py`:

```python
from onigiri import (
    brief, ci, config, db, docs, export, ics, items, junit, links, query, repos,
    runner, search,
)
```

In `_build_parser`, extend the `export` subparser Task 5 added:

```python
    ex = sub.add_parser("export", parents=[common], help="write derived artifacts")
    ex.add_argument("--ics", nargs="?", const="", default=None, metavar="PATH",
                    help="write the calendar; PATH defaults to $ONIGIRI_HOME/calendar.ics")
    ex.add_argument("--md", nargs="?", const="", default=None, metavar="DIR",
                    help="write the markdown projection; DIR defaults to"
                         " $ONIGIRI_HOME/export")
    ex.add_argument("--commit", action="store_true",
                    help="git-commit the markdown destination after writing")
```

Replace the `case "export":` block from Task 5 with:

```python
        case "export":
            if args.ics is None and args.md is None:
                print("error: nothing to export; pass --ics or --md", file=sys.stderr)
                return 2
            if args.commit and args.md is None:
                print("error: --commit needs --md", file=sys.stderr)
                return 2
            written: list[str] = []
            if args.ics is not None:
                written.append(str(ics.write(conn, args.ics or None)))
            if args.md is not None:
                directory = (
                    pathlib.Path(args.md) if args.md else export.default_dir()
                )
                written += [str(p) for p in export.write_markdown(conn, directory)]
                if args.commit:
                    sha = export.git_commit(
                        directory, message=f"export {keys.now()[:10]}"
                    )
                    print(sha or "nothing to commit", file=sys.stderr)
            _emit(written, j, "\n".join(written))
```

Add `import pathlib` to the stdlib imports and `keys` to the package import, keeping
both alphabetical:

```python
import argparse
import dataclasses
import datetime
import json
import pathlib
import shlex
import sqlite3
import sys
from typing import Any
```

```python
from onigiri import (
    brief, ci, config, db, docs, export, ics, items, junit, keys, links, query,
    repos, runner, search,
)
```

`export.ExportError` must reach the user as exit 2 rather than a traceback. In `main`,
extend the except clause:

```python
    except (KeyError, ValueError, sqlite3.IntegrityError, repos.ConfigError,
            items.DoneGateError, junit.JUnitError, export.ExportError) as exc:
```

- [ ] **Step 6: Write the CLI tests**

Append to `tests/test_cli.py`:

```python
def test_export_md_writes_the_projection(
    capsys: pytest.CaptureFixture[str], oni_home: Path, tmp_path: Path
) -> None:
    target = tmp_path / "vault"
    assert cli.main(["export", "--md", str(target)]) == 0
    assert (target / "index.md").exists()
    assert str(target / "index.md") in capsys.readouterr().out


def test_export_commit_without_md_is_a_user_error(
    capsys: pytest.CaptureFixture[str], oni_home: Path
) -> None:
    assert cli.main(["export", "--ics", "--commit"]) == 2
    assert "--commit needs --md" in capsys.readouterr().err


def test_export_md_into_a_managed_repo_exits_two(
    capsys: pytest.CaptureFixture[str], oni_home: Path, tmp_path: Path
) -> None:
    code = tmp_path / "code"
    code.mkdir()
    assert cli.main(["repo", "add", str(code)]) == 0
    assert cli.main(["export", "--md", str(code)]) == 2
    assert "managed repo" in capsys.readouterr().err
```

- [ ] **Step 7: Run the CLI tests and then the full suite**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_cli.py -v --no-cov`

Expected: all pass, including the three new `export --md` tests.

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest`

Expected: all tests pass, coverage at or above 80%.

- [ ] **Step 8: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/export.py src/onigiri/cli.py tests/test_export.py tests/test_cli.py
git commit -m "feat(export): markdown projection that rebuilds byte-identically"
```

---

### Task 7: The launchd agents

**Files:**
- Create: `src/onigiri/agents.py`
- Modify: `src/onigiri/cli.py` — the `install-agents` subcommand
- Test: `tests/test_agents.py`
- Test: `tests/test_cli.py` (append)

**Interfaces:**
- Consumes: `config.home`, and every subcommand built in Tasks 3–6 — `brief`, `digest`, `export --md --commit`, `serve-ics`.
- Produces:
  - `agents.LABEL_PREFIX: str`, `agents.WEEKDAYS: tuple[int, ...]`
  - `agents.Agent(name: str, args: tuple[str, ...], calendar: tuple[dict[str, int], ...] = (), keep_alive: bool = False)` — frozen, slotted, with a `label: str` property.
  - `agents.AGENTS: tuple[Agent, ...]`
  - `agents.oni_path() -> Path`
  - `agents.default_log_dir() -> Path`
  - `agents.default_target_dir() -> Path`
  - `agents.plist(agent: Agent, *, executable: Path, log_dir: Path) -> bytes`
  - `agents.install(*, executable: Path, log_dir: Path, target_dir: Path, write: bool = False, which: tuple[Agent, ...] = AGENTS) -> list[tuple[Path, bytes]]`
  - `cli` gains `case "install-agents":`.

**Why launchd and not cron:** this Mac has `sleep 1` in `pmset`. With the lid shut at 07:00 cron skips the job *forever*; launchd `StartCalendarInterval` fires on wake. For a 7am brief that is the whole argument.

**Two plist requirements, learned the hard way and both tested:** an absolute interpreter path in `ProgramArguments`, because launchd sources no profile and runs with a minimal PATH; and `StandardOutPath` + `StandardErrorPath` on every agent, because a launchd job with no log destination is undebuggable.

**Why `--write` is opt-in:** `~/Library/LaunchAgents/` is the user's, and a plan that silently installs four background jobs is a plan nobody can review. Printing is the default; writing is a flag.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_agents.py`:

```python
import plistlib
from pathlib import Path

import pytest

from onigiri import agents, cli

EXE = Path("/opt/onigiri/bin/oni")


def _plist(agent: agents.Agent, tmp_path: Path) -> dict:
    return plistlib.loads(agents.plist(agent, executable=EXE, log_dir=tmp_path))


def _by_name(name: str) -> agents.Agent:
    return next(a for a in agents.AGENTS if a.name == name)


def test_there_are_four_agents() -> None:
    assert {a.name for a in agents.AGENTS} == {
        "morning-brief", "evening-digest", "markdown-export", "calendar",
    }


def test_labels_are_prefixed(tmp_path: Path) -> None:
    for agent in agents.AGENTS:
        assert _plist(agent, tmp_path)["Label"] == f"local.onigiri.{agent.name}"


def test_every_agent_logs_somewhere(tmp_path: Path) -> None:
    for agent in agents.AGENTS:
        data = _plist(agent, tmp_path)
        assert data["StandardOutPath"].startswith(str(tmp_path))
        assert data["StandardErrorPath"].startswith(str(tmp_path))


def test_program_arguments_start_with_an_absolute_path(tmp_path: Path) -> None:
    for agent in agents.AGENTS:
        argv = _plist(agent, tmp_path)["ProgramArguments"]
        assert Path(argv[0]).is_absolute()
        assert argv[0] == str(EXE)


def test_weekday_agents_fire_monday_to_friday(tmp_path: Path) -> None:
    data = _plist(_by_name("morning-brief"), tmp_path)
    assert [e["Weekday"] for e in data["StartCalendarInterval"]] == [1, 2, 3, 4, 5]
    assert {e["Hour"] for e in data["StartCalendarInterval"]} == {7}


def test_the_digest_fires_in_the_evening(tmp_path: Path) -> None:
    data = _plist(_by_name("evening-digest"), tmp_path)
    assert {e["Hour"] for e in data["StartCalendarInterval"]} == {18}


def test_the_nightly_export_has_no_weekday(tmp_path: Path) -> None:
    data = _plist(_by_name("markdown-export"), tmp_path)
    assert len(data["StartCalendarInterval"]) == 1
    assert "Weekday" not in data["StartCalendarInterval"][0]


def test_the_calendar_agent_stays_up(tmp_path: Path) -> None:
    data = _plist(_by_name("calendar"), tmp_path)
    assert data["KeepAlive"] is True
    assert data["RunAtLoad"] is True
    assert "StartCalendarInterval" not in data


def test_scheduled_agents_do_not_run_at_load(tmp_path: Path) -> None:
    # RunAtLoad on a 7am job means it also fires whenever you log in.
    assert _plist(_by_name("morning-brief"), tmp_path)["RunAtLoad"] is False


def test_every_agent_invokes_a_real_subcommand() -> None:
    """A renamed subcommand must not leave a launchd job quietly failing."""
    parser = cli._build_parser()
    actions = [a for a in parser._actions if hasattr(a, "choices") and a.choices]
    known = {name for action in actions for name in action.choices}
    for agent in agents.AGENTS:
        assert agent.args[0] in known


def test_install_writes_nothing_by_default(tmp_path: Path) -> None:
    target = tmp_path / "LaunchAgents"
    planned = agents.install(
        executable=EXE, log_dir=tmp_path / "logs", target_dir=target
    )
    assert len(planned) == len(agents.AGENTS)
    assert not target.exists()


def test_install_writes_behind_the_flag(tmp_path: Path) -> None:
    target = tmp_path / "LaunchAgents"
    planned = agents.install(
        executable=EXE, log_dir=tmp_path / "logs", target_dir=target, write=True
    )
    for path, data in planned:
        assert path.read_bytes() == data
        assert plistlib.loads(path.read_bytes())["Label"].startswith("local.onigiri.")


def test_install_names_files_after_the_label(tmp_path: Path) -> None:
    planned = agents.install(
        executable=EXE, log_dir=tmp_path / "logs", target_dir=tmp_path / "out"
    )
    names = sorted(path.name for path, _ in planned)
    assert names[0].startswith("local.onigiri.")
    assert all(name.endswith(".plist") for name in names)


def test_agent_is_frozen() -> None:
    with pytest.raises(Exception):
        agents.AGENTS[0].name = "nope"  # type: ignore[misc]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_agents.py -v --no-cov`

Expected: collection FAILS with `ModuleNotFoundError: No module named 'onigiri.agents'`.

- [ ] **Step 3: Write the implementation**

Create `src/onigiri/agents.py`:

```python
"""launchd LaunchAgents for the scheduled routines.

launchd rather than cron, for one specific reason: this Mac sleeps. With the lid
shut at 07:00 cron skips the job forever, while launchd's
``StartCalendarInterval`` fires on wake.

Plists are printed by default. ``~/Library/LaunchAgents/`` belongs to the user,
and four background jobs installed without being read first is not a thing this
tool does.
"""

from __future__ import annotations

import plistlib
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from onigiri import config

LABEL_PREFIX = "local.onigiri"

#: launchd numbers Sunday 0 through Saturday 6.
WEEKDAYS: tuple[int, ...] = (1, 2, 3, 4, 5)


@dataclass(frozen=True, slots=True)
class Agent:
    """One scheduled routine, as launchd will see it."""

    name: str
    args: tuple[str, ...]
    calendar: tuple[dict[str, int], ...] = ()
    keep_alive: bool = False

    @property
    def label(self) -> str:
        """The launchd label, which is also the plist filename stem."""
        return f"{LABEL_PREFIX}.{self.name}"


def _weekdays_at(hour: int, minute: int = 0) -> tuple[dict[str, int], ...]:
    return tuple({"Weekday": d, "Hour": hour, "Minute": minute} for d in WEEKDAYS)


AGENTS: tuple[Agent, ...] = (
    Agent("morning-brief", ("brief", "--push"), _weekdays_at(7)),
    Agent("evening-digest", ("digest", "--push"), _weekdays_at(18)),
    Agent("markdown-export", ("export", "--md", "--commit"),
          ({"Hour": 23, "Minute": 30},)),
    # The calendar is a server, not a schedule: Calendar.app polls it every five
    # minutes, so it has to be up rather than periodically run.
    Agent("calendar", ("serve-ics",), keep_alive=True),
)


def oni_path() -> Path:
    """Absolute path to the installed ``oni``.

    launchd sources no shell profile and runs with a minimal PATH, so a bare
    ``oni`` in ``ProgramArguments`` never resolves.

    Raises:
        FileNotFoundError: the executable is not installed anywhere findable.
    """
    found = shutil.which("oni")
    if found:
        return Path(found).resolve()
    beside = Path(sys.executable).parent / "oni"
    if beside.exists():
        return beside.resolve()
    raise FileNotFoundError(
        "cannot find the `oni` executable; install the package with `uv sync` first"
    )


def default_log_dir() -> Path:
    """Where agent stdout and stderr go."""
    return config.home() / "logs"


def default_target_dir() -> Path:
    """The user's LaunchAgents directory."""
    return Path.home() / "Library" / "LaunchAgents"


def plist(agent: Agent, *, executable: Path, log_dir: Path) -> bytes:
    """One agent as a launchd property list."""
    data: dict[str, object] = {
        "Label": agent.label,
        "ProgramArguments": [str(executable), *agent.args],
        # A scheduled job that also runs at load fires every time you log in.
        # A server has to run at load or it is not serving.
        "RunAtLoad": agent.keep_alive,
        "StandardOutPath": str(log_dir / f"{agent.name}.out.log"),
        "StandardErrorPath": str(log_dir / f"{agent.name}.err.log"),
    }
    if agent.calendar:
        data["StartCalendarInterval"] = [dict(entry) for entry in agent.calendar]
    if agent.keep_alive:
        data["KeepAlive"] = True
    return plistlib.dumps(data)


def install(
    *,
    executable: Path,
    log_dir: Path,
    target_dir: Path,
    write: bool = False,
    which: tuple[Agent, ...] = AGENTS,
) -> list[tuple[Path, bytes]]:
    """Render every agent, and write them only when asked.

    Args:
        executable: Absolute path to ``oni``. See :func:`oni_path`.
        log_dir: Destination for StandardOutPath and StandardErrorPath.
        target_dir: Where the plists go, usually ``~/Library/LaunchAgents``.
        write: Actually write. False renders and returns without touching disk.
        which: Agents to render. Defaults to all of them.

    Returns:
        ``(path, contents)`` for every agent, whether or not it was written.
    """
    planned = [
        (target_dir / f"{agent.label}.plist",
         plist(agent, executable=executable, log_dir=log_dir))
        for agent in which
    ]
    if write:
        target_dir.mkdir(parents=True, exist_ok=True)
        log_dir.mkdir(parents=True, exist_ok=True)
        for path, data in planned:
            path.write_bytes(data)
    return planned
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_agents.py -v --no-cov`

Expected: 14 passed.

- [ ] **Step 5: Wire `install-agents` into the CLI**

Extend the import in `src/onigiri/cli.py`:

```python
from onigiri import (
    agents, brief, ci, config, db, docs, export, ics, items, junit, keys, links,
    query, repos, runner, search,
)
```

In `_build_parser`, add the subparser immediately after `serve-ics`:

```python
    ia = sub.add_parser("install-agents", parents=[common],
                        help="render the launchd agents; --write to install them")
    ia.add_argument("--write", action="store_true",
                    help="write into ~/Library/LaunchAgents instead of printing")
    ia.add_argument("--target-dir", dest="target_dir",
                    help="where to write; defaults to ~/Library/LaunchAgents")
    ia.add_argument("--log-dir", dest="log_dir",
                    help="agent log destination; defaults to $ONIGIRI_HOME/logs")
```

In `_dispatch`, add this `case` immediately after `case "serve-ics":`:

```python
        case "install-agents":
            target_dir = (
                pathlib.Path(args.target_dir) if args.target_dir
                else agents.default_target_dir()
            )
            log_dir = (
                pathlib.Path(args.log_dir) if args.log_dir
                else agents.default_log_dir()
            )
            planned = agents.install(
                executable=agents.oni_path(), log_dir=log_dir,
                target_dir=target_dir, write=args.write,
            )
            paths = [str(path) for path, _ in planned]
            if args.write:
                _emit(paths, j, "\n".join(paths))
                print(
                    "load them with:\n"
                    + "\n".join(f"  launchctl bootstrap gui/$UID {p}" for p in paths),
                    file=sys.stderr,
                )
            else:
                rendered = "\n\n".join(
                    f"# {path}\n{data.decode('utf-8')}" for path, data in planned
                )
                _emit(paths, j, rendered)
```

`agents.oni_path()` raises `FileNotFoundError` when the package is not installed. Add it
to the handled exceptions in `main` so it exits 2 with its message:

```python
    except (KeyError, ValueError, FileNotFoundError, sqlite3.IntegrityError,
            repos.ConfigError, items.DoneGateError, junit.JUnitError,
            export.ExportError) as exc:
```

- [ ] **Step 6: Write the CLI tests**

Append to `tests/test_cli.py`:

```python
def test_install_agents_prints_without_writing(
    capsys: pytest.CaptureFixture[str], oni_home: Path, tmp_path: Path
) -> None:
    target = tmp_path / "LaunchAgents"
    assert cli.main(["install-agents", "--target-dir", str(target)]) == 0
    out = capsys.readouterr().out
    assert "local.onigiri.morning-brief" in out
    assert not target.exists()


def test_install_agents_writes_behind_the_flag(
    capsys: pytest.CaptureFixture[str], oni_home: Path, tmp_path: Path
) -> None:
    target = tmp_path / "LaunchAgents"
    assert cli.main([
        "install-agents", "--write",
        "--target-dir", str(target), "--log-dir", str(tmp_path / "logs"),
    ]) == 0
    written = sorted(p.name for p in target.glob("*.plist"))
    assert len(written) == 4
    assert "launchctl bootstrap" in capsys.readouterr().err
```

- [ ] **Step 7: Run the CLI tests and then the full suite**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest tests/test_cli.py -v --no-cov`

Expected: all pass, including the two new `install-agents` tests.

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest`

Expected: all tests pass, coverage at or above 80%.

- [ ] **Step 8: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add src/onigiri/agents.py src/onigiri/cli.py tests/test_agents.py tests/test_cli.py
git commit -m "feat(agents): launchd plists printed by default, written on request"
```

---

### Task 8: The routines contract — documentation

**Files:**
- Create: `docs/routines.md`
- Modify: `README.md` — a Routines section
- Modify: `CLAUDE.md` — the two commands an agent should know about (`AGENTS.md` is a symlink to it, so it follows)

**Interfaces:**
- Consumes: every command built in Tasks 3–7.
- Produces: no code. This is the task where the ntfy topic, the calendar subscription, and the Google exposure stop living only in a spec.

**Why this is a task rather than a paragraph in Task 7:** spec §8 requires the Google Calendar exposure be "documented as opt-in with the exposure stated, never a config flag that quietly publishes". A warning nobody wrote down is a warning that does not exist.

- [ ] **Step 1: Write `docs/routines.md`**

```markdown
# Routines

Four scheduled jobs, all optional, all local.

| Agent | Schedule | Command |
|---|---|---|
| `morning-brief` | weekdays 07:00 | `oni brief --push` |
| `evening-digest` | weekdays 18:00 | `oni digest --push` |
| `markdown-export` | nightly 23:30 | `oni export --md --commit` |
| `calendar` | always up | `oni serve-ics` |

    oni install-agents                 # prints the four plists, writes nothing
    oni install-agents --write         # writes them to ~/Library/LaunchAgents
    launchctl bootstrap gui/$UID ~/Library/LaunchAgents/local.onigiri.calendar.plist
    launchctl bootout   gui/$UID/local.onigiri.calendar

launchd rather than cron: with the lid shut at 07:00 cron skips the job forever,
while `StartCalendarInterval` fires on wake.

## Configuration

`$ONIGIRI_HOME/config.toml`, every key optional:

```toml
[ntfy]
server = "https://ntfy.sh"   # or your own
topic  = ""                  # no default; nothing is pushed without one
cache  = false               # true leaves a copy on the server for 12 hours

[ics]
port = 8765
```

## Notifications

`oni brief` and `oni digest` write a `note` row **before** they push. A dead
ntfy server costs you a phone alert and never a record — the notification
service is not the system of record, so `oni search` still finds every brief you
have ever generated.

ntfy topics are unauthenticated: anyone who knows the topic can read it. Use a
long random name, or self-host. The default sends `Cache: no`, which turns off
the server's 12-hour retention; there is nothing to gain from a copy on someone
else's disk when the note is already yours.

A push that fails is recorded as an event and shows up in that evening's digest
under "Needs attention", alongside any task forced past a red test.

## Calendar

`oni serve-ics` binds `127.0.0.1` and renders the feed from the database on
every request, so there is no file to go stale. Subscribe in Calendar.app:

    File → New Calendar Subscription → http://127.0.0.1:8765/calendar.ics

Set the refresh to 5 minutes. Subscribed calendars are read-only in Calendar.app,
which is correct — this is a projection of the planning system, not a place to
hand-edit. Items update in place rather than duplicating, because each event
carries a stable `UID` derived from the item key and a `SEQUENCE` derived from
its event count.

**Google Calendar does not work this way, and the difference matters.** Apple
fetches from this machine, so loopback is enough. Google fetches subscribed URLs
*from Google's servers*, where `127.0.0.1` means nothing — it needs a publicly
reachable URL, which puts your task titles on the open internet at a guessable
address. `oni serve-ics` refuses a non-loopback bind for that reason. If you
want it anyway, put an authenticated tunnel in front of it deliberately;
Onigiri will not hand you a flag that quietly publishes.

## Markdown export

`oni export --md` writes a projection to `$ONIGIRI_HOME/export`:

    index.md              every project, open and red counts, what is unfiled
    projects/AUTH.md      one project's whole tree
    notes/<slug>.md       one file per note

Nothing reads these back. Deleting them is a rebuild, not data loss — regenerating
produces byte-identical files, and files left behind by deleted rows are removed.

`oni export --md DIR` writes somewhere else. `--commit` git-commits the
destination, so it has to be a git repo you own.
It will never be a repo Onigiri manages: exporting into a registered repo is
refused outright. Repo to planner is a name; planner to repo is nothing
(see [testing.md](testing.md) §6).
```

- [ ] **Step 2: Add the Routines section to `README.md`**

Insert immediately before the `## The test gate` section:

```markdown
## Routines

    oni brief                  # what is due, moving, red, and unfiled
    oni digest                 # what closed today, and what needs a look
    oni export --ics           # write the calendar file
    oni serve-ics              # serve it on 127.0.0.1 for Calendar.app
    oni export --md            # markdown projection of the whole store
    oni install-agents         # launchd plists for all of the above

Both `brief` and `digest` are persisted as notes before anything is pushed, so a
notification service is never the system of record. See
[docs/routines.md](docs/routines.md) for the ntfy topic, the calendar
subscription, and why Google Calendar is not the supported path.
```

Then update the `## Status` section to read:

```markdown
## Status

Core (schema + CLI), the test gate, and the routines. Voice capture, the web UI,
and charts are separate plans.
```

- [ ] **Step 3: Add the two agent-facing commands to `CLAUDE.md`**

In the `## For agents` command block, add these two lines after the `oni search` line:

```
    oni brief --json                      what is due, moving, red, unfiled
    oni digest --json                     what closed today, what needs a look
```

`AGENTS.md` is a symlink to `CLAUDE.md`, so it follows automatically — do not edit it
separately, and do not replace the symlink with a copy.

- [ ] **Step 4: Verify the symlink still holds**

Run: `cd /Users/tannerkunz/coding/onigiri && test -L AGENTS.md && diff -q AGENTS.md CLAUDE.md`

Expected: no output, exit 0.

- [ ] **Step 5: Run the full suite one last time**

Run: `cd /Users/tannerkunz/coding/onigiri && uv run pytest`

Expected: all tests pass, coverage at or above 80%.

- [ ] **Step 6: Commit**

```bash
cd /Users/tannerkunz/coding/onigiri
git add docs/routines.md README.md CLAUDE.md
git commit -m "docs: document the routines, the calendar subscription, and the ntfy topic"
```

---

## Self-Review

Run this after Task 8, against `docs/spec.md`.

**Spec coverage:**

| Spec requirement | Task |
|---|---|
| §8 launchd rather than cron, `StartCalendarInterval` | 7 |
| §8 absolute interpreter path, StandardOut/ErrorPath always set | 7 |
| §8 ntfy rather than iMessage, topic from config | 1, 2 |
| §8 `Cache: no`, and why it is safe | 2 |
| §8 brief and digest persisted as notes before any push | 3, 4 |
| §8 `.ics` with stable UID, incrementing SEQUENCE, UTC DTSTAMP | 5 |
| §8 served on 127.0.0.1, subscribed rather than imported | 5 |
| §8 Google fetches from its own servers — documented, not a flag | 5, 8 |
| §8 markdown export, nightly, committed | 6, 7 |
| §3 derived-artifact invariant — deleting is a rebuild | 5, 6 |
| §13 planner writes nothing into a managed repo | 6 |
| §14 nothing silently swallowed; the digest surfaces the event | 4 |
| §15 a brief survives the push failing | 3 |
| §15 deleting the markdown export and regenerating is identical | 6 |

**Deliberate departures from the spec, all now reflected in the spec itself:**

1. **§8 said `icalendar` and "the same FastAPI app".** Both are dropped for stdlib —
   `hashlib` + string formatting + `http.server`. The dependency floor for this plan is
   zero, and the RFC 5545 subset a due date needs is ~90 lines.
2. **§8's `calendar-export` hourly agent is now a KeepAlive server.** Rendering from
   SQLite per request removes the staleness window and one agent. `oni export --ics`
   still writes a file for anyone who wants one.
3. **§17 open question 3 is resolved:** the markdown export goes to
   `$ONIGIRI_HOME/export`, `--commit` is opt-in, and the destination may never be a
   repo Onigiri manages.

**Interfaces that cross tasks** — check these names match before starting any task out
of order: `config.Settings` (Task 1) is read by Tasks 2, 3, 5. `notify.push` and
`notify.PushResult` (Task 2) are called by `brief.publish` (Task 3), which Task 4 reuses
unchanged. `cli._day_start` (Task 3) is reused by Task 4. `query.list_items` gains
`done_on` in Task 4 and is called with `due_before` by Task 5. `brief.CLOSED` (Task 3)
is imported by Task 6. Every subcommand from Tasks 3–6 is named in `agents.AGENTS`
(Task 7), and `test_every_agent_invokes_a_real_subcommand` is what catches a rename.
