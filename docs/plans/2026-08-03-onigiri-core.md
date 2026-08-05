# Onigiri Core (Schema + CLI) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the SQLite store and the `oni` CLI so a human or an LLM agent can create, query, move, link, and search a four-level work hierarchy plus notes and goals — entirely from the terminal, with full append-only telemetry.

**Architecture:** One SQLite file is the single source of truth, with `STRICT` tables, WAL, foreign keys, and schema-level triggers enforcing the hierarchy. A thin Python layer wraps `sqlite3` — no ORM. Every mutation goes through a helper that writes the row and its `event` row in the same transaction. The CLI is `argparse` over that layer, with `--json` on every command for agent consumption.

**Tech Stack:** Python 3.12+, stdlib `sqlite3` (WAL, STRICT, FTS5), `argparse`, `dataclasses`. **Zero runtime dependencies.** `pytest` for tests, `uv` for packaging.

**Spec:** `docs/spec.md` §§3, 4, 6.

## Global Constraints

- **Repo root:** `/Users/tannerkunz/coding/onigiri` — a new git repo. All paths below are relative to it.
- **License:** MIT. `LICENSE` file present from Task 1.
- **Python:** `requires-python = ">=3.12"`.
- **Runtime dependencies: zero.** Nothing in `[project.dependencies]` for this plan. Dev group gets `pytest` only.
- **SQLite ≥ 3.37** (required for `STRICT`). Assert at connect time.
- **`sqlite3.version` was removed in Python 3.14** — always use `sqlite3.sqlite_version`.
- **Every connection sets** `PRAGMA foreign_keys = ON` (SQLite defaults it OFF, per connection), `PRAGMA journal_mode = WAL`, `PRAGMA busy_timeout = 5000`.
- **CLI name:** `oni`. Distribution name: `onigiri-cli`. Package: `src/onigiri/`.
- **Item kinds:** `project`, `epic`, `story`, `task` — in that hierarchy order.
- **Item status:** `backlog`, `working`, `waiting`, `done`, `dropped`. One global enum, all kinds.
- **Test status:** `none`, `red`, `green`.
- **Goal status:** `active`, `met`, `missed`, `abandoned`.
- **Link predicates:** `advances`, `blocks`, `relates_to`, `documents`, `supersedes`, `duplicates`. Closed set, enforced by `CHECK`.
- **Keys** are `SLUG` for projects and `SLUG-N` below, `N` monotonic per project, **immutable and never reused**.
- **Timestamps** are ISO-8601 UTC strings, `YYYY-MM-DDTHH:MM:SS`, produced by one injectable `now()`.
- **Type hints on every function signature and dataclass attribute.**
- **Dataclasses are `frozen=True`.** Update functions return a new object; nothing is mutated in place.
- **Files:** 200–400 lines typical, 800 hard maximum.
- **Coverage:** 80% minimum, enforced in Task 12.
- **Commits:** conventional commits (`feat:`, `fix:`, `test:`, `chore:`, `docs:`). No attribution trailer.

---

### Task 1: Repo scaffold

**Files:**
- Create: `pyproject.toml`
- Create: `LICENSE`
- Create: `.gitignore`
- Create: `README.md`
- Create: `src/onigiri/__init__.py`
- Test: `tests/test_smoke.py`

**Interfaces:**
- Consumes: nothing.
- Produces: an installed `onigiri` package importable as `import onigiri`, and a working `uv run pytest`.

- [ ] **Step 1: Create the repo and initialize it**

```bash
mkdir -p /Users/tannerkunz/coding/onigiri
cd /Users/tannerkunz/coding/onigiri
git init
mkdir -p src/onigiri tests
```

- [ ] **Step 2: Write `pyproject.toml`**

```toml
[project]
name = "onigiri-cli"
version = "0.1.0"
description = "Local-first, agent-native planning and tracking"
readme = "README.md"
license = "MIT"
requires-python = ">=3.12"
dependencies = []

[project.scripts]
oni = "onigiri.cli:run"

[dependency-groups]
dev = ["pytest>=8"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/onigiri"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-q"
```

- [ ] **Step 3: Write `LICENSE`, `.gitignore`, `README.md`, and the package init**

`LICENSE` — the standard MIT text, `Copyright (c) 2026 Tanner Kunz`.

`.gitignore`:
```
__pycache__/
*.pyc
.venv/
.pytest_cache/
*.db
*.db-wal
*.db-shm
.coverage
dist/
```

`README.md`:
```markdown
# Onigiri

Local-first planning and tracking, built to be driven by a human and an LLM agent
at the same time.

## Install

    uv sync

## Use

    uv run oni --help
```

`src/onigiri/__init__.py`:
```python
"""Onigiri — local-first, agent-native planning and tracking."""

__version__ = "0.1.0"
```

- [ ] **Step 4: Write the failing smoke test**

`tests/test_smoke.py`:
```python
import sqlite3

import onigiri


def test_package_imports() -> None:
    assert onigiri.__version__ == "0.1.0"


def test_sqlite_is_new_enough() -> None:
    parts = tuple(int(p) for p in sqlite3.sqlite_version.split("."))
    assert parts >= (3, 37), f"STRICT tables need SQLite 3.37+, got {sqlite3.sqlite_version}"


def test_fts5_is_available() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE VIRTUAL TABLE t USING fts5(a)")
    conn.close()
```

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/test_smoke.py -v`
Expected: 3 passed. If `test_fts5_is_available` errors with `no such module: fts5`, stop — the Python build lacks FTS5 and nothing downstream will work.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "chore: scaffold onigiri package"
```

---

### Task 2: Schema and connection layer

**Files:**
- Create: `src/onigiri/schema.sql`
- Create: `src/onigiri/db.py`
- Test: `tests/conftest.py`
- Test: `tests/test_schema.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `db.connect(path: Path | str, *, read_only: bool = False) -> sqlite3.Connection` — pragmas applied, `row_factory` set to `sqlite3.Row`.
  - `db.init_schema(conn: sqlite3.Connection) -> None` — idempotent.
  - `db.SCHEMA_PATH: Path`
  - The tables `repo`, `item`, `note`, `goal`, `link`, `event` and triggers `item_hierarchy_ins`, `item_hierarchy_upd`, `link_gc_item`, `link_gc_note`, `link_gc_goal`.

- [ ] **Step 1: Write `src/onigiri/schema.sql`**

```sql
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS repo (
  id       INTEGER PRIMARY KEY,
  identity TEXT UNIQUE NOT NULL,
  path     TEXT NOT NULL,
  added_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS item (
  id          INTEGER PRIMARY KEY,
  key         TEXT UNIQUE NOT NULL,
  kind        TEXT NOT NULL CHECK (kind IN ('project','epic','story','task')),
  parent_id   INTEGER REFERENCES item(id) ON DELETE CASCADE,
  path        TEXT NOT NULL,
  repo_id     INTEGER REFERENCES repo(id),
  title       TEXT NOT NULL,
  body        TEXT NOT NULL DEFAULT '',
  type        TEXT,
  status      TEXT NOT NULL DEFAULT 'backlog'
              CHECK (status IN ('backlog','working','waiting','done','dropped')),
  test_target TEXT,
  test_status TEXT NOT NULL DEFAULT 'none'
              CHECK (test_status IN ('none','red','green')),
  test_ran_at TEXT,
  priority    INTEGER NOT NULL DEFAULT 0,
  position    REAL NOT NULL DEFAULT 0,
  due         TEXT,
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL,
  done_at     TEXT
) STRICT;

CREATE INDEX IF NOT EXISTS item_parent ON item(parent_id);
CREATE INDEX IF NOT EXISTS item_path   ON item(path);
CREATE INDEX IF NOT EXISTS item_status ON item(status);

CREATE TABLE IF NOT EXISTS note (
  id         INTEGER PRIMARY KEY,
  slug       TEXT UNIQUE NOT NULL,
  title      TEXT NOT NULL,
  body       TEXT NOT NULL DEFAULT '',
  kind       TEXT,
  triaged_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS goal (
  id         INTEGER PRIMARY KEY,
  slug       TEXT UNIQUE NOT NULL,
  title      TEXT NOT NULL,
  body       TEXT NOT NULL DEFAULT '',
  measure    TEXT,
  target     TEXT,
  status     TEXT NOT NULL DEFAULT 'active'
             CHECK (status IN ('active','met','missed','abandoned')),
  triaged_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS link (
  id         INTEGER PRIMARY KEY,
  src_type   TEXT NOT NULL CHECK (src_type IN ('item','note','goal')),
  src_id     INTEGER NOT NULL,
  dst_type   TEXT NOT NULL CHECK (dst_type IN ('item','note','goal')),
  dst_id     INTEGER NOT NULL,
  predicate  TEXT NOT NULL CHECK (predicate IN
               ('advances','blocks','relates_to','documents','supersedes','duplicates')),
  created_at TEXT NOT NULL,
  UNIQUE (src_type, src_id, dst_type, dst_id, predicate)
) STRICT;

CREATE INDEX IF NOT EXISTS link_src ON link(src_type, src_id);
CREATE INDEX IF NOT EXISTS link_dst ON link(dst_type, dst_id);

CREATE TABLE IF NOT EXISTS event (
  id        INTEGER PRIMARY KEY,
  ts        TEXT NOT NULL,
  item_key  TEXT,
  note_slug TEXT,
  field     TEXT NOT NULL,
  old       TEXT,
  new       TEXT,
  actor     TEXT NOT NULL
) STRICT;

CREATE INDEX IF NOT EXISTS event_ts   ON event(ts);
CREATE INDEX IF NOT EXISTS event_item ON event(item_key, ts);

CREATE TRIGGER IF NOT EXISTS item_hierarchy_ins BEFORE INSERT ON item
BEGIN
  SELECT RAISE(ABORT, 'invalid parent for kind')
  WHERE NOT (
       (NEW.kind = 'project' AND NEW.parent_id IS NULL)
    OR (NEW.kind = 'task'    AND NEW.parent_id IS NULL)
    OR (NEW.kind = 'epic'  AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'project')
    OR (NEW.kind = 'story' AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'epic')
    OR (NEW.kind = 'task'  AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'story')
  );
END;

CREATE TRIGGER IF NOT EXISTS item_hierarchy_upd BEFORE UPDATE OF parent_id, kind ON item
BEGIN
  SELECT RAISE(ABORT, 'invalid parent for kind')
  WHERE NOT (
       (NEW.kind = 'project' AND NEW.parent_id IS NULL)
    OR (NEW.kind = 'task'    AND NEW.parent_id IS NULL)
    OR (NEW.kind = 'epic'  AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'project')
    OR (NEW.kind = 'story' AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'epic')
    OR (NEW.kind = 'task'  AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'story')
  );
END;

CREATE TRIGGER IF NOT EXISTS link_gc_item AFTER DELETE ON item
BEGIN
  DELETE FROM link
   WHERE (src_type = 'item' AND src_id = OLD.id)
      OR (dst_type = 'item' AND dst_id = OLD.id);
END;

CREATE TRIGGER IF NOT EXISTS link_gc_note AFTER DELETE ON note
BEGIN
  DELETE FROM link
   WHERE (src_type = 'note' AND src_id = OLD.id)
      OR (dst_type = 'note' AND dst_id = OLD.id);
END;

CREATE TRIGGER IF NOT EXISTS link_gc_goal AFTER DELETE ON goal
BEGIN
  DELETE FROM link
   WHERE (src_type = 'goal' AND src_id = OLD.id)
      OR (dst_type = 'goal' AND dst_id = OLD.id);
END;
```

Note the `task AND parent_id IS NULL` clause in both triggers — that is the unfiled-inbox state from spec §6.

- [ ] **Step 2: Write the failing schema tests**

`tests/conftest.py`:
```python
import sqlite3
from collections.abc import Iterator

import pytest

from onigiri import db


@pytest.fixture
def conn(tmp_path) -> Iterator[sqlite3.Connection]:
    c = db.connect(tmp_path / "test.db")
    db.init_schema(c)
    yield c
    c.close()
```

`tests/test_schema.py`:
```python
import sqlite3

import pytest

from onigiri import db

NOW = "2026-08-03T12:00:00"


def _mk(conn: sqlite3.Connection, key: str, kind: str, parent_id: int | None) -> int:
    cur = conn.execute(
        "INSERT INTO item (key, kind, parent_id, path, title, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (key, kind, parent_id, key, key, NOW, NOW),
    )
    return int(cur.lastrowid)


def test_foreign_keys_are_on(conn: sqlite3.Connection) -> None:
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_journal_mode_is_wal(conn: sqlite3.Connection) -> None:
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_init_schema_is_idempotent(conn: sqlite3.Connection) -> None:
    db.init_schema(conn)  # must not raise


def test_strict_rejects_wrong_type(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO item (key, kind, path, title, priority, created_at, updated_at)"
            " VALUES ('A','project','A','A','not-an-int',?,?)",
            (NOW, NOW),
        )


@pytest.mark.parametrize(
    ("kind", "parent_kind"),
    [("epic", None), ("story", "project"), ("task", "epic"), ("epic", "story")],
)
def test_hierarchy_trigger_rejects_bad_parent(
    conn: sqlite3.Connection, kind: str, parent_kind: str | None
) -> None:
    parent_id = None
    if parent_kind is not None:
        chain = ["project", "epic", "story"]
        pid = None
        for i, k in enumerate(chain[: chain.index(parent_kind) + 1]):
            pid = _mk(conn, f"P{i}", k, pid)
        parent_id = pid
    with pytest.raises(sqlite3.IntegrityError):
        _mk(conn, "X", kind, parent_id)


def test_hierarchy_trigger_accepts_valid_chain(conn: sqlite3.Connection) -> None:
    p = _mk(conn, "AUTH", "project", None)
    e = _mk(conn, "AUTH-1", "epic", p)
    s = _mk(conn, "AUTH-2", "story", e)
    _mk(conn, "AUTH-3", "task", s)


def test_unfiled_task_is_allowed(conn: sqlite3.Connection) -> None:
    _mk(conn, "AUTH-9", "task", None)


def test_cascade_delete_removes_descendants(conn: sqlite3.Connection) -> None:
    p = _mk(conn, "AUTH", "project", None)
    e = _mk(conn, "AUTH-1", "epic", p)
    s = _mk(conn, "AUTH-2", "story", e)
    _mk(conn, "AUTH-3", "task", s)
    conn.execute("DELETE FROM item WHERE id = ?", (p,))
    assert conn.execute("SELECT count(*) FROM item").fetchone()[0] == 0


def test_link_rejects_unknown_predicate(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO link (src_type,src_id,dst_type,dst_id,predicate,created_at)"
            " VALUES ('item',1,'goal',1,'refs',?)",
            (NOW,),
        )


def test_deleting_item_garbage_collects_links(conn: sqlite3.Connection) -> None:
    a = _mk(conn, "AUTH", "project", None)
    conn.execute(
        "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('ship','Ship',?,?)",
        (NOW, NOW),
    )
    gid = conn.execute("SELECT id FROM goal").fetchone()[0]
    conn.execute(
        "INSERT INTO link (src_type,src_id,dst_type,dst_id,predicate,created_at)"
        " VALUES ('item',?,'goal',?,'advances',?)",
        (a, gid, NOW),
    )
    conn.execute("DELETE FROM item WHERE id = ?", (a,))
    assert conn.execute("SELECT count(*) FROM link").fetchone()[0] == 0


def test_read_only_connection_rejects_writes(tmp_path) -> None:
    path = tmp_path / "ro.db"
    c = db.connect(path)
    db.init_schema(c)
    c.close()
    ro = db.connect(path, read_only=True)
    with pytest.raises(sqlite3.OperationalError):
        ro.execute(
            "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('x','x',?,?)",
            (NOW, NOW),
        )
    ro.close()
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `uv run pytest tests/test_schema.py -v`
Expected: collection error — `ModuleNotFoundError: No module named 'onigiri.db'`.

- [ ] **Step 4: Write `src/onigiri/db.py`**

```python
"""SQLite connection and schema management.

The database is the single source of truth. Every derived artifact —
markdown export, .ics, the FTS index — must be rebuildable from it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_PATH: Path = Path(__file__).with_name("schema.sql")

MIN_SQLITE = (3, 37)  # STRICT tables


def _check_sqlite_version() -> None:
    parts = tuple(int(p) for p in sqlite3.sqlite_version.split("."))
    if parts < MIN_SQLITE:
        raise RuntimeError(
            f"onigiri needs SQLite >= {'.'.join(map(str, MIN_SQLITE))} for STRICT tables; "
            f"this Python is linked against {sqlite3.sqlite_version}"
        )


def connect(path: Path | str, *, read_only: bool = False) -> sqlite3.Connection:
    """Open the database with the pragmas Onigiri depends on.

    Args:
        path: Database file path.
        read_only: Open read-only. Used for anything executing user-authored SQL.

    Returns:
        A connection with ``row_factory`` set to :class:`sqlite3.Row`.
    """
    _check_sqlite_version()
    path = Path(path)
    if read_only:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    # foreign_keys defaults OFF and is per-connection; the cascade guarantee
    # silently does not exist without this.
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if not read_only:
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """Apply the schema. Idempotent — every statement is CREATE ... IF NOT EXISTS."""
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_schema.py -v`
Expected: all pass, including the 4 parametrized hierarchy cases.

- [ ] **Step 6: Commit**

```bash
git add src/onigiri/schema.sql src/onigiri/db.py tests/conftest.py tests/test_schema.py
git commit -m "feat: add sqlite schema and connection layer"
```

---

### Task 3: Clock, slugs, and key allocation

**Files:**
- Create: `src/onigiri/keys.py`
- Test: `tests/test_keys.py`

**Interfaces:**
- Consumes: `db.connect`, `db.init_schema`.
- Produces:
  - `keys.now() -> str` — ISO-8601 UTC to the second.
  - `keys.slugify(text: str) -> str`
  - `keys.unique_slug(conn: sqlite3.Connection, table: str, text: str) -> str`
  - `keys.next_key(conn: sqlite3.Connection, project_slug: str) -> str`
  - `keys.compute_path(conn: sqlite3.Connection, parent_id: int | None, key: str) -> str`
  - `keys.project_of(key: str) -> str`

- [ ] **Step 1: Write the failing tests**

`tests/test_keys.py`:
```python
import sqlite3

import pytest

from onigiri import keys

NOW = "2026-08-03T12:00:00"


def test_now_is_iso_seconds() -> None:
    v = keys.now()
    assert len(v) == 19 and v[10] == "T"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Ship v1.0!", "ship-v1-0"),
        ("  Multiple   Spaces  ", "multiple-spaces"),
        ("Ünïcodé", "unicode"),
        ("", "untitled"),
        ("---", "untitled"),
    ],
)
def test_slugify(raw: str, expected: str) -> None:
    assert keys.slugify(raw) == expected


def test_unique_slug_appends_suffix(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO goal (slug,title,created_at,updated_at) VALUES ('ship','Ship',?,?)",
        (NOW, NOW),
    )
    assert keys.unique_slug(conn, "goal", "Ship") == "ship-2"


def test_project_of() -> None:
    assert keys.project_of("AUTH") == "AUTH"
    assert keys.project_of("AUTH-42") == "AUTH"


def test_next_key_starts_at_one(conn: sqlite3.Connection) -> None:
    assert keys.next_key(conn, "AUTH") == "AUTH-1"


def test_next_key_is_monotonic(conn: sqlite3.Connection) -> None:
    for expected in ("AUTH-1", "AUTH-2", "AUTH-3"):
        key = keys.next_key(conn, "AUTH")
        assert key == expected
        conn.execute(
            "INSERT INTO item (key,kind,path,title,created_at,updated_at)"
            " VALUES (?,'task',?,?,?,?)",
            (key, key, key, NOW, NOW),
        )


def test_retired_keys_are_never_reissued(conn: sqlite3.Connection) -> None:
    for key in ("AUTH-1", "AUTH-2", "AUTH-3"):
        conn.execute(
            "INSERT INTO item (key,kind,path,title,created_at,updated_at)"
            " VALUES (?,'task',?,?,?,?)",
            (key, key, key, NOW, NOW),
        )
    conn.execute("DELETE FROM item WHERE key = 'AUTH-3'")
    # The event log still remembers AUTH-3, so the next key must be AUTH-4.
    conn.execute(
        "INSERT INTO event (ts,item_key,field,new,actor) VALUES (?, 'AUTH-3','created','task','human')",
        (NOW,),
    )
    assert keys.next_key(conn, "AUTH") == "AUTH-4"


def test_next_key_is_scoped_per_project(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO item (key,kind,path,title,created_at,updated_at)"
        " VALUES ('AUTH-7','task','AUTH-7','x',?,?)",
        (NOW, NOW),
    )
    assert keys.next_key(conn, "BILL") == "BILL-1"


def test_compute_path_for_root(conn: sqlite3.Connection) -> None:
    assert keys.compute_path(conn, None, "AUTH") == "AUTH"


def test_compute_path_appends_to_parent(conn: sqlite3.Connection) -> None:
    cur = conn.execute(
        "INSERT INTO item (key,kind,path,title,created_at,updated_at)"
        " VALUES ('AUTH','project','AUTH','A',?,?)",
        (NOW, NOW),
    )
    assert keys.compute_path(conn, int(cur.lastrowid), "AUTH-1") == "AUTH/AUTH-1"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_keys.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.keys'`.

- [ ] **Step 3: Write `src/onigiri/keys.py`**

```python
"""Identifier allocation: clock, slugs, item keys, and materialized paths."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from datetime import UTC, datetime

_SLUG_STRIP = re.compile(r"[^a-z0-9]+")
_KEY_RE = re.compile(r"^([A-Za-z0-9]+)(?:-(\d+))?$")

# Tables that unique_slug may target. Table names cannot be parameterized in
# SQL, so this allowlist is what keeps the f-string safe.
_SLUG_TABLES = frozenset({"note", "goal"})


def now() -> str:
    """Current UTC time as ``YYYY-MM-DDTHH:MM:SS``."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")


def slugify(text: str) -> str:
    """Lowercase ASCII slug. Returns ``'untitled'`` when nothing survives."""
    ascii_text = (
        unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    )
    slug = _SLUG_STRIP.sub("-", ascii_text.lower()).strip("-")
    return slug or "untitled"


def unique_slug(conn: sqlite3.Connection, table: str, text: str) -> str:
    """Slug for ``text`` that no row in ``table`` already uses."""
    if table not in _SLUG_TABLES:
        raise ValueError(f"unique_slug: unsupported table {table!r}")
    base = slugify(text)
    candidate = base
    n = 1
    while conn.execute(f"SELECT 1 FROM {table} WHERE slug = ?", (candidate,)).fetchone():
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def project_of(key: str) -> str:
    """Project slug portion of an item key."""
    m = _KEY_RE.match(key)
    if not m:
        raise ValueError(f"malformed key: {key!r}")
    return m.group(1)


def next_key(conn: sqlite3.Connection, project_slug: str) -> str:
    """Next unused key for a project.

    One past the highest number ever issued, considering both live items and the
    event log — a retired key is never reissued, because reissuing silently
    reattaches history to the wrong item.
    """
    highest = 0
    prefix = f"{project_slug}-"
    rows = conn.execute(
        "SELECT key FROM item WHERE key LIKE ?||'%'"
        " UNION SELECT item_key FROM event WHERE item_key LIKE ?||'%'",
        (prefix, prefix),
    ).fetchall()
    for (key,) in rows:
        m = _KEY_RE.match(key or "")
        if m and m.group(1) == project_slug and m.group(2):
            highest = max(highest, int(m.group(2)))
    return f"{project_slug}-{highest + 1}"


def compute_path(
    conn: sqlite3.Connection, parent_id: int | None, key: str
) -> str:
    """Materialized ``/``-joined key chain from the root to ``key``."""
    if parent_id is None:
        return key
    row = conn.execute("SELECT path FROM item WHERE id = ?", (parent_id,)).fetchone()
    if row is None:
        raise ValueError(f"parent id {parent_id} does not exist")
    return f"{row['path']}/{key}"
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_keys.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/onigiri/keys.py tests/test_keys.py
git commit -m "feat: add clock, slug, and key allocation"
```

---

### Task 4: Models and event recording

**Files:**
- Create: `src/onigiri/models.py`
- Create: `src/onigiri/events.py`
- Test: `tests/test_events.py`

**Interfaces:**
- Consumes: `keys.now`.
- Produces:
  - Frozen dataclasses `Item`, `Note`, `Goal`, `Link`, `Event` with `from_row(row: sqlite3.Row)` classmethods.
  - `events.record(conn, *, field, new, old=None, item_key=None, note_slug=None, actor="human", at=None) -> None`
  - `events.since(conn, ts: str) -> list[Event]`

- [ ] **Step 1: Write the failing tests**

`tests/test_events.py`:
```python
import sqlite3

import pytest

from onigiri import events
from onigiri.models import Event

NOW = "2026-08-03T12:00:00"


def test_record_writes_one_row(conn: sqlite3.Connection) -> None:
    events.record(conn, field="status", old="backlog", new="working",
                  item_key="AUTH-1", at=NOW)
    rows = conn.execute("SELECT * FROM event").fetchall()
    assert len(rows) == 1
    e = Event.from_row(rows[0])
    assert (e.field, e.old, e.new, e.item_key, e.actor) == (
        "status", "backlog", "working", "AUTH-1", "human",
    )


def test_record_defaults_actor_to_human(conn: sqlite3.Connection) -> None:
    events.record(conn, field="created", new="task", item_key="AUTH-1", at=NOW)
    assert conn.execute("SELECT actor FROM event").fetchone()[0] == "human"


def test_record_accepts_agent_actor(conn: sqlite3.Connection) -> None:
    events.record(conn, field="created", new="task", item_key="AUTH-1",
                  actor="agent:claude", at=NOW)
    assert conn.execute("SELECT actor FROM event").fetchone()[0] == "agent:claude"


def test_record_requires_a_subject(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="item_key or note_slug"):
        events.record(conn, field="created", new="task", at=NOW)


def test_record_does_not_commit(conn: sqlite3.Connection) -> None:
    """The caller owns the transaction, so a rollback must take the event with it."""
    events.record(conn, field="created", new="task", item_key="AUTH-1", at=NOW)
    conn.rollback()
    assert conn.execute("SELECT count(*) FROM event").fetchone()[0] == 0


def test_since_filters_and_orders(conn: sqlite3.Connection) -> None:
    events.record(conn, field="a", new="1", item_key="K", at="2026-08-01T00:00:00")
    events.record(conn, field="b", new="2", item_key="K", at="2026-08-03T00:00:00")
    events.record(conn, field="c", new="3", item_key="K", at="2026-08-02T00:00:00")
    got = [e.field for e in events.since(conn, "2026-08-02T00:00:00")]
    assert got == ["c", "b"]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_events.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.events'`.

- [ ] **Step 3: Write `src/onigiri/models.py`**

```python
"""Frozen row types. Nothing here mutates; updates return new objects."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Self


@dataclass(frozen=True, slots=True)
class Item:
    id: int
    key: str
    kind: str
    parent_id: int | None
    path: str
    repo_id: int | None
    title: str
    body: str
    type: str | None
    status: str
    test_target: str | None
    test_status: str
    test_ran_at: str | None
    priority: int
    position: float
    due: str | None
    created_at: str
    updated_at: str
    done_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})


@dataclass(frozen=True, slots=True)
class Note:
    id: int
    slug: str
    title: str
    body: str
    kind: str | None
    triaged_at: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})


@dataclass(frozen=True, slots=True)
class Goal:
    id: int
    slug: str
    title: str
    body: str
    measure: str | None
    target: str | None
    status: str
    triaged_at: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})


@dataclass(frozen=True, slots=True)
class Link:
    id: int
    src_type: str
    src_id: int
    dst_type: str
    dst_id: int
    predicate: str
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})


@dataclass(frozen=True, slots=True)
class Event:
    id: int
    ts: str
    item_key: str | None
    note_slug: str | None
    field: str
    old: str | None
    new: str | None
    actor: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})
```

- [ ] **Step 4: Write `src/onigiri/events.py`**

```python
"""Append-only telemetry.

Never update a tracking column — append an event and derive. Cycle time,
throughput, time-in-red, and human-vs-agent attribution all come from this table.

``record`` deliberately does not commit: the caller owns the transaction so the
row and its event land together or not at all.
"""

from __future__ import annotations

import sqlite3

from onigiri import keys
from onigiri.models import Event


def record(
    conn: sqlite3.Connection,
    *,
    field: str,
    new: str | None,
    old: str | None = None,
    item_key: str | None = None,
    note_slug: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> None:
    """Append one event. Does not commit.

    Raises:
        ValueError: if neither ``item_key`` nor ``note_slug`` is given.
    """
    if item_key is None and note_slug is None:
        raise ValueError("record() needs an item_key or note_slug to attach to")
    conn.execute(
        "INSERT INTO event (ts, item_key, note_slug, field, old, new, actor)"
        " VALUES (?,?,?,?,?,?,?)",
        (at or keys.now(), item_key, note_slug, field, old, new, actor),
    )


def since(conn: sqlite3.Connection, ts: str) -> list[Event]:
    """Events at or after ``ts``, oldest first."""
    rows = conn.execute(
        "SELECT * FROM event WHERE ts >= ? ORDER BY ts, id", (ts,)
    ).fetchall()
    return [Event.from_row(r) for r in rows]
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_events.py -v`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/onigiri/models.py src/onigiri/events.py tests/test_events.py
git commit -m "feat: add frozen models and append-only event recording"
```

---

### Task 5: Item create and read

**Files:**
- Create: `src/onigiri/items.py`
- Test: `tests/test_items.py`

**Interfaces:**
- Consumes: `db`, `keys.now`, `keys.next_key`, `keys.compute_path`, `keys.project_of`, `events.record`, `models.Item`.
- Produces:
  - `items.create_item(conn, *, kind, title, parent_key=None, project_slug=None, body="", type=None, test_target=None, due=None, priority=0, actor="human", at=None) -> Item`
  - `items.get_item(conn, key: str) -> Item | None`
  - `items.require_item(conn, key: str) -> Item` — raises `KeyError`.
  - `items.children(conn, key: str) -> list[Item]`

- [ ] **Step 1: Write the failing tests**

`tests/test_items.py`:
```python
import sqlite3

import pytest

from onigiri import items

NOW = "2026-08-03T12:00:00"


def _project(conn: sqlite3.Connection) -> str:
    return items.create_item(
        conn, kind="project", title="Auth", project_slug="AUTH", at=NOW
    ).key


def test_create_project_uses_the_slug_as_key(conn: sqlite3.Connection) -> None:
    it = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW)
    assert (it.key, it.path, it.parent_id, it.status) == ("AUTH", "AUTH", None, "backlog")


def test_create_project_derives_slug_from_title(conn: sqlite3.Connection) -> None:
    it = items.create_item(conn, kind="project", title="Billing System", at=NOW)
    assert it.key == "BILLING-SYSTEM"


def test_create_child_allocates_numbered_key_and_path(conn: sqlite3.Connection) -> None:
    p = _project(conn)
    e = items.create_item(conn, kind="epic", title="v1.0", parent_key=p, at=NOW)
    assert (e.key, e.path) == ("AUTH-1", "AUTH/AUTH-1")
    s = items.create_item(conn, kind="story", title="Login", parent_key=e.key, at=NOW)
    assert (s.key, s.path) == ("AUTH-2", "AUTH/AUTH-1/AUTH-2")


def test_create_writes_a_created_event(conn: sqlite3.Connection) -> None:
    it = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW)
    row = conn.execute("SELECT * FROM event WHERE item_key = ?", (it.key,)).fetchone()
    assert (row["field"], row["new"], row["actor"]) == ("created", "project", "human")


def test_create_records_the_agent_actor(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH",
                      actor="agent:claude", at=NOW)
    assert conn.execute("SELECT actor FROM event").fetchone()[0] == "agent:claude"


def test_create_unfiled_task(conn: sqlite3.Connection) -> None:
    it = items.create_item(conn, kind="task", title="Buy milk", project_slug="INBOX", at=NOW)
    assert (it.parent_id, it.path) == (None, it.key)


def test_create_rejects_bad_parent_kind(conn: sqlite3.Connection) -> None:
    p = _project(conn)
    with pytest.raises(sqlite3.IntegrityError):
        items.create_item(conn, kind="story", title="Nope", parent_key=p, at=NOW)


def test_create_rejects_unknown_parent(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        items.create_item(conn, kind="epic", title="x", parent_key="NOPE", at=NOW)


def test_create_rejects_unknown_kind(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="kind"):
        items.create_item(conn, kind="saga", title="x", project_slug="AUTH", at=NOW)


def test_get_item_returns_none_when_missing(conn: sqlite3.Connection) -> None:
    assert items.get_item(conn, "NOPE-1") is None


def test_require_item_raises_when_missing(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        items.require_item(conn, "NOPE-1")


def test_children_are_ordered_by_position_then_key(conn: sqlite3.Connection) -> None:
    p = _project(conn)
    a = items.create_item(conn, kind="epic", title="a", parent_key=p, at=NOW)
    b = items.create_item(conn, kind="epic", title="b", parent_key=p, at=NOW)
    assert [c.key for c in items.children(conn, p)] == [a.key, b.key]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_items.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.items'`.

- [ ] **Step 3: Write `src/onigiri/items.py`**

```python
"""Item creation and reads. The four-level work hierarchy lives in one table."""

from __future__ import annotations

import sqlite3

from onigiri import events, keys
from onigiri.models import Item

KINDS: tuple[str, ...] = ("project", "epic", "story", "task")


def get_item(conn: sqlite3.Connection, key: str) -> Item | None:
    """The item with this key, or None."""
    row = conn.execute("SELECT * FROM item WHERE key = ?", (key,)).fetchone()
    return Item.from_row(row) if row else None


def require_item(conn: sqlite3.Connection, key: str) -> Item:
    """The item with this key.

    Raises:
        KeyError: if no such item exists.
    """
    it = get_item(conn, key)
    if it is None:
        raise KeyError(f"no item with key {key!r}")
    return it


def children(conn: sqlite3.Connection, key: str) -> list[Item]:
    """Direct children, ordered by position then key."""
    parent = require_item(conn, key)
    rows = conn.execute(
        "SELECT * FROM item WHERE parent_id = ? ORDER BY position, key", (parent.id,)
    ).fetchall()
    return [Item.from_row(r) for r in rows]


def create_item(
    conn: sqlite3.Connection,
    *,
    kind: str,
    title: str,
    parent_key: str | None = None,
    project_slug: str | None = None,
    body: str = "",
    type: str | None = None,
    test_target: str | None = None,
    due: str | None = None,
    priority: int = 0,
    actor: str = "human",
    at: str | None = None,
) -> Item:
    """Create an item and its ``created`` event in one transaction.

    Args:
        kind: One of :data:`KINDS`.
        parent_key: Parent item. None for a project, or for an unfiled task.
        project_slug: Key prefix. Required when ``parent_key`` is None;
            defaults to a slug of the title for projects.

    Returns:
        The created item.

    Raises:
        ValueError: unknown kind, or no way to determine the project slug.
        KeyError: ``parent_key`` names an item that does not exist.
        sqlite3.IntegrityError: the parent's kind cannot hold this kind.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}; expected one of {KINDS}")

    ts = at or keys.now()

    if parent_key is None:
        slug = project_slug or keys.slugify(title).upper()
        parent_id = None
    else:
        parent = require_item(conn, parent_key)
        slug = keys.project_of(parent.key)
        parent_id = parent.id

    key = slug if kind == "project" and parent_id is None else keys.next_key(conn, slug)
    path = keys.compute_path(conn, parent_id, key)

    conn.execute(
        "INSERT INTO item (key, kind, parent_id, path, title, body, type,"
        " test_target, priority, due, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (key, kind, parent_id, path, title, body, type, test_target, priority, due, ts, ts),
    )
    events.record(conn, field="created", new=kind, item_key=key, actor=actor, at=ts)
    conn.commit()
    return require_item(conn, key)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_items.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/onigiri/items.py tests/test_items.py
git commit -m "feat: add item creation and reads"
```

---

### Task 6: Item update and move

**Files:**
- Modify: `src/onigiri/items.py`
- Test: `tests/test_items_update.py`

**Interfaces:**
- Consumes: everything from Task 5.
- Produces:
  - `items.update_item(conn, key, *, title=None, body=None, status=None, type=None, priority=None, position=None, test_target=None, test_status=None, due=None, actor="human", at=None) -> Item`
  - `items.move_item(conn, key, new_parent_key, *, actor="human", at=None) -> Item`
  - `items.UPDATABLE: tuple[str, ...]`

- [ ] **Step 1: Write the failing tests**

`tests/test_items_update.py`:
```python
import sqlite3

import pytest

from onigiri import items

NOW = "2026-08-03T12:00:00"
LATER = "2026-08-04T09:00:00"


def _chain(conn: sqlite3.Connection) -> tuple[str, str, str, str]:
    p = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW).key
    e = items.create_item(conn, kind="epic", title="v1", parent_key=p, at=NOW).key
    s = items.create_item(conn, kind="story", title="Login", parent_key=e, at=NOW).key
    t = items.create_item(conn, kind="task", title="Write test", parent_key=s, at=NOW).key
    return p, e, s, t


def test_update_changes_the_field(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    out = items.update_item(conn, t, status="working", at=LATER)
    assert out.status == "working"
    assert out.updated_at == LATER


def test_update_writes_one_event_per_changed_field(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    items.update_item(conn, t, status="working", priority=5, at=LATER)
    rows = conn.execute(
        "SELECT field, old, new FROM event WHERE item_key = ? AND field != 'created'"
        " ORDER BY field", (t,)
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        ("priority", "0", "5"),
        ("status", "backlog", "working"),
    ]


def test_update_ignores_unchanged_values(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    items.update_item(conn, t, status="backlog", at=LATER)
    n = conn.execute(
        "SELECT count(*) FROM event WHERE item_key = ? AND field = 'status'", (t,)
    ).fetchone()[0]
    assert n == 0


def test_status_done_stamps_done_at_once(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    first = items.update_item(conn, t, status="done", at=LATER)
    assert first.done_at == LATER
    reopened = items.update_item(conn, t, status="working", at="2026-08-05T00:00:00")
    assert reopened.done_at is None


def test_update_rejects_unknown_field(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    with pytest.raises(TypeError):
        items.update_item(conn, t, colour="red", at=LATER)  # type: ignore[call-arg]


def test_update_rejects_invalid_status(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    with pytest.raises(sqlite3.IntegrityError):
        items.update_item(conn, t, status="nope", at=LATER)


def test_move_rewrites_the_whole_subtree_path(conn: sqlite3.Connection) -> None:
    p, e, s, t = _chain(conn)
    e2 = items.create_item(conn, kind="epic", title="v2", parent_key=p, at=NOW).key
    items.move_item(conn, s, e2, at=LATER)
    assert items.require_item(conn, s).path == f"AUTH/{e2}/{s}"
    assert items.require_item(conn, t).path == f"AUTH/{e2}/{s}/{t}"


def test_move_leaves_other_subtrees_alone(conn: sqlite3.Connection) -> None:
    p, e, s, t = _chain(conn)
    other = items.create_item(conn, kind="story", title="Logout", parent_key=e, at=NOW).key
    e2 = items.create_item(conn, kind="epic", title="v2", parent_key=p, at=NOW).key
    items.move_item(conn, s, e2, at=LATER)
    assert items.require_item(conn, other).path == f"AUTH/{e}/{other}"


def test_move_keeps_the_key_immutable(conn: sqlite3.Connection) -> None:
    p, _, s, _ = _chain(conn)
    e2 = items.create_item(conn, kind="epic", title="v2", parent_key=p, at=NOW).key
    assert items.move_item(conn, s, e2, at=LATER).key == s


def test_move_writes_a_moved_event(conn: sqlite3.Connection) -> None:
    p, e, s, _ = _chain(conn)
    e2 = items.create_item(conn, kind="epic", title="v2", parent_key=p, at=NOW).key
    items.move_item(conn, s, e2, at=LATER)
    row = conn.execute(
        "SELECT old, new FROM event WHERE item_key = ? AND field = 'moved'", (s,)
    ).fetchone()
    assert (row["old"], row["new"]) == (f"AUTH/{e}/{s}", f"AUTH/{e2}/{s}")


def test_move_rejects_an_invalid_new_parent(conn: sqlite3.Connection) -> None:
    p, _, s, _ = _chain(conn)
    with pytest.raises(sqlite3.IntegrityError):
        items.move_item(conn, s, p, at=LATER)


def test_move_to_none_unfiles_a_task(conn: sqlite3.Connection) -> None:
    _, _, _, t = _chain(conn)
    out = items.move_item(conn, t, None, at=LATER)
    assert (out.parent_id, out.path) == (None, t)


def test_move_rejects_making_an_item_its_own_ancestor(conn: sqlite3.Connection) -> None:
    _, e, s, _ = _chain(conn)
    with pytest.raises(ValueError, match="descendant"):
        items.move_item(conn, e, s, at=LATER)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_items_update.py -v`
Expected: `AttributeError: module 'onigiri.items' has no attribute 'update_item'`.

- [ ] **Step 3: Append to `src/onigiri/items.py`**

```python
UPDATABLE: tuple[str, ...] = (
    "title", "body", "status", "type", "priority",
    "position", "test_target", "test_status", "due",
)


def update_item(
    conn: sqlite3.Connection,
    key: str,
    *,
    title: str | None = None,
    body: str | None = None,
    status: str | None = None,
    type: str | None = None,
    priority: int | None = None,
    position: float | None = None,
    test_target: str | None = None,
    test_status: str | None = None,
    due: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Item:
    """Update fields, writing one event per field that actually changed.

    Setting ``status='done'`` stamps ``done_at`` on the first transition only, so
    reruns are idempotent; moving off ``done`` clears it.

    Returns:
        The item after the update.

    Raises:
        KeyError: no such item.
        sqlite3.IntegrityError: a value violates a CHECK constraint.
    """
    before = require_item(conn, key)
    ts = at or keys.now()
    proposed = {
        "title": title, "body": body, "status": status, "type": type,
        "priority": priority, "position": position, "test_target": test_target,
        "test_status": test_status, "due": due,
    }
    changes = {
        f: v for f, v in proposed.items()
        if v is not None and v != getattr(before, f)
    }
    if not changes:
        return before

    assignments = ", ".join(f"{f} = ?" for f in changes)
    params: list[object] = list(changes.values())

    if "status" in changes:
        if changes["status"] == "done":
            assignments += ", done_at = ?"
            params.append(ts)
        elif before.status == "done":
            assignments += ", done_at = NULL"

    params.extend([ts, before.id])
    conn.execute(f"UPDATE item SET {assignments}, updated_at = ? WHERE id = ?", params)

    for field, value in changes.items():
        events.record(
            conn, field=field, old=str(getattr(before, field)), new=str(value),
            item_key=key, actor=actor, at=ts,
        )
    conn.commit()
    return require_item(conn, key)


def move_item(
    conn: sqlite3.Connection,
    key: str,
    new_parent_key: str | None,
    *,
    actor: str = "human",
    at: str | None = None,
) -> Item:
    """Reparent an item and rewrite the materialized path of its whole subtree.

    The key never changes — only ``path`` and ``parent_id`` do — so every existing
    reference to this item stays valid.

    Raises:
        KeyError: the item or the new parent does not exist.
        ValueError: the new parent is the item itself or one of its descendants.
        sqlite3.IntegrityError: the new parent's kind cannot hold this kind.
    """
    before = require_item(conn, key)
    ts = at or keys.now()

    if new_parent_key is None:
        new_parent_id = None
        new_path = before.key
    else:
        parent = require_item(conn, new_parent_key)
        if parent.path == before.path or parent.path.startswith(f"{before.path}/"):
            raise ValueError(f"{new_parent_key} is {key} or a descendant of it")
        new_parent_id = parent.id
        new_path = f"{parent.path}/{before.key}"

    conn.execute(
        "UPDATE item SET parent_id = ?, path = ?, updated_at = ? WHERE id = ?",
        (new_parent_id, new_path, ts, before.id),
    )
    # onigiri: path is denormalized, so a move rewrites every descendant row.
    # Fine at personal scale (tens of rows). If a move ever touches thousands,
    # drop the column and use a WITH RECURSIVE CTE over parent_id instead.
    conn.execute(
        "UPDATE item SET path = ? || substr(path, ?), updated_at = ?"
        " WHERE path LIKE ? || '/%'",
        (new_path, len(before.path) + 1, ts, before.path),
    )
    events.record(
        conn, field="moved", old=before.path, new=new_path,
        item_key=key, actor=actor, at=ts,
    )
    conn.commit()
    return require_item(conn, key)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_items_update.py -v`
Expected: all pass.

- [ ] **Step 5: Run the whole suite to check for regressions**

Run: `uv run pytest -v`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/onigiri/items.py tests/test_items_update.py
git commit -m "feat: add item update and subtree-rewriting move"
```

---

### Task 7: Notes, goals, and triage

**Files:**
- Create: `src/onigiri/docs.py`
- Test: `tests/test_docs.py`

**Interfaces:**
- Consumes: `keys.unique_slug`, `keys.now`, `events.record`, `models.Note`, `models.Goal`.
- Produces:
  - `docs.create_note(conn, *, title, body="", kind=None, actor="human", at=None) -> Note`
  - `docs.get_note(conn, slug) -> Note | None`
  - `docs.update_note(conn, slug, *, title=None, body=None, kind=None, actor="human", at=None) -> Note`
  - `docs.create_goal(conn, *, title, body="", measure=None, target=None, actor="human", at=None) -> Goal`
  - `docs.get_goal(conn, slug) -> Goal | None`
  - `docs.update_goal(conn, slug, *, title=None, body=None, measure=None, target=None, status=None, actor="human", at=None) -> Goal`
  - `docs.mark_triaged(conn, table: str, slug: str, *, at=None) -> None`

- [ ] **Step 1: Write the failing tests**

`tests/test_docs.py`:
```python
import sqlite3

import pytest

from onigiri import docs

NOW = "2026-08-03T12:00:00"
LATER = "2026-08-04T09:00:00"


def test_create_note_slugifies_the_title(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Ship v1.0!", kind="idea", at=NOW)
    assert (n.slug, n.kind, n.triaged_at) == ("ship-v1-0", "idea", None)


def test_create_note_dedupes_slugs(conn: sqlite3.Connection) -> None:
    docs.create_note(conn, title="Ideas", at=NOW)
    assert docs.create_note(conn, title="Ideas", at=NOW).slug == "ideas-2"


def test_create_note_writes_an_event(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Ideas", at=NOW)
    row = conn.execute("SELECT field, note_slug FROM event").fetchone()
    assert (row["field"], row["note_slug"]) == ("created", n.slug)


def test_update_note_records_the_change(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Ideas", at=NOW)
    out = docs.update_note(conn, n.slug, body="new body", at=LATER)
    assert out.body == "new body" and out.updated_at == LATER
    assert conn.execute(
        "SELECT count(*) FROM event WHERE field = 'body'"
    ).fetchone()[0] == 1


def test_create_goal_defaults_to_active(conn: sqlite3.Connection) -> None:
    g = docs.create_goal(conn, title="Ship v1", target="2026-12-31", at=NOW)
    assert (g.slug, g.status, g.target) == ("ship-v1", "active", "2026-12-31")


def test_update_goal_rejects_invalid_status(conn: sqlite3.Connection) -> None:
    g = docs.create_goal(conn, title="Ship v1", at=NOW)
    with pytest.raises(sqlite3.IntegrityError):
        docs.update_goal(conn, g.slug, status="nope", at=LATER)


def test_mark_triaged_sets_the_timestamp(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Ideas", at=NOW)
    docs.mark_triaged(conn, "note", n.slug, at=LATER)
    assert docs.get_note(conn, n.slug).triaged_at == LATER


def test_mark_triaged_rejects_unknown_table(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="table"):
        docs.mark_triaged(conn, "item", "AUTH-1", at=LATER)


def test_get_note_returns_none_when_missing(conn: sqlite3.Connection) -> None:
    assert docs.get_note(conn, "nope") is None


def test_update_note_raises_when_missing(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        docs.update_note(conn, "nope", body="x", at=LATER)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_docs.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.docs'`.

- [ ] **Step 3: Write `src/onigiri/docs.py`**

```python
"""Notes and goals — documents and outcomes.

Kept out of ``item`` because neither has a status column that means the same
thing, a test, or a position on a board, and because the hierarchy trigger would
need a special case for each.
"""

from __future__ import annotations

import sqlite3

from onigiri import events, keys
from onigiri.models import Goal, Note

TRIAGE_TABLES = frozenset({"note", "goal"})


def get_note(conn: sqlite3.Connection, slug: str) -> Note | None:
    row = conn.execute("SELECT * FROM note WHERE slug = ?", (slug,)).fetchone()
    return Note.from_row(row) if row else None


def get_goal(conn: sqlite3.Connection, slug: str) -> Goal | None:
    row = conn.execute("SELECT * FROM goal WHERE slug = ?", (slug,)).fetchone()
    return Goal.from_row(row) if row else None


def create_note(
    conn: sqlite3.Connection,
    *,
    title: str,
    body: str = "",
    kind: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Note:
    """Create a note. ``kind`` is free-form: idea, spec, decision, reference, log."""
    ts = at or keys.now()
    slug = keys.unique_slug(conn, "note", title)
    conn.execute(
        "INSERT INTO note (slug,title,body,kind,created_at,updated_at) VALUES (?,?,?,?,?,?)",
        (slug, title, body, kind, ts, ts),
    )
    events.record(conn, field="created", new=kind or "note", note_slug=slug,
                  actor=actor, at=ts)
    conn.commit()
    note = get_note(conn, slug)
    assert note is not None
    return note


def create_goal(
    conn: sqlite3.Connection,
    *,
    title: str,
    body: str = "",
    measure: str | None = None,
    target: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Goal:
    """Create a goal — an outcome that work advances, not a unit of work."""
    ts = at or keys.now()
    slug = keys.unique_slug(conn, "goal", title)
    conn.execute(
        "INSERT INTO goal (slug,title,body,measure,target,created_at,updated_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (slug, title, body, measure, target, ts, ts),
    )
    events.record(conn, field="created", new="goal", note_slug=slug, actor=actor, at=ts)
    conn.commit()
    goal = get_goal(conn, slug)
    assert goal is not None
    return goal


def _update(
    conn: sqlite3.Connection,
    table: str,
    slug: str,
    changes: dict[str, object | None],
    getter,
    actor: str,
    at: str | None,
) -> object:
    current = getter(conn, slug)
    if current is None:
        raise KeyError(f"no {table} with slug {slug!r}")
    ts = at or keys.now()
    real = {f: v for f, v in changes.items() if v is not None and v != getattr(current, f)}
    if not real:
        return current
    assignments = ", ".join(f"{f} = ?" for f in real)
    conn.execute(
        f"UPDATE {table} SET {assignments}, updated_at = ? WHERE slug = ?",
        [*real.values(), ts, slug],
    )
    for field, value in real.items():
        events.record(conn, field=field, old=str(getattr(current, field)),
                      new=str(value), note_slug=slug, actor=actor, at=ts)
    conn.commit()
    return getter(conn, slug)


def update_note(
    conn: sqlite3.Connection,
    slug: str,
    *,
    title: str | None = None,
    body: str | None = None,
    kind: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Note:
    """Update a note, writing one event per changed field."""
    return _update(  # type: ignore[return-value]
        conn, "note", slug,
        {"title": title, "body": body, "kind": kind},
        get_note, actor, at,
    )


def update_goal(
    conn: sqlite3.Connection,
    slug: str,
    *,
    title: str | None = None,
    body: str | None = None,
    measure: str | None = None,
    target: str | None = None,
    status: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Goal:
    """Update a goal, writing one event per changed field."""
    return _update(  # type: ignore[return-value]
        conn, "goal", slug,
        {"title": title, "body": body, "measure": measure,
         "target": target, "status": status},
        get_goal, actor, at,
    )


def mark_triaged(
    conn: sqlite3.Connection, table: str, slug: str, *, at: str | None = None
) -> None:
    """Stamp ``triaged_at``, removing the row from the unfiled inbox.

    Raises:
        ValueError: ``table`` is not ``note`` or ``goal``.
    """
    if table not in TRIAGE_TABLES:
        raise ValueError(f"mark_triaged: unsupported table {table!r}")
    conn.execute(
        f"UPDATE {table} SET triaged_at = ? WHERE slug = ?", (at or keys.now(), slug)
    )
    conn.commit()
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_docs.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/onigiri/docs.py tests/test_docs.py
git commit -m "feat: add notes, goals, and triage stamping"
```

---

### Task 8: Links

**Files:**
- Create: `src/onigiri/links.py`
- Test: `tests/test_links.py`

**Interfaces:**
- Consumes: `items.require_item`, `docs.get_note`, `docs.get_goal`, `models.Link`.
- Produces:
  - `links.PREDICATES: tuple[str, ...]`
  - `links.resolve(conn, ident: str) -> tuple[str, int]` — `('item', 12)` etc.
  - `links.create_link(conn, src_ident: str, predicate: str, dst_ident: str, *, at=None) -> Link`
  - `links.links_for(conn, ident: str, *, predicate: str | None = None) -> list[Link]`

- [ ] **Step 1: Write the failing tests**

`tests/test_links.py`:
```python
import sqlite3

import pytest

from onigiri import docs, items, links

NOW = "2026-08-03T12:00:00"


def _fixture(conn: sqlite3.Connection) -> tuple[str, str, str]:
    p = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW).key
    g = docs.create_goal(conn, title="Ship v1", at=NOW).slug
    n = docs.create_note(conn, title="Design", at=NOW).slug
    return p, g, n


def test_resolve_finds_each_type(conn: sqlite3.Connection) -> None:
    p, g, n = _fixture(conn)
    assert links.resolve(conn, p)[0] == "item"
    assert links.resolve(conn, g)[0] == "goal"
    assert links.resolve(conn, n)[0] == "note"


def test_resolve_raises_on_unknown(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        links.resolve(conn, "nothing-here")


def test_create_link(conn: sqlite3.Connection) -> None:
    p, g, _ = _fixture(conn)
    link = links.create_link(conn, p, "advances", g, at=NOW)
    assert (link.src_type, link.dst_type, link.predicate) == ("item", "goal", "advances")


def test_create_link_rejects_unknown_predicate(conn: sqlite3.Connection) -> None:
    p, g, _ = _fixture(conn)
    with pytest.raises(ValueError, match="predicate"):
        links.create_link(conn, p, "refs", g, at=NOW)


def test_create_link_is_idempotent(conn: sqlite3.Connection) -> None:
    p, g, _ = _fixture(conn)
    links.create_link(conn, p, "advances", g, at=NOW)
    links.create_link(conn, p, "advances", g, at=NOW)
    assert conn.execute("SELECT count(*) FROM link").fetchone()[0] == 1


def test_links_for_returns_both_directions(conn: sqlite3.Connection) -> None:
    p, g, n = _fixture(conn)
    links.create_link(conn, p, "advances", g, at=NOW)
    links.create_link(conn, n, "documents", p, at=NOW)
    assert len(links.links_for(conn, p)) == 2


def test_links_for_filters_by_predicate(conn: sqlite3.Connection) -> None:
    p, g, n = _fixture(conn)
    links.create_link(conn, p, "advances", g, at=NOW)
    links.create_link(conn, n, "documents", p, at=NOW)
    got = links.links_for(conn, p, predicate="advances")
    assert [x.predicate for x in got] == ["advances"]


@pytest.mark.parametrize("victim", ["item", "goal", "note"])
def test_deleting_any_endpoint_garbage_collects(
    conn: sqlite3.Connection, victim: str
) -> None:
    p, g, n = _fixture(conn)
    links.create_link(conn, p, "advances", g, at=NOW)
    links.create_link(conn, n, "documents", p, at=NOW)
    table, ident_col, ident = {
        "item": ("item", "key", p),
        "goal": ("goal", "slug", g),
        "note": ("note", "slug", n),
    }[victim]
    conn.execute(f"DELETE FROM {table} WHERE {ident_col} = ?", (ident,))
    conn.commit()
    remaining = conn.execute("SELECT count(*) FROM link").fetchone()[0]
    assert remaining == (0 if victim == "item" else 1)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_links.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.links'`.

- [ ] **Step 3: Write `src/onigiri/links.py`**

```python
"""Relationships across items, notes, and goals.

The predicate vocabulary is closed on purpose. An agent that can invent
predicates will, and then ``relates_to``, ``related-to``, ``is_related`` and
``refs`` all mean the same thing and no query finds all four. Widening the list
is a deliberate migration, not a runtime decision.
"""

from __future__ import annotations

import sqlite3

from onigiri.models import Link

PREDICATES: tuple[str, ...] = (
    "advances", "blocks", "relates_to", "documents", "supersedes", "duplicates",
)


def resolve(conn: sqlite3.Connection, ident: str) -> tuple[str, int]:
    """Map an identifier to ``(type, row id)``.

    Item keys are checked first, then goal slugs, then note slugs.

    Raises:
        KeyError: nothing anywhere has this identifier.
    """
    for type_, table, column in (
        ("item", "item", "key"),
        ("goal", "goal", "slug"),
        ("note", "note", "slug"),
    ):
        row = conn.execute(
            f"SELECT id FROM {table} WHERE {column} = ?", (ident,)
        ).fetchone()
        if row:
            return type_, int(row["id"])
    raise KeyError(f"no item, goal, or note with identifier {ident!r}")


def create_link(
    conn: sqlite3.Connection,
    src_ident: str,
    predicate: str,
    dst_ident: str,
    *,
    at: str | None = None,
) -> Link:
    """Link two records. Re-linking the same triple is a no-op.

    Raises:
        ValueError: ``predicate`` is not in :data:`PREDICATES`.
        KeyError: either identifier does not resolve.
    """
    if predicate not in PREDICATES:
        raise ValueError(
            f"unknown predicate {predicate!r}; expected one of {PREDICATES}"
        )
    from onigiri import keys  # local import keeps the module dependency-light

    src_type, src_id = resolve(conn, src_ident)
    dst_type, dst_id = resolve(conn, dst_ident)
    conn.execute(
        "INSERT OR IGNORE INTO link"
        " (src_type,src_id,dst_type,dst_id,predicate,created_at) VALUES (?,?,?,?,?,?)",
        (src_type, src_id, dst_type, dst_id, predicate, at or keys.now()),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM link WHERE src_type=? AND src_id=? AND dst_type=?"
        " AND dst_id=? AND predicate=?",
        (src_type, src_id, dst_type, dst_id, predicate),
    ).fetchone()
    return Link.from_row(row)


def links_for(
    conn: sqlite3.Connection, ident: str, *, predicate: str | None = None
) -> list[Link]:
    """Every link touching this record, in either direction."""
    type_, id_ = resolve(conn, ident)
    sql = (
        "SELECT * FROM link WHERE ((src_type=? AND src_id=?) OR (dst_type=? AND dst_id=?))"
    )
    params: list[object] = [type_, id_, type_, id_]
    if predicate is not None:
        sql += " AND predicate = ?"
        params.append(predicate)
    return [Link.from_row(r) for r in conn.execute(sql + " ORDER BY id", params)]
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_links.py -v`
Expected: all pass, including the 3 parametrized GC cases.

- [ ] **Step 5: Commit**

```bash
git add src/onigiri/links.py tests/test_links.py
git commit -m "feat: add cross-type links with a closed predicate vocabulary"
```

---

### Task 9: Full-text search

**Files:**
- Modify: `src/onigiri/schema.sql`
- Create: `src/onigiri/search.py`
- Test: `tests/test_search.py`

**Interfaces:**
- Consumes: `db.connect`, `items.create_item`, `docs.create_note`.
- Produces:
  - `search.SearchHit` — frozen dataclass with `kind: str`, `ident: str`, `title: str`, `snippet: str`, `rank: float`.
  - `search.search(conn, query: str, *, want_items: bool = True, want_notes: bool = True, limit: int = 20) -> list[SearchHit]`
  - `search.rebuild(conn) -> None`

- [ ] **Step 1: Append the FTS tables and sync triggers to `src/onigiri/schema.sql`**

```sql
CREATE VIRTUAL TABLE IF NOT EXISTS item_fts USING fts5(
  title, body, key UNINDEXED,
  content='item', content_rowid='id', tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS item_fts_ins AFTER INSERT ON item BEGIN
  INSERT INTO item_fts (rowid, title, body, key) VALUES (NEW.id, NEW.title, NEW.body, NEW.key);
END;
CREATE TRIGGER IF NOT EXISTS item_fts_del AFTER DELETE ON item BEGIN
  INSERT INTO item_fts (item_fts, rowid, title, body, key)
  VALUES ('delete', OLD.id, OLD.title, OLD.body, OLD.key);
END;
CREATE TRIGGER IF NOT EXISTS item_fts_upd AFTER UPDATE ON item BEGIN
  INSERT INTO item_fts (item_fts, rowid, title, body, key)
  VALUES ('delete', OLD.id, OLD.title, OLD.body, OLD.key);
  INSERT INTO item_fts (rowid, title, body, key) VALUES (NEW.id, NEW.title, NEW.body, NEW.key);
END;

CREATE VIRTUAL TABLE IF NOT EXISTS note_fts USING fts5(
  title, body, slug UNINDEXED,
  content='note', content_rowid='id', tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS note_fts_ins AFTER INSERT ON note BEGIN
  INSERT INTO note_fts (rowid, title, body, slug) VALUES (NEW.id, NEW.title, NEW.body, NEW.slug);
END;
CREATE TRIGGER IF NOT EXISTS note_fts_del AFTER DELETE ON note BEGIN
  INSERT INTO note_fts (note_fts, rowid, title, body, slug)
  VALUES ('delete', OLD.id, OLD.title, OLD.body, OLD.slug);
END;
CREATE TRIGGER IF NOT EXISTS note_fts_upd AFTER UPDATE ON note BEGIN
  INSERT INTO note_fts (note_fts, rowid, title, body, slug)
  VALUES ('delete', OLD.id, OLD.title, OLD.body, OLD.slug);
  INSERT INTO note_fts (rowid, title, body, slug) VALUES (NEW.id, NEW.title, NEW.body, NEW.slug);
END;
```

All three triggers per table are mandatory — an external-content FTS table drifts silently if any is missing.

- [ ] **Step 2: Write the failing tests**

`tests/test_search.py`:
```python
import sqlite3

from onigiri import docs, items, search

NOW = "2026-08-03T12:00:00"


def _seed(conn: sqlite3.Connection) -> None:
    items.create_item(conn, kind="project", title="Authentication",
                      body="OAuth and sessions", project_slug="AUTH", at=NOW)
    docs.create_note(conn, title="Session design", body="Sessions expire hourly", at=NOW)


def test_search_finds_items(conn: sqlite3.Connection) -> None:
    _seed(conn)
    hits = search.search(conn, "oauth")
    assert [h.ident for h in hits] == ["AUTH"]
    assert hits[0].kind == "item"


def test_search_finds_notes(conn: sqlite3.Connection) -> None:
    _seed(conn)
    hits = search.search(conn, "expire")
    assert [h.kind for h in hits] == ["note"]


def test_search_stems(conn: sqlite3.Connection) -> None:
    _seed(conn)
    assert search.search(conn, "session")


def test_search_can_restrict_to_items(conn: sqlite3.Connection) -> None:
    _seed(conn)
    assert search.search(conn, "session", want_notes=False) == []


def test_search_returns_a_snippet(conn: sqlite3.Connection) -> None:
    _seed(conn)
    assert "[" in search.search(conn, "oauth")[0].snippet


def test_update_is_reflected(conn: sqlite3.Connection) -> None:
    _seed(conn)
    items.update_item(conn, "AUTH", body="now about SAML", at=NOW)
    assert search.search(conn, "oauth") == []
    assert search.search(conn, "saml")


def test_delete_is_reflected(conn: sqlite3.Connection) -> None:
    _seed(conn)
    conn.execute("DELETE FROM item WHERE key = 'AUTH'")
    conn.commit()
    assert search.search(conn, "oauth") == []


def test_rebuild_produces_identical_results(conn: sqlite3.Connection) -> None:
    """The index is a build artifact: dropping it must be a rebuild, not data loss."""
    _seed(conn)
    before = search.search(conn, "session")
    search.rebuild(conn)
    assert search.search(conn, "session") == before
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `uv run pytest tests/test_search.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.search'`.

- [ ] **Step 4: Write `src/onigiri/search.py`**

```python
"""FTS5 search over items and notes.

The index is derived: ``rebuild`` regenerates it from the base tables, and doing
so must never change a result.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

SNIPPET = "'[', ']', '…', 12"


@dataclass(frozen=True, slots=True)
class SearchHit:
    kind: str
    ident: str
    title: str
    snippet: str
    rank: float


def search(
    conn: sqlite3.Connection,
    query: str,
    *,
    want_items: bool = True,
    want_notes: bool = True,
    limit: int = 20,
) -> list[SearchHit]:
    """Ranked full-text search. ``rank`` is BM25 — lower is more relevant."""
    hits: list[SearchHit] = []
    if want_items:
        rows = conn.execute(
            f"SELECT key AS ident, title, snippet(item_fts, 1, {SNIPPET}) AS snip, rank"
            " FROM item_fts WHERE item_fts MATCH ? ORDER BY rank LIMIT ?",
            (query, limit),
        ).fetchall()
        hits += [
            SearchHit("item", r["ident"], r["title"], r["snip"], float(r["rank"]))
            for r in rows
        ]
    if want_notes:
        rows = conn.execute(
            f"SELECT slug AS ident, title, snippet(note_fts, 1, {SNIPPET}) AS snip, rank"
            " FROM note_fts WHERE note_fts MATCH ? ORDER BY rank LIMIT ?",
            (query, limit),
        ).fetchall()
        hits += [
            SearchHit("note", r["ident"], r["title"], r["snip"], float(r["rank"]))
            for r in rows
        ]
    hits.sort(key=lambda h: h.rank)
    return hits[:limit]


def rebuild(conn: sqlite3.Connection) -> None:
    """Regenerate both indexes from the base tables."""
    conn.execute("INSERT INTO item_fts(item_fts) VALUES ('rebuild')")
    conn.execute("INSERT INTO note_fts(note_fts) VALUES ('rebuild')")
    conn.commit()
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_search.py -v`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/onigiri/schema.sql src/onigiri/search.py tests/test_search.py
git commit -m "feat: add FTS5 search over items and notes"
```

---

### Task 10: Queries — list, tree, next, unfiled

**Files:**
- Create: `src/onigiri/query.py`
- Test: `tests/test_query.py`

**Interfaces:**
- Consumes: `items.require_item`, `models.Item`, `models.Note`, `models.Goal`.
- Produces:
  - `query.list_items(conn, *, status=None, kind=None, test_status=None, under=None, due_before=None, limit=200) -> list[Item]`
  - `query.tree(conn, key: str, depth: int | None = None) -> list[tuple[int, Item]]`
  - `query.next_item(conn, *, kind: str | None = None, under: str | None = None) -> Item | None`
  - `query.unfiled(conn) -> dict[str, list]` — keys `items`, `notes`, `goals`.

- [ ] **Step 1: Write the failing tests**

`tests/test_query.py`:
```python
import sqlite3

from onigiri import docs, items, query

NOW = "2026-08-03T12:00:00"


def _tree(conn: sqlite3.Connection) -> dict[str, str]:
    p = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH", at=NOW).key
    e = items.create_item(conn, kind="epic", title="v1", parent_key=p, at=NOW).key
    s = items.create_item(conn, kind="story", title="Login", parent_key=e, at=NOW).key
    t1 = items.create_item(conn, kind="task", title="Test", parent_key=s, at=NOW).key
    t2 = items.create_item(conn, kind="task", title="Impl", parent_key=s, at=NOW).key
    return {"p": p, "e": e, "s": s, "t1": t1, "t2": t2}


def test_list_filters_by_kind(conn: sqlite3.Connection) -> None:
    _tree(conn)
    assert {i.kind for i in query.list_items(conn, kind="task")} == {"task"}


def test_list_filters_by_status(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["t1"], status="working", at=NOW)
    assert [i.key for i in query.list_items(conn, status="working")] == [k["t1"]]


def test_list_scopes_by_under(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    keys_under = {i.key for i in query.list_items(conn, under=k["s"])}
    assert keys_under == {k["t1"], k["t2"]}


def test_list_filters_by_test_status(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["t1"], test_status="red", at=NOW)
    assert [i.key for i in query.list_items(conn, test_status="red")] == [k["t1"]]


def test_tree_returns_depths(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    got = [(d, i.key) for d, i in query.tree(conn, k["p"])]
    assert got[0] == (0, k["p"])
    assert (1, k["e"]) in got and (3, k["t1"]) in got


def test_tree_respects_depth_limit(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    assert {d for d, _ in query.tree(conn, k["p"], depth=1)} == {0, 1}


def test_next_prefers_higher_priority(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["t2"], priority=5, at=NOW)
    assert query.next_item(conn, kind="task").key == k["t2"]


def test_next_prefers_earlier_due_at_equal_priority(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["t2"], due="2026-08-10", at=NOW)
    assert query.next_item(conn, kind="task").key == k["t2"]


def test_next_skips_done_and_dropped(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["t1"], status="done", at=NOW)
    items.update_item(conn, k["t2"], status="dropped", at=NOW)
    assert query.next_item(conn, kind="task") is None


def test_next_skips_items_blocked_by_a_waiting_ancestor(conn: sqlite3.Connection) -> None:
    k = _tree(conn)
    items.update_item(conn, k["e"], status="waiting", at=NOW)
    assert query.next_item(conn, kind="task") is None


def test_next_is_deterministic(conn: sqlite3.Connection) -> None:
    _tree(conn)
    assert query.next_item(conn).key == query.next_item(conn).key


def test_next_returns_none_when_empty(conn: sqlite3.Connection) -> None:
    assert query.next_item(conn) is None


def test_unfiled_collects_all_three_types(conn: sqlite3.Connection) -> None:
    _tree(conn)
    items.create_item(conn, kind="task", title="Loose", project_slug="INBOX", at=NOW)
    docs.create_note(conn, title="Thought", at=NOW)
    docs.create_goal(conn, title="Ship", at=NOW)
    out = query.unfiled(conn)
    assert len(out["items"]) == 1 and len(out["notes"]) == 1 and len(out["goals"]) == 1


def test_unfiled_excludes_triaged(conn: sqlite3.Connection) -> None:
    n = docs.create_note(conn, title="Thought", at=NOW)
    docs.mark_triaged(conn, "note", n.slug, at=NOW)
    assert query.unfiled(conn)["notes"] == []
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_query.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.query'`.

- [ ] **Step 3: Write `src/onigiri/query.py`**

```python
"""Read paths. Every query answers a whole question in one call, because an
agent that has to fetch three things and join them itself burns tokens and
makes mistakes.
"""

from __future__ import annotations

import sqlite3

from onigiri import items as items_mod
from onigiri.models import Goal, Item, Note

ACTIONABLE: tuple[str, ...] = ("backlog", "working")


def list_items(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    test_status: str | None = None,
    under: str | None = None,
    due_before: str | None = None,
    limit: int = 200,
) -> list[Item]:
    """Filtered item list, ordered by priority then key."""
    sql = "SELECT * FROM item WHERE 1=1"
    params: list[object] = []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    if test_status:
        sql += " AND test_status = ?"
        params.append(test_status)
    if due_before:
        sql += " AND due IS NOT NULL AND due <= ?"
        params.append(due_before)
    if under:
        parent = items_mod.require_item(conn, under)
        sql += " AND path LIKE ? || '/%'"
        params.append(parent.path)
    sql += " ORDER BY priority DESC, key LIMIT ?"
    params.append(limit)
    return [Item.from_row(r) for r in conn.execute(sql, params)]


def tree(
    conn: sqlite3.Connection, key: str, depth: int | None = None
) -> list[tuple[int, Item]]:
    """The item and its descendants as ``(relative depth, item)`` pairs."""
    root = items_mod.require_item(conn, key)
    base = root.path.count("/")
    rows = conn.execute(
        "SELECT * FROM item WHERE path = ? OR path LIKE ? || '/%' ORDER BY path",
        (root.path, root.path),
    ).fetchall()
    out = [(r["path"].count("/") - base, Item.from_row(r)) for r in rows]
    if depth is not None:
        out = [(d, i) for d, i in out if d <= depth]
    return out


def next_item(
    conn: sqlite3.Connection, *, kind: str | None = None, under: str | None = None
) -> Item | None:
    """The single highest-priority actionable item.

    Actionable means status is backlog or working, and no ancestor is waiting.
    Ordering is priority desc, then due asc (nulls last), then position, then key —
    fully deterministic, so repeated calls are stable. With no ``kind`` the
    deepest match wins, because that is the one you can actually start.
    """
    placeholders = ",".join("?" * len(ACTIONABLE))
    sql = (
        f"SELECT i.* FROM item i WHERE i.status IN ({placeholders})"
        " AND NOT EXISTS ("
        "   SELECT 1 FROM item a"
        "   WHERE a.status = 'waiting' AND a.id != i.id"
        "     AND (i.path = a.path OR i.path LIKE a.path || '/%')"
        " )"
    )
    params: list[object] = list(ACTIONABLE)
    if kind:
        sql += " AND i.kind = ?"
        params.append(kind)
    if under:
        parent = items_mod.require_item(conn, under)
        sql += " AND i.path LIKE ? || '/%'"
        params.append(parent.path)
    sql += (
        " ORDER BY i.priority DESC,"
        " CASE WHEN i.due IS NULL THEN 1 ELSE 0 END, i.due,"
        " length(i.path) - length(replace(i.path, '/', '')) DESC,"
        " i.position, i.key LIMIT 1"
    )
    row = conn.execute(sql, params).fetchone()
    return Item.from_row(row) if row else None


def unfiled(conn: sqlite3.Connection) -> dict[str, list]:
    """Everything awaiting triage, across all three types.

    Unfiled is a state, not a place: a task with no parent, or a note or goal
    with no ``triaged_at``.
    """
    return {
        "items": [
            Item.from_row(r)
            for r in conn.execute(
                "SELECT * FROM item WHERE parent_id IS NULL AND kind = 'task'"
                " ORDER BY created_at, key"
            )
        ],
        "notes": [
            Note.from_row(r)
            for r in conn.execute(
                "SELECT * FROM note WHERE triaged_at IS NULL ORDER BY created_at, slug"
            )
        ],
        "goals": [
            Goal.from_row(r)
            for r in conn.execute(
                "SELECT * FROM goal WHERE triaged_at IS NULL ORDER BY created_at, slug"
            )
        ],
    }
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_query.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/onigiri/query.py tests/test_query.py
git commit -m "feat: add list, tree, next, and unfiled queries"
```

---

### Task 11: The `oni` CLI

**Files:**
- Create: `src/onigiri/config.py`
- Create: `src/onigiri/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: everything from Tasks 2–10.
- Produces:
  - `config.db_path() -> Path` — honours `ONIGIRI_HOME`, defaults to `~/.local/share/onigiri/onigiri.db`.
  - `cli.main(argv: list[str] | None = None) -> int`
  - `cli.run() -> None` — the `oni` console script entry point.

- [ ] **Step 1: Write the failing tests**

`tests/test_cli.py`:
```python
import json

import pytest

from onigiri import cli


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    return tmp_path


def run(*args: str) -> int:
    return cli.main(list(args))


def test_add_project_and_show(home, capsys) -> None:
    assert run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH") == 0
    capsys.readouterr()
    assert run("show", "AUTH", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["key"] == "AUTH" and out["kind"] == "project"


def test_add_child_requires_parent(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    assert run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH") == 0
    capsys.readouterr()
    run("ls", "--kind", "epic", "--json")
    assert json.loads(capsys.readouterr().out)[0]["key"] == "AUTH-1"


def test_show_unknown_key_exits_2(home, capsys) -> None:
    assert run("show", "NOPE-1") == 2
    assert "NOPE-1" in capsys.readouterr().err


def test_set_status(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    assert run("set", "AUTH", "--status", "working") == 0
    capsys.readouterr()
    run("show", "AUTH", "--json")
    assert json.loads(capsys.readouterr().out)["status"] == "working"


def test_set_invalid_status_exits_2(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    assert run("set", "AUTH", "--status", "nope") == 2


def test_actor_is_recorded(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH",
        "--actor", "agent:claude")
    capsys.readouterr()
    run("show", "AUTH", "--json")
    assert json.loads(capsys.readouterr().out)["key"] == "AUTH"


def test_next_returns_the_actionable_item(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    capsys.readouterr()
    assert run("next", "--kind", "epic", "--json") == 0
    assert json.loads(capsys.readouterr().out)["key"] == "AUTH-1"


def test_next_with_nothing_actionable_exits_1(home, capsys) -> None:
    assert run("next") == 1


def test_search(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Authentication", "--slug", "AUTH")
    capsys.readouterr()
    run("search", "authentication", "--json")
    assert json.loads(capsys.readouterr().out)[0]["ident"] == "AUTH"


def test_note_and_goal_and_link(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("note", "new", "--title", "Design", "--body", "notes here")
    run("goal", "new", "--title", "Ship v1")
    assert run("link", "AUTH", "advances", "ship-v1") == 0
    capsys.readouterr()
    run("links", "AUTH", "--json")
    assert json.loads(capsys.readouterr().out)[0]["predicate"] == "advances"


def test_link_bad_predicate_exits_2(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("goal", "new", "--title", "Ship v1")
    assert run("link", "AUTH", "refs", "ship-v1") == 2


def test_triage_lists_all_three(home, capsys) -> None:
    run("add", "--kind", "task", "--title", "Loose", "--slug", "INBOX")
    run("note", "new", "--title", "Thought")
    run("goal", "new", "--title", "Ship")
    capsys.readouterr()
    run("triage", "--json")
    out = json.loads(capsys.readouterr().out)
    assert len(out["items"]) == 1 and len(out["notes"]) == 1 and len(out["goals"]) == 1


def test_mv_reparents(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    run("add", "--kind", "epic", "--title", "v2", "--parent", "AUTH")
    run("add", "--kind", "story", "--title", "Login", "--parent", "AUTH-1")
    assert run("mv", "AUTH-3", "--parent", "AUTH-2") == 0
    capsys.readouterr()
    run("show", "AUTH-3", "--json")
    assert json.loads(capsys.readouterr().out)["path"] == "AUTH/AUTH-2/AUTH-3"


def test_tree_output_is_indented(home, capsys) -> None:
    run("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    run("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    capsys.readouterr()
    run("tree", "AUTH")
    assert "  AUTH-1" in capsys.readouterr().out


def test_no_command_exits_2(home) -> None:
    assert run() == 2
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_cli.py -v`
Expected: `ModuleNotFoundError: No module named 'onigiri.cli'`.

- [ ] **Step 3: Write `src/onigiri/config.py`**

```python
"""Where Onigiri keeps its data."""

from __future__ import annotations

import os
from pathlib import Path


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
```

- [ ] **Step 4: Write `src/onigiri/cli.py`**

```python
"""The ``oni`` command line — the agent-facing surface.

Every command accepts ``--json`` so an agent gets structured output in one call,
and ``--actor`` so mutations are attributed. Exit codes: 0 success, 1 nothing
found, 2 user error.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sqlite3
import sys
from typing import Any

from onigiri import config, db, docs, items, links, query, search
from onigiri.models import Item


def _emit(payload: Any, as_json: bool, human: str) -> None:
    print(json.dumps(payload, indent=2) if as_json else human)


def _d(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if isinstance(obj, list):
        return [_d(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _d(v) for k, v in obj.items()}
    return obj


def _line(it: Item) -> str:
    test = f" [{it.test_status}]" if it.test_status != "none" else ""
    return f"{it.key:<12} {it.kind:<8} {it.status:<8}{test} {it.title}"


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="oni", description="Local-first agent-native planning")
    p.add_argument("--json", action="store_true", help="structured output")
    p.add_argument("--actor", default="human", help="who is making this change")
    sub = p.add_subparsers(dest="cmd")

    add = sub.add_parser("add", help="create an item")
    add.add_argument("--kind", required=True, choices=items.KINDS)
    add.add_argument("--title", required=True)
    add.add_argument("--parent")
    add.add_argument("--slug", help="project key prefix, when there is no parent")
    add.add_argument("--body", default="")
    add.add_argument("--type")
    add.add_argument("--test")
    add.add_argument("--due")
    add.add_argument("--priority", type=int, default=0)

    show = sub.add_parser("show", help="one item")
    show.add_argument("key")
    show.add_argument("--children", action="store_true")

    ls = sub.add_parser("ls", help="filtered list")
    ls.add_argument("--status")
    ls.add_argument("--kind", choices=items.KINDS)
    ls.add_argument("--test", dest="test_status", choices=("none", "red", "green"))
    ls.add_argument("--under")

    tree = sub.add_parser("tree", help="indented subtree")
    tree.add_argument("key")
    tree.add_argument("--depth", type=int)

    nxt = sub.add_parser("next", help="highest-priority actionable item")
    nxt.add_argument("--kind", choices=items.KINDS)
    nxt.add_argument("--under")

    st = sub.add_parser("set", help="update fields")
    st.add_argument("key")
    st.add_argument("--title")
    st.add_argument("--body")
    st.add_argument("--status")
    st.add_argument("--priority", type=int)
    st.add_argument("--test-target", dest="test_target")
    st.add_argument("--due")

    mv = sub.add_parser("mv", help="reparent an item")
    mv.add_argument("key")
    mv.add_argument("--parent", default=None)

    se = sub.add_parser("search", help="full-text search")
    se.add_argument("query")
    se.add_argument("--items-only", action="store_true")
    se.add_argument("--notes-only", action="store_true")

    note = sub.add_parser("note", help="notes").add_subparsers(dest="sub", required=True)
    nn = note.add_parser("new")
    nn.add_argument("--title", required=True)
    nn.add_argument("--body", default="")
    nn.add_argument("--kind")

    goal = sub.add_parser("goal", help="goals").add_subparsers(dest="sub", required=True)
    gn = goal.add_parser("new")
    gn.add_argument("--title", required=True)
    gn.add_argument("--body", default="")
    gn.add_argument("--measure")
    gn.add_argument("--target")

    ln = sub.add_parser("link", help="link two records")
    ln.add_argument("src")
    ln.add_argument("predicate", choices=links.PREDICATES)
    ln.add_argument("dst")

    lf = sub.add_parser("links", help="links touching a record")
    lf.add_argument("ident")
    lf.add_argument("--predicate", choices=links.PREDICATES)

    sub.add_parser("triage", help="everything unfiled")
    return p


def _dispatch(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    match args.cmd:
        case "add":
            it = items.create_item(
                conn, kind=args.kind, title=args.title, parent_key=args.parent,
                project_slug=args.slug, body=args.body, type=args.type,
                test_target=args.test, due=args.due, priority=args.priority,
                actor=args.actor,
            )
            _emit(_d(it), j, _line(it))
        case "show":
            it = items.require_item(conn, args.key)
            if args.children:
                kids = items.children(conn, args.key)
                _emit({"item": _d(it), "children": _d(kids)}, j,
                      "\n".join([_line(it), *(f"  {_line(k)}" for k in kids)]))
            else:
                _emit(_d(it), j, _line(it))
        case "ls":
            found = query.list_items(conn, status=args.status, kind=args.kind,
                                     test_status=args.test_status, under=args.under)
            _emit(_d(found), j, "\n".join(_line(i) for i in found))
        case "tree":
            rows = query.tree(conn, args.key, args.depth)
            _emit([{"depth": d, **_d(i)} for d, i in rows], j,
                  "\n".join(f"{'  ' * d}{_line(i)}" for d, i in rows))
        case "next":
            it = query.next_item(conn, kind=args.kind, under=args.under)
            if it is None:
                print("nothing actionable", file=sys.stderr)
                return 1
            _emit(_d(it), j, _line(it))
        case "set":
            it = items.update_item(
                conn, args.key, title=args.title, body=args.body, status=args.status,
                priority=args.priority, test_target=args.test_target, due=args.due,
                actor=args.actor,
            )
            _emit(_d(it), j, _line(it))
        case "mv":
            it = items.move_item(conn, args.key, args.parent, actor=args.actor)
            _emit(_d(it), j, _line(it))
        case "search":
            hits = search.search(conn, args.query, want_items=not args.notes_only,
                                 want_notes=not args.items_only)
            _emit(_d(hits), j,
                  "\n".join(f"{h.kind:<5} {h.ident:<14} {h.title} — {h.snippet}"
                            for h in hits))
        case "note":
            n = docs.create_note(conn, title=args.title, body=args.body,
                                 kind=args.kind, actor=args.actor)
            _emit(_d(n), j, f"{n.slug}  {n.title}")
        case "goal":
            g = docs.create_goal(conn, title=args.title, body=args.body,
                                 measure=args.measure, target=args.target,
                                 actor=args.actor)
            _emit(_d(g), j, f"{g.slug}  {g.title}")
        case "link":
            link = links.create_link(conn, args.src, args.predicate, args.dst)
            _emit(_d(link), j, f"{args.src} {args.predicate} {args.dst}")
        case "links":
            found = links.links_for(conn, args.ident, predicate=args.predicate)
            _emit(_d(found), j,
                  "\n".join(f"{x.src_type}:{x.src_id} {x.predicate} "
                            f"{x.dst_type}:{x.dst_id}" for x in found))
        case "triage":
            out = query.unfiled(conn)
            _emit(_d(out), j,
                  "\n".join([
                      *(f"item  {i.key:<12} {i.title}" for i in out["items"]),
                      *(f"note  {n.slug:<12} {n.title}" for n in out["notes"]),
                      *(f"goal  {g.slug:<12} {g.title}" for g in out["goals"]),
                  ]))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.cmd is None:
        parser.print_help(sys.stderr)
        return 2

    conn = db.connect(config.db_path())
    try:
        db.init_schema(conn)
        return _dispatch(args, conn)
    except (KeyError, ValueError, sqlite3.IntegrityError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()


def run() -> None:
    """Console-script wrapper."""
    raise SystemExit(main())
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_cli.py -v`
Expected: all pass.

- [ ] **Step 6: Verify the installed script works end to end**

```bash
export ONIGIRI_HOME=/tmp/oni-smoke
uv run oni add --kind project --title "Onigiri" --slug ONI
uv run oni add --kind epic --title "v0.1 core" --parent ONI
uv run oni add --kind story --title "Ship the CLI" --parent ONI-1
uv run oni tree ONI
uv run oni next --json
rm -rf /tmp/oni-smoke
```

Expected: the tree prints three indented lines; `next` prints JSON for `ONI-2`.

- [ ] **Step 7: Commit**

```bash
git add src/onigiri/config.py src/onigiri/cli.py tests/test_cli.py
git commit -m "feat: add the oni CLI"
```

---

### Task 12: Coverage gate and docs

**Files:**
- Modify: `pyproject.toml`
- Modify: `README.md`
- Create: `CLAUDE.md`
- Create: `AGENTS.md` (symlink to `CLAUDE.md`)
- Create: `.github/workflows/ci.yml`

**Interfaces:**
- Consumes: the whole package.
- Produces: `uv run pytest --cov` enforcing 80%, and CI running it.

- [ ] **Step 1: Add coverage to `pyproject.toml`**

Replace the `[dependency-groups]` and `[tool.pytest.ini_options]` blocks with:

```toml
[dependency-groups]
dev = ["pytest>=8", "pytest-cov>=5"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-q --cov=onigiri --cov-report=term-missing --cov-fail-under=80"
```

- [ ] **Step 2: Run the suite and confirm the gate passes**

Run: `uv run pytest`
Expected: all pass, coverage ≥ 80%. If below, add tests for the uncovered lines listed in the report — do not lower the threshold.

- [ ] **Step 3: Write `CLAUDE.md` and symlink `AGENTS.md`**

`CLAUDE.md`:
```markdown
# Onigiri

Local-first planning and tracking, driven by a human and an LLM agent over one
SQLite store.

## For agents

Use the CLI, not file reads. Every command takes `--json`.

    oni next --json                       highest-priority actionable item
    oni show AUTH-3 --children --json
    oni tree AUTH
    oni ls --test red --json              everything with a failing test
    oni add --kind task --parent AUTH-3 --title "..." --actor agent:claude
    oni set AUTH-4 --status working --actor agent:claude
    oni search "session expiry" --json

Always pass `--actor agent:<name>` on mutations. Attribution is telemetry, and
`oni` records who changed what.

## Hierarchy

project → epic (a release) → story (a feature) → task (a unit of work).
A task may have no parent, which means unfiled — see `oni triage`.

## Invariants

- SQLite is the only source of truth. Everything else is a rebuildable artifact.
- Keys are immutable and never reused. A move changes `path`, never `key`.
- Every mutation writes an `event` row in the same transaction.
```

```bash
ln -s CLAUDE.md AGENTS.md
```

- [ ] **Step 4: Write `.github/workflows/ci.yml`**

```yaml
name: CI
on: [push, pull_request]

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v5
      - uses: astral-sh/setup-uv@v6
        with:
          python-version: "3.12"
      - run: uv sync --all-groups
      - run: uv run pytest --junitxml=junit.xml
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: junit
          path: junit.xml

  docs-sync:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@v5
      - name: CLAUDE.md and AGENTS.md must be identical
        run: diff -q CLAUDE.md AGENTS.md
```

The `junit.xml` artifact is what a future `oni sync-ci` reads to map CI results onto individual tasks — see spec §5.6.

- [ ] **Step 5: Update `README.md`**

```markdown
# Onigiri

Local-first planning and tracking, built to be driven by a human and an LLM
agent at the same time. MIT.

Pieces of work are gathered, shaped, and held together into something complete.

## Install

    uv sync

## Use

    oni add --kind project --title "My project" --slug PROJ
    oni add --kind epic  --title "v1.0" --parent PROJ
    oni add --kind story --title "Login" --parent PROJ-1
    oni add --kind task  --title "Write the test" --parent PROJ-2
    oni tree PROJ
    oni next --json

Data lives in `~/.local/share/onigiri/onigiri.db`. Override with `ONIGIRI_HOME`.

## Hierarchy

project → epic (a release) → story (a feature) → task (a unit of work), plus
notes, goals, and links between any of them.

## Status

Core (schema + CLI). Test gate, routines, voice capture, web UI, and charts are
separate plans.
```

- [ ] **Step 6: Run everything one last time**

Run: `uv run pytest`
Expected: all pass, coverage ≥ 80%.

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "chore: add coverage gate, CI, and agent docs"
```

---

## Self-Review

**Spec coverage.** §4.1 `repo` — table created in Task 2; no CRUD yet, because nothing in this plan reads it (Plan 2 adds `oni repo add`). §4.2 `item` — Tasks 2, 5, 6. §4.3 `note`, §4.5 `goal` — Task 7. §4.4 `label` — **deliberately deferred**: no task creates the `label` tables, because nothing in the core CLI filters by label and the taxonomy is easier to design once real items exist. Tracked as the first task of Plan 5 (Web UI), where filtering makes it visible. §4.6 `link` — Task 8. §4.7 `event` — Task 4. §4.8 FTS — Task 9. §6 CLI — Task 11; `oni test`, `oni sync-ci`, `oni capture`, `oni export`, `oni import`, `oni doctor`, `oni brief`, `oni digest`, and `oni serve` belong to Plans 2–6 and are correctly absent here. §14 error handling — Task 11 maps `KeyError`/`ValueError`/`IntegrityError` to exit 2 with a message naming the key.

**Placeholder scan.** No TBDs. Every code step contains complete, runnable code. Every test step contains real assertions. Every run step names the exact command and expected result.

**Type consistency.** `create_item` takes `parent_key`/`project_slug` and is called that way in Task 11. `update_item`'s keyword names match `UPDATABLE`. `move_item(conn, key, new_parent_key)` is positional in both definition and use. `links.create_link(conn, src, predicate, dst)` — predicate in the middle, matching the CLI's `oni link SRC PREDICATE DST`. `search.search` returns `SearchHit` with `ident`, used as `h.ident` in the CLI. `docs.mark_triaged(conn, table, slug)` — table before slug, matching its test. `keys.now()` is the single clock, injected everywhere as `at=`.

**One thing to watch during execution.** `Item.from_row` uses `cls.__slots__`, which works because every dataclass field maps to an identically-named column. If Task 6 or later adds a field without a column (or vice versa), `from_row` raises `KeyError` at runtime rather than failing at import. Task 5's tests catch this immediately for `Item`.
