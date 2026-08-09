# Onigiri Web UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A window onto the store you can actually look at — a filterable table, a board you can drag, one item with its history, notes with a preview, an executive summary, and charts over the event log. Localhost only, no build step, no npm.

**Architecture:** Server-rendered Jinja2 over FastAPI. Every route is a thin translation layer over the service functions the CLI already calls, so the Done gate, the event log, and the key invariants hold identically whether a human drags a card or an agent runs `oni set`. JavaScript is three vendored files served from `/static`; there is no bundler, no framework, and the page works offline.

**Tech Stack:** Python 3.12+, **FastAPI + uvicorn (bare) + Jinja2** — the first runtime dependencies this project has ever had. Vendored `Sortable.min.js`, `marked.min.js`, and the Vega trio. Everything else stays stdlib.

**Spec:** `docs/spec.md` §§3, 4.4, 6, 7, 11, 14, 15.

**Prerequisite:** Core, test gate, routines, and voice capture are shipped.

## Global Constraints

- **Repo root:** the worktree at `/Users/tannerkunz/coding/onigiri/.claude/worktrees/voice-tracking-ui-plan-d5f967`. Every path below is relative to it.
- **`fastapi`, `uvicorn`, `jinja2` — and nothing else — enter `[project.dependencies]`.** Explicitly **not** `fastapi[standard]`: it pulls `sentry-sdk` and `fastapi-cloud-cli`, i.e. telemetry and a commercial CLI, into a local-only app. Do not add `python-multipart`, `httpx`, `sqlalchemy`, `alembic`, `pandas`, or `polars` (see the polars deviation below).
- **No node_modules, no bundler, no frontend framework.** JS assets are committed files served from `/static`. The app is fully functional offline.
- **Bind to loopback or refuse.** Reuse `ics.LOOPBACK` and its refusal (`ics.py:31`). A routable bind publishes your task titles at a guessable address, and that is a stance this project already took once.
- **Every write goes through the existing service functions.** `items.update_item`, `items.create_item`, `docs.update_note`, `labels.*`. No route may execute an `INSERT`/`UPDATE`/`DELETE` directly — that is what keeps "every mutation writes an event row in the same transaction" true for the browser as well as the CLI.
- **The Done gate is not re-implemented in the UI.** `items.DoneGateError` is caught at the HTTP boundary and turned into a 409 the page renders. Its docstring at `items.py:126` was written for exactly this.
- **A connection per request, never a shared one.** A `sqlite3.Connection` belongs to its creating thread and FastAPI runs sync endpoints in a threadpool. This is the same reason `ics.make_handler` opens one per request. Read-only for GET, read-write only where a write happens.
- **Jinja2 autoescape is on** (`select_autoescape`). Task titles, note bodies, and label names are user text and flow into every page.
- **Charts are embedded as `<script type="application/json">` and read with `JSON.parse`**, never interpolated into executable JS.
- **`serve-ics` does not move onto FastAPI.** It stays stdlib `http.server`. That override is already recorded in the routines plan and at `ics.py:26-30`.
- Type hints on every function signature and every dataclass attribute, including tests and fixture params. Dataclasses `frozen=True, slots=True`.
- Google-style docstrings. Comments explain *why*.
- Coverage `--cov-fail-under=80`, currently 96%. No task may lower it.
- Conventional commits, no attribution trailer.

### Two deliberate deviations from the spec

**1. polars is not shipped, and charts do not need it.** Spec §3 lists polars for reporting and §11 builds charts on `pl.read_database()`. But trace what a chart actually does here: a TOML file supplies SQL, SQLite returns rows, and Vega-Lite's own `transform` block does the binning, the running totals, and the quantiles — that is precisely why §11.1 chose Vega-Lite over ECharts. polars would sit in the middle converting a list of dicts into a list of dicts. Ship charts on `sqlite3` plus `json`, and add polars the first time a chart genuinely needs a rolling window SQL cannot express. **Note that §11.3's first trap survives regardless** — it is an ECMAScript date-parsing bug, not a polars bug — and the plan tests for it in Task 9.

**2. Card ordering is computed server-side.** §7 shows the board POSTing `{key, status, position}`. The client does not know what a safe `position` is without trusting its own stale view of its neighbours, so the browser posts `{status, after, before}` — the keys it dropped between — and the server derives the position. Same endpoint, same effect, one less thing the client can get wrong.

## File Structure

| File | Responsibility |
|---|---|
| `src/onigiri/schema.sql` | **Modify.** Add `label`, `item_label`, `note_label` (spec §4.4). |
| `src/onigiri/models.py` | **Modify.** Add the `Label` frozen dataclass. |
| `src/onigiri/labels.py` | **Create.** Label CRUD and attach/detach. The single write path for labels. |
| `src/onigiri/query.py` | **Modify.** `list_items` gains a `label` filter; add `labels_for`. |
| `src/onigiri/web/app.py` | **Create.** App factory, the per-request connection dependency, the Host guard, `serve()`. |
| `src/onigiri/web/views.py` | **Create.** The five HTML routes. |
| `src/onigiri/web/api.py` | **Create.** The JSON mutation routes. |
| `src/onigiri/web/charts.py` | **Create.** TOML chart configs to Vega-Lite specs, and the read-only guard. |
| `src/onigiri/web/templates/` | **Create.** `base.html`, `table.html`, `board.html`, `item.html`, `notes.html`, `summary.html`, `charts.html`. |
| `src/onigiri/web/static/` | **Create.** `app.css`, `app.js`, `vendor/` (five JS files + `LICENSES`). |
| `src/onigiri/cli.py` | **Modify.** Add `oni label` and `oni serve`. |
| `docs/web.md` | **Create.** Setup, the views, the security stance, writing a chart. |

Import direction stays one-way: `labels` imports `events`, `keys`, `models`. `web.*` imports every service module and nothing imports `web`.

---

### Task 1: The `label` table and `oni label`

**Files:**
- Modify: `src/onigiri/schema.sql`, `src/onigiri/models.py`, `src/onigiri/query.py`, `src/onigiri/cli.py`
- Create: `src/onigiri/labels.py`, `tests/test_labels.py`

**Interfaces produced:**
- `models.Label(id: int, name: str, color: str | None)` — frozen, with `from_row`.
- `labels.create(conn, name, *, color=None, at=None) -> Label`
- `labels.get(conn, name) -> Label | None`, `labels.list_all(conn) -> list[Label]`
  (`list_all`, not `all` — the latter shadows the builtin inside the module)
- `labels.attach(conn, ident, name, *, actor="human", at=None) -> Label`
- `labels.detach(conn, ident, name, *, actor="human", at=None) -> None`
- `labels.for_ident(conn, ident) -> list[Label]`
- `labels.LabelError(Exception)`
- `query.list_items(..., label: str | None = None)`

`attach`/`detach` take the same identifier `links.resolve` takes (an item key or a note slug) and reuse it, so labels work on both without a second lookup path. There is no `goal_label` — spec §4.4 defines two join tables, and a goal is reached through `link`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_labels.py`:

```python
"""Labels are flat and user-defined. The hierarchy already provides structure."""

from __future__ import annotations

import sqlite3

import pytest

from onigiri import docs, items, labels, query


def _task(conn: sqlite3.Connection, title: str = "log in") -> str:
    project = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    return items.create_item(conn, kind="task", title=title, parent_key=project.key).key


def test_create_returns_a_label(conn: sqlite3.Connection) -> None:
    label = labels.create(conn, "bug", color="#c00")
    assert label.name == "bug"
    assert label.color == "#c00"


def test_create_is_idempotent_on_name(conn: sqlite3.Connection) -> None:
    first = labels.create(conn, "bug")
    assert labels.create(conn, "bug").id == first.id


def test_attach_creates_the_label_on_demand(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.attach(conn, key, "wip", actor="agent:claude")
    assert [lb.name for lb in labels.for_ident(conn, key)] == ["wip"]


def test_attach_writes_an_event(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.attach(conn, key, "wip", actor="agent:claude")
    row = conn.execute(
        "SELECT field, new, actor FROM event WHERE item_key = ? AND field = 'label'",
        (key,),
    ).fetchone()
    assert (row["new"], row["actor"]) == ("+wip", "agent:claude")


def test_attaching_twice_is_a_no_op(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.attach(conn, key, "wip")
    labels.attach(conn, key, "wip")
    assert len(labels.for_ident(conn, key)) == 1


def test_detach_removes_it_and_writes_an_event(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.attach(conn, key, "wip")
    labels.detach(conn, key, "wip", actor="human")
    assert labels.for_ident(conn, key) == []
    row = conn.execute(
        "SELECT new FROM event WHERE item_key = ? AND new = '-wip'", (key,)
    ).fetchone()
    assert row is not None


def test_detaching_what_is_not_attached_is_a_no_op(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.detach(conn, key, "wip")  # must not raise


def test_labels_work_on_notes_too(conn: sqlite3.Connection) -> None:
    note = docs.create_note(conn, title="Session expiry")
    labels.attach(conn, note.slug, "decision")
    assert [lb.name for lb in labels.for_ident(conn, note.slug)] == ["decision"]


def test_an_unknown_identifier_raises(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        labels.attach(conn, "NOPE-1", "wip")


def test_a_goal_cannot_be_labelled(conn: sqlite3.Connection) -> None:
    # Spec 4.4 defines two join tables. A goal is reached through `link`.
    goal = docs.create_goal(conn, title="Ship v1")
    with pytest.raises(labels.LabelError, match="goal"):
        labels.attach(conn, goal.slug, "wip")


def test_a_blank_name_is_refused(conn: sqlite3.Connection) -> None:
    with pytest.raises(labels.LabelError, match="empty"):
        labels.create(conn, "   ")


def test_deleting_an_item_removes_its_label_rows(conn: sqlite3.Connection) -> None:
    key = _task(conn)
    labels.attach(conn, key, "wip")
    conn.execute("DELETE FROM item WHERE key = ?", (key,))
    conn.commit()
    assert conn.execute("SELECT COUNT(*) c FROM item_label").fetchone()["c"] == 0


def test_list_items_filters_by_label(conn: sqlite3.Connection) -> None:
    project = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    tagged = items.create_item(conn, kind="task", title="a", parent_key=project.key)
    items.create_item(conn, kind="task", title="b", parent_key=project.key)
    labels.attach(conn, tagged.key, "bug")
    assert [i.key for i in query.list_items(conn, label="bug")] == [tagged.key]


def test_the_label_filter_composes_with_the_others(conn: sqlite3.Connection) -> None:
    project = items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    one = items.create_item(conn, kind="task", title="a", parent_key=project.key)
    two = items.create_item(conn, kind="task", title="b", parent_key=project.key)
    labels.attach(conn, one.key, "bug")
    labels.attach(conn, two.key, "bug")
    items.update_item(conn, two.key, status="working")
    assert [i.key for i in query.list_items(conn, label="bug", status="working")] == [
        two.key
    ]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_labels.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'onigiri.labels'`

- [ ] **Step 3: Add the schema**

Append to `src/onigiri/schema.sql`, before the FTS section:

```sql
-- Labels are flat and user-defined. The hierarchy already provides structure;
-- a second tree in the labels would be two organizing systems competing.
CREATE TABLE IF NOT EXISTS label (
  id    INTEGER PRIMARY KEY,
  name  TEXT UNIQUE NOT NULL,
  color TEXT
) STRICT;

CREATE TABLE IF NOT EXISTS item_label (
  item_id  INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  label_id INTEGER NOT NULL REFERENCES label(id) ON DELETE CASCADE,
  PRIMARY KEY (item_id, label_id)
) STRICT;

CREATE TABLE IF NOT EXISTS note_label (
  note_id  INTEGER NOT NULL REFERENCES note(id) ON DELETE CASCADE,
  label_id INTEGER NOT NULL REFERENCES label(id) ON DELETE CASCADE,
  PRIMARY KEY (note_id, label_id)
) STRICT;

CREATE INDEX IF NOT EXISTS item_label_label ON item_label(label_id);
CREATE INDEX IF NOT EXISTS note_label_label ON note_label(label_id);
```

`init_schema` is `executescript` over `CREATE ... IF NOT EXISTS`, so an existing
database picks these up on the next command. There is no migration to write —
but confirm it, in Step 8.

- [ ] **Step 4: Add the model**

In `src/onigiri/models.py`, following the shape of the existing dataclasses:

```python
@dataclass(frozen=True, slots=True)
class Label:
    id: int
    name: str
    color: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Label":
        return cls(id=row["id"], name=row["name"], color=row["color"])
```

- [ ] **Step 5: Write `labels.py`**

Create `src/onigiri/labels.py`:

```python
"""Labels — your taxonomy, flat and user-defined.

Flat on purpose (spec §4.4): the project→epic→story→task ladder already
provides structure, and a second tree in the labels would be two organizing
systems competing for the same job.

An attach is recorded as one event with ``+name``/``-name`` rather than a
field diff, because a label is a set membership, not a value that changed.
"""

from __future__ import annotations

import sqlite3

from onigiri import events, links
from onigiri.models import Label

#: Types a label may attach to. Spec §4.4 defines two join tables; a goal is an
#: outcome reached through `link`, not a thing you tag.
JOIN_TABLES: dict[str, tuple[str, str]] = {
    "item": ("item_label", "item_id"),
    "note": ("note_label", "note_id"),
}


class LabelError(Exception):
    """A label could not be created or attached."""


def _clean(name: str) -> str:
    cleaned = " ".join(name.split()).lower()
    if not cleaned:
        raise LabelError("a label name cannot be empty")
    return cleaned


def get(conn: sqlite3.Connection, name: str) -> Label | None:
    row = conn.execute("SELECT * FROM label WHERE name = ?", (_clean(name),)).fetchone()
    return Label.from_row(row) if row else None


def list_all(conn: sqlite3.Connection) -> list[Label]:
    """Every label, alphabetical. Named ``list_all`` because ``all`` would
    shadow the builtin for the rest of this module."""
    return [Label.from_row(r) for r in conn.execute("SELECT * FROM label ORDER BY name")]


def create(conn: sqlite3.Connection, name: str, *, color: str | None = None) -> Label:
    """Create a label, or return the existing one with that name."""
    cleaned = _clean(name)
    conn.execute(
        "INSERT OR IGNORE INTO label (name, color) VALUES (?,?)", (cleaned, color)
    )
    conn.commit()
    existing = get(conn, cleaned)
    assert existing is not None
    return existing


def _target(conn: sqlite3.Connection, ident: str) -> tuple[str, int, str, str]:
    """Resolve an identifier to its join table, or refuse."""
    type_, row_id = links.resolve(conn, ident)
    if type_ not in JOIN_TABLES:
        raise LabelError(
            f"{ident!r} is a {type_}; only items and notes take labels"
            f" — link a goal instead"
        )
    table, column = JOIN_TABLES[type_]
    return type_, row_id, table, column


def _attribution(type_: str, ident: str) -> dict[str, str]:
    """Which event column this identifier belongs in."""
    return {"item_key": ident} if type_ == "item" else {"note_slug": ident}


def attach(
    conn: sqlite3.Connection,
    ident: str,
    name: str,
    *,
    color: str | None = None,
    actor: str = "human",
    at: str | None = None,
) -> Label:
    """Attach a label to an item or note, creating the label if needed.

    Re-attaching is a no-op and writes no event — nothing changed.

    Raises:
        KeyError: ``ident`` resolves to nothing.
        LabelError: ``ident`` is a goal, or ``name`` is blank.
    """
    type_, row_id, table, column = _target(conn, ident)
    label = create(conn, name, color=color)
    cursor = conn.execute(
        f"INSERT OR IGNORE INTO {table} ({column}, label_id) VALUES (?,?)",
        (row_id, label.id),
    )
    if cursor.rowcount:
        events.record(
            conn, field="label", new=f"+{label.name}", actor=actor, at=at,
            **_attribution(type_, ident),
        )
    conn.commit()
    return label


def detach(
    conn: sqlite3.Connection,
    ident: str,
    name: str,
    *,
    actor: str = "human",
    at: str | None = None,
) -> None:
    """Remove a label. Removing one that is not attached is a no-op."""
    type_, row_id, table, column = _target(conn, ident)
    label = get(conn, name)
    if label is None:
        return
    cursor = conn.execute(
        f"DELETE FROM {table} WHERE {column} = ? AND label_id = ?", (row_id, label.id)
    )
    if cursor.rowcount:
        events.record(
            conn, field="label", new=f"-{label.name}", actor=actor, at=at,
            **_attribution(type_, ident),
        )
    conn.commit()


def for_ident(conn: sqlite3.Connection, ident: str) -> list[Label]:
    """Labels on one item or note, alphabetical."""
    _, row_id, table, column = _target(conn, ident)
    return [
        Label.from_row(r)
        for r in conn.execute(
            f"SELECT l.* FROM label l JOIN {table} j ON j.label_id = l.id"
            f" WHERE j.{column} = ? ORDER BY l.name",
            (row_id,),
        )
    ]
```

The f-strings interpolate only values from `JOIN_TABLES`, a module constant —
the same allowlist pattern `keys.unique_slug` uses, and the reason it is safe.

- [ ] **Step 6: Add the `label` filter to `query.list_items`**

In `src/onigiri/query.py`, add the parameter and one clause:

```python
    label: str | None = None,
```

and, before the `ORDER BY`:

```python
    if label:
        sql += (
            " AND id IN (SELECT j.item_id FROM item_label j"
            " JOIN label l ON l.id = j.label_id WHERE l.name = ?)"
        )
        params.append(" ".join(label.split()).lower())
```

- [ ] **Step 7: Add `oni label`**

In `_build_parser`:

```python
    lab = sub.add_parser(
        "label", parents=[common],
        help="attach or remove labels: oni label AUTH-1 +bug -wip")
    lab.add_argument("ident", help="item key or note slug")
    lab.add_argument("changes", nargs="+", metavar="+NAME|-NAME")
```

Add `--label` to the `ls` subparser: `ls.add_argument("--label")`, and pass
`label=args.label` through to `query.list_items`.

Add the dispatch case:

```python
        case "label":
            for change in args.changes:
                if change.startswith("+"):
                    labels.attach(conn, args.ident, change[1:], actor=args.actor)
                elif change.startswith("-"):
                    labels.detach(conn, args.ident, change[1:], actor=args.actor)
                else:
                    raise ValueError(
                        f"{change!r}: each change must start with + or -")
            current = labels.for_ident(conn, args.ident)
            _emit(_d(current), args.json,
                  f"{args.ident}: {' '.join(lb.name for lb in current) or '(none)'}")
            return 0
```

Add `labels` to the `from onigiri import (...)` block and `labels.LabelError` to
the exception tuple in `main()`.

- [ ] **Step 8: Verify the schema migrates an existing database**

```bash
uv run pytest tests/test_labels.py tests/test_query.py tests/test_cli.py -v
```
Expected: PASS.

Then prove an existing store picks the tables up rather than needing a migration:

```bash
export H=$(mktemp -d)
ONIGIRI_HOME=$H uv run oni add --kind project --title Auth --slug AUTH
sqlite3 $H/onigiri.db "DROP TABLE item_label; DROP TABLE note_label; DROP TABLE label;"
ONIGIRI_HOME=$H uv run oni label AUTH +bug
ONIGIRI_HOME=$H uv run oni ls --label bug --json
```
Expected: the last two commands succeed and the item is listed. Then `unset H`.

- [ ] **Step 9: Run the whole suite and commit**

```bash
uv run pytest
git add src/onigiri tests/test_labels.py
git commit -m "feat(labels): flat user-defined labels on items and notes"
```

---

### Task 2: Dependencies and the vendored frontend

**Files:**
- Modify: `pyproject.toml`
- Create: `src/onigiri/web/__init__.py`, `src/onigiri/web/static/vendor/*`, `src/onigiri/web/static/vendor/LICENSES`
- Test: `tests/test_web_assets.py`

This task adds no behavior. It exists on its own because "the first runtime
dependencies this project has ever had" is a decision a reviewer should be able
to approve or reject without it being tangled in a feature.

- [ ] **Step 1: Add the dependencies**

In `pyproject.toml`:

```toml
dependencies = [
    "fastapi>=0.115",
    "uvicorn>=0.30",
    "jinja2>=3.1",
]
```

**Not `fastapi[standard]`.** It pulls `sentry-sdk` and `fastapi-cloud-cli` —
telemetry and a commercial CLI — into a local-only app.

```bash
uv sync
uv run python -c "import fastapi, uvicorn, jinja2; print('ok')"
```

- [ ] **Step 2: Vendor the JavaScript**

Create `src/onigiri/web/static/vendor/` and download exactly these five files:

| File | Source | License |
|---|---|---|
| `sortable.min.js` | `https://cdn.jsdelivr.net/npm/sortablejs@1.15.6/Sortable.min.js` | MIT |
| `marked.min.js` | `https://cdn.jsdelivr.net/npm/marked@14.1.3/marked.min.js` | MIT |
| `vega.min.js` | `https://cdn.jsdelivr.net/npm/vega@5.30.0/build/vega.min.js` | BSD-3-Clause |
| `vega-lite.min.js` | `https://cdn.jsdelivr.net/npm/vega-lite@5.21.0/build/vega-lite.min.js` | BSD-3-Clause |
| `vega-embed.min.js` | `https://cdn.jsdelivr.net/npm/vega-embed@6.26.0/build/vega-embed.min.js` | BSD-3-Clause |

If a version is unavailable, take the nearest and record what you actually took.
**Leave the dist copyright headers intact** — Onigiri is MIT and must not
silently absorb someone else's notice.

Create `src/onigiri/web/static/vendor/LICENSES` recording, for each file, the
package, the exact version, the license, and the URL it came from.

- [ ] **Step 3: Write the test**

Create `tests/test_web_assets.py`:

```python
"""The app must work offline, so every asset it references is committed."""

from __future__ import annotations

from pathlib import Path

import pytest

VENDOR = Path(__file__).parent.parent / "src" / "onigiri" / "web" / "static" / "vendor"

REQUIRED = (
    "sortable.min.js",
    "marked.min.js",
    "vega.min.js",
    "vega-lite.min.js",
    "vega-embed.min.js",
)


@pytest.mark.parametrize("name", REQUIRED)
def test_the_vendored_file_is_present_and_not_a_stub(name: str) -> None:
    path = VENDOR / name
    assert path.is_file(), f"{name} is not vendored"
    assert path.stat().st_size > 2000, f"{name} looks like an error page"


@pytest.mark.parametrize("name", REQUIRED)
def test_every_vendored_file_is_recorded_in_licenses(name: str) -> None:
    # Onigiri is MIT. Vega is BSD-3 and requires its notice retained.
    assert name in (VENDOR / "LICENSES").read_text(encoding="utf-8")


def test_no_vendored_file_phones_home() -> None:
    # Plotly was disqualified for hard-fetching a CDN at render time. Nothing
    # here may reintroduce that.
    for name in REQUIRED:
        text = (VENDOR / name).read_text(encoding="utf-8", errors="ignore")
        assert "cdn.plot.ly" not in text
```

- [ ] **Step 4: Confirm the assets ship in the built wheel**

Hatchling is configured with `packages = ["src/onigiri"]`. Non-Python files
inside a package are easy to lose. Prove they are not:

```bash
uv build --wheel
python -c "
import pathlib, zipfile
w = sorted(pathlib.Path('dist').glob('*.whl'))[-1]
names = zipfile.ZipFile(w).namelist()
want = [n for n in names if 'static/vendor' in n]
print(f'{len(want)} vendored files in {w.name}')
assert len(want) >= 6, names[:40]
"
rm -rf dist
```
Expected: at least 6 (five JS files plus `LICENSES`). If the wheel is missing
them, add `[tool.hatch.build.targets.wheel.force-include]` or an `artifacts`
entry until it does not, and say so in your report.

- [ ] **Step 5: Run the suite and commit**

```bash
uv run pytest
git add pyproject.toml uv.lock src/onigiri/web tests/test_web_assets.py
git commit -m "build: add fastapi, uvicorn, jinja2 and vendor the frontend assets"
```

---

### Task 3: The app skeleton and `oni serve`

**Files:**
- Create: `src/onigiri/web/app.py`, `src/onigiri/web/templates/base.html`, `src/onigiri/web/static/app.css`
- Modify: `src/onigiri/cli.py`
- Create: `tests/test_web_app.py`

**Interfaces produced:**
- `app.create_app() -> fastapi.FastAPI`
- `app.get_conn()` / `app.get_writable_conn()` — FastAPI dependencies yielding a per-request connection.
- `app.templates` — the configured `Jinja2Templates`.
- `app.serve(*, host: str, port: int) -> None`
- `app.HostGuard` middleware.

**The Host guard is not optional.** A server on `127.0.0.1` that mutates data is
reachable from any web page the user visits, via DNS rebinding: the attacker
serves a hostname that resolves to their address, then re-resolves it to
`127.0.0.1`, and the browser happily sends requests with *their* hostname in the
`Host` header. Checking that `Host` is a loopback name is the standard defence
and costs ten lines. There is no auth because there is no account — loopback plus
this check is the whole security model, and `docs/web.md` says so plainly.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_web_app.py`:

```python
"""The app is exercised through fastapi's TestClient, which needs no socket."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from onigiri import db, items
from onigiri.web import app as web_app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("ONIGIRI_HOME", str(tmp_path))
    conn = db.connect(tmp_path / "onigiri.db")
    db.init_schema(conn)
    items.create_item(conn, kind="project", title="Auth", project_slug="AUTH")
    conn.close()
    return TestClient(web_app.create_app())


def test_the_index_renders(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "AUTH" in response.text


def test_static_assets_are_served(client: TestClient) -> None:
    assert client.get("/static/vendor/sortable.min.js").status_code == 200


def test_a_non_loopback_host_header_is_refused(client: TestClient) -> None:
    # DNS rebinding: an attacker's page re-resolves its own hostname to
    # 127.0.0.1, so the request arrives with their Host header.
    response = client.get("/", headers={"Host": "evil.example.com"})
    assert response.status_code == 421


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "127.0.0.1:8766",
                                  "localhost:8766", "[::1]:8766"])
def test_loopback_host_headers_are_accepted(client: TestClient, host: str) -> None:
    assert client.get("/", headers={"Host": host}).status_code == 200


def test_serve_refuses_a_routable_bind(tmp_path: Path) -> None:
    # Same stance as ics.serve: a routable bind publishes your task titles at
    # a guessable address.
    with pytest.raises(ValueError, match="loopback"):
        web_app.serve(host="0.0.0.0", port=0)


def test_each_request_gets_its_own_connection(client: TestClient) -> None:
    # A sqlite3 connection belongs to its creating thread and FastAPI runs sync
    # endpoints in a threadpool, so a shared one is a latent ProgrammingError.
    assert client.get("/").status_code == 200
    assert client.get("/").status_code == 200
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_web_app.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'onigiri.web.app'`

- [ ] **Step 3: Implement `app.py`**

Create `src/onigiri/web/app.py`:

```python
"""The web UI — server-rendered, loopback only, no build step.

There is no authentication because there is no account: the security model is
a loopback bind plus the Host check below. Both are load-bearing. A localhost
server that mutates data is reachable from any page the user visits via DNS
rebinding — the attacker's hostname re-resolves to 127.0.0.1 and the browser
sends the request with the attacker's Host header — so refusing a non-loopback
Host is what makes "it's only on localhost" actually true.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware

from onigiri import config, db, ics

HERE = Path(__file__).parent
TEMPLATES = HERE / "templates"
STATIC = HERE / "static"

#: Host header values that mean "this machine". Ports are stripped before the
#: comparison, so 127.0.0.1:8766 and [::1]:8766 both pass.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]", ""})

templates = Jinja2Templates(directory=str(TEMPLATES))


def _hostname(header: str) -> str:
    """Strip the port from a Host header, IPv6 brackets included."""
    host = header.strip().lower()
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.rsplit(":", 1)[0] if ":" in host else host


class HostGuard(BaseHTTPMiddleware):
    """Refuse any request whose Host header is not this machine."""

    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        if _hostname(request.headers.get("host", "")) not in LOOPBACK_HOSTS:
            return PlainTextResponse(
                "Onigiri serves 127.0.0.1 only. This request arrived with a "
                "different Host header, which is what a DNS-rebinding attack "
                "looks like.",
                status_code=421,
            )
        return await call_next(request)


def get_conn() -> Iterator[sqlite3.Connection]:
    """A read-only connection for the life of one request."""
    conn = db.connect(config.db_path(), read_only=True)
    try:
        yield conn
    finally:
        conn.close()


def get_writable_conn() -> Iterator[sqlite3.Connection]:
    """A read-write connection for the life of one request.

    Separate from :func:`get_conn` so a GET route cannot write by accident —
    the route's own signature declares which it needs.
    """
    conn = db.connect(config.db_path())
    try:
        yield conn
    finally:
        conn.close()


def create_app() -> FastAPI:
    """Build the app. Import-time side effects would break the CLI's startup."""
    from onigiri.web import api, views

    application = FastAPI(title="Onigiri", docs_url="/api/docs")
    application.add_middleware(HostGuard)
    application.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
    application.include_router(views.router)
    application.include_router(api.router)
    return application


def serve(*, host: str = ics.HOST, port: int = 8766) -> None:
    """Run the UI.

    Raises:
        ValueError: ``host`` is routable. Same refusal as :func:`ics.serve` —
            a routable bind publishes your task titles at a guessable address.
    """
    if host not in ics.LOOPBACK:
        raise ValueError(
            f"refusing to bind {host!r}: the web UI serves loopback only"
            f" ({', '.join(sorted(ics.LOOPBACK))})"
        )
    db.init_schema(db.connect(config.db_path()))
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")
```

- [ ] **Step 4: Write `base.html` and `app.css`**

`src/onigiri/web/templates/base.html`:

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{% block title %}Onigiri{% endblock %}</title>
  <link rel="stylesheet" href="/static/app.css">
</head>
<body>
  <nav>
    <a href="/">Summary</a>
    <a href="/table">Table</a>
    <a href="/board">Board</a>
    <a href="/notes">Notes</a>
    <a href="/charts">Charts</a>
    <form action="/table" method="get" class="search">
      <input type="search" name="q" placeholder="Search" value="{{ q or '' }}">
    </form>
  </nav>
  <main>
    <div id="toast" role="status" aria-live="polite" hidden></div>
    {% block content %}{% endblock %}
  </main>
  <script src="/static/app.js"></script>
  {% block scripts %}{% endblock %}
</body>
</html>
```

`app.css` is yours to write: a readable single-column layout, a `.board` flex
row of `.column`s, `.card`, `.label` chips, `.red` for a failing test, and
`#toast` fixed at the bottom. Use CSS custom properties for colour — Task 9
reads them at runtime so the stylesheet is the only place colour is defined.
Support `prefers-color-scheme`.

- [ ] **Step 5: Add `oni serve`**

In `_build_parser`:

```python
    sv = sub.add_parser("serve", parents=[common], help="the web UI, loopback only")
    sv.add_argument("--port", type=int, default=8766)
```

Dispatch:

```python
        case "serve":
            from onigiri.web import app as web_app

            print(f"http://127.0.0.1:{args.port}/", file=sys.stderr)
            web_app.serve(port=args.port)
            return 0
```

The import is local: `oni add` must not pay for importing FastAPI.

- [ ] **Step 6: Verify the import cost**

```bash
uv run python -X importtime -c "from onigiri import cli; cli.main(['--help'])" 2>&1 \
  | grep -c fastapi
```
Expected: `0`. If FastAPI is imported for `oni --help`, the local import moved.

- [ ] **Step 7: Run the suite and commit**

```bash
uv run pytest
git add src/onigiri tests/test_web_app.py
git commit -m "feat(web): app skeleton, host guard, and oni serve"
```

---

### Task 4: The table view

**Files:**
- Create: `src/onigiri/web/views.py`, `src/onigiri/web/templates/table.html`
- Test: `tests/test_web_views.py`

This is the primary surface — the Confluence/Notion-shaped grid, not a graph.
`GET /table` takes `status`, `kind`, `label`, `test`, `under`, and `q` as query
parameters and maps them onto `query.list_items` and `search.search`. When `q`
is present, results come from `search.search` and the other filters narrow it in
Python; otherwise it is one `list_items` call.

Each row: key (linking to `/item/{key}`), kind, status, test status, labels,
due, title. Sorting is by clicking a column header, which re-requests with a
`sort` parameter — no client-side table library.

Tests must cover: an unfiltered render lists everything; each filter narrows;
filters compose; `q` searches; an empty result renders an empty state rather
than a broken table; and **a title containing `<script>` is escaped in the
output**, which is the one that matters.

- [ ] **Step 1: Write the failing tests, including the escaping one**

```python
def test_a_hostile_title_is_escaped(client: TestClient, store: sqlite3.Connection) -> None:
    items.create_item(
        store, kind="task", title="<script>alert(1)</script>", parent_key="AUTH")
    body = client.get("/table").text
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body
```

- [ ] **Step 2–5:** run them red, implement `views.py`'s `/` and `/table` routes plus `table.html`, run them green, commit.

```bash
git commit -m "feat(web): the table view"
```

---

### Task 5: The item view

**Files:**
- Modify: `src/onigiri/web/views.py`, `src/onigiri/events.py`
- Create: `src/onigiri/web/templates/item.html`
- Test: `tests/test_web_views.py`, `tests/test_events.py`

`GET /item/{key}` renders one item: title, body (rendered with `marked`),
parent chain, children, labels, test target and status, and its **event
history** — newest first, showing field, old, new, actor, and timestamp. The
history is what makes the human/agent attribution visible, which is the reason
the event table exists.

`events` has no by-key read — `events.since(conn, ts)` takes a timestamp, not a
key — so this task adds one, beside it rather than as a raw `SELECT` in a route:

```python
def for_item(
    conn: sqlite3.Connection, key: str, *, limit: int = 200
) -> list[Event]:
    """One item's history, newest first.

    ``(item_key, ts)`` is already indexed, because this is the query the
    history view and the digest both want.
    """
    return [
        Event.from_row(r)
        for r in conn.execute(
            "SELECT * FROM event WHERE item_key = ? ORDER BY ts DESC, id DESC"
            " LIMIT ?",
            (key, limit),
        )
    ]
```

A missing key renders a 404 page, not a traceback.

- [ ] Write tests (renders, shows children, shows history including an
  `agent:` actor, 404 on unknown key), run red, implement, run green, commit.

```bash
git commit -m "feat(web): the item view with its event history"
```

---

### Task 6: The board, and the Done gate in a browser

**Files:**
- Create: `src/onigiri/web/api.py`, `src/onigiri/web/templates/board.html`
- Modify: `src/onigiri/web/views.py`, `src/onigiri/web/static/app.js`
- Test: `tests/test_web_api.py`

**This is the task the whole plan is for.** `GET /board` renders columns by
status, scoped to an epic or story via `?under=KEY`. Sortable handles the drag;
on drop the page POSTs to `/api/items/{key}/move`.

**Interfaces produced:**

```python
class Move(BaseModel):
    status: str
    after: str | None = None    # key of the card above the drop point
    before: str | None = None   # key of the card below it
```

`POST /api/items/{key}/move` resolves the neighbours' positions, sets the new
position to their midpoint (or `after + 1` / `before - 1` at the ends), and calls
`items.update_item(conn, key, status=..., position=..., actor="human")`. One
service call, so the event rows and the gate come for free.

Responses:

| Outcome | Status | Body |
|---|---|---|
| Moved | 200 | the updated item |
| Test not green and status is `done` | **409** | `{"error": "<the DoneGateError message>"}` |
| Unknown key | 404 | `{"error": ...}` |
| Unknown status | 422 | Pydantic's field error |

`app.js` catches the 409, shows the message in `#toast`, and **puts the card
back where it came from**. A card that stays in Done while the database says
backlog is the two-sources-of-truth failure this project exists to avoid.

Position uses float midpoints. `# ponytail: float midpoints, ~50 inserts between
the same pair before precision runs out; renumber the column if that ever
happens.`

- [ ] **Step 1: Write the failing tests**

```python
def test_dragging_a_card_moves_it(client, store) -> None: ...
def test_dropping_between_two_cards_lands_between_them(client, store) -> None: ...
def test_dropping_at_the_top_and_bottom_of_a_column(client, store) -> None: ...

def test_the_done_gate_refuses_a_red_task_with_409(client, store) -> None:
    items.update_item(store, "AUTH-1", test_target="tests/t.py::x", test_status="red")
    response = client.post("/api/items/AUTH-1/move", json={"status": "done"})
    assert response.status_code == 409
    assert "test" in response.json()["error"].lower()
    assert items.get_item(store, "AUTH-1").status != "done"

def test_an_unknown_key_is_404(client) -> None: ...
def test_an_unknown_status_is_422(client) -> None: ...
def test_a_move_writes_an_event_attributed_to_the_browser(client, store) -> None: ...
```

- [ ] **Steps 2–6:** run red, implement `api.py`, `board.html`, and the `app.js`
  drag handler, run green, then **drive it in a real browser** with the
  `chrome-devtools-axi` skill: drag a card between columns, confirm with
  `oni show KEY --json` that the write landed, then drag a red task to Done and
  confirm the toast appears and the card snaps back.

```bash
git commit -m "feat(web): the board, with the Done gate enforced in the browser"
```

---

### Task 7: The notes view

**Files:**
- Modify: `src/onigiri/web/views.py`, `src/onigiri/web/api.py`
- Create: `src/onigiri/web/templates/notes.html`
- Test: `tests/test_web_views.py`, `tests/test_web_api.py`

`GET /notes` lists notes filterable by kind and label. `GET /notes/{slug}` opens
one in a `textarea` with a `marked`-rendered preview beside it. `POST
/api/notes/{slug}` saves through `docs.update_note`.

**The storage format is the edit format.** Markdown in, markdown out, no
round-trip through a rich-text model to lose fidelity in — which is also what
keeps the door open to a real WYSIWYG later.

`marked` renders untrusted note bodies, so the preview must be inserted in a way
that cannot execute script: call `marked.parse` with its default sanitizer
disabled *and* insert into a container you have not given script permissions, or
render server-side. **Choose one and write down which**, because "it's only my
own notes" stops being true the moment a voice capture writes one.

- [ ] Write tests (list, filter by kind and label, open, save, save writes an
  event, a note body containing `<img onerror=...>` does not execute), run red,
  implement, run green, commit.

```bash
git commit -m "feat(web): notes with a markdown editor and preview"
```

---

### Task 8: The summary view

**Files:**
- Modify: `src/onigiri/web/views.py`
- Create: `src/onigiri/web/templates/summary.html`
- Test: `tests/test_web_views.py`

`GET /` is the executive view: every project with rollup counts by status, what
is red, what is due this week, what is unfiled. Built from `query.list_items`,
`query.unfiled`, and `brief.build_brief` — all of which already exist and are
already tested, so this task is composition, not new logic.

Goals appear here with their `advances` links resolved, because
`link(epic —advances→ goal)` is what turns a list of boards into progress toward
outcomes (spec §4.5).

- [ ] Write tests (rollups count correctly, red items surface, a due item
  surfaces, unfiled surfaces, an empty store renders), run red, implement,
  run green, commit.

```bash
git commit -m "feat(web): the summary view"
```

---

### Task 9: Charts

**Files:**
- Create: `src/onigiri/web/charts.py`, `src/onigiri/web/templates/charts.html`
- Modify: `src/onigiri/web/views.py`
- Test: `tests/test_charts.py`

**Interfaces produced:**
- `charts.ChartError(Exception)`
- `charts.load(directory: Path) -> list[ChartConfig]`
- `charts.render(conn_path: Path, cfg: ChartConfig, params: dict) -> dict` — the Vega-Lite spec
- `charts.MARKS: frozenset[str]` — the allowlist

A chart is a TOML file in `~/.config/onigiri/charts/`. Ship three: cycle time by
actor, throughput per week, and time in red. The mapper is nearly a pass-through
because Vega-Lite's `encoding` object *is* the config format.

**Four things that are load-bearing, each with a test:**

1. **User SQL in a config file is a trust boundary, and the guard is not a
   regex.** Open the database read-only — `sqlite3.connect("file:...?mode=ro",
   uri=True)`, which `db.connect(read_only=True)` already does — so `INSERT`,
   `UPDATE`, `DELETE`, and `ATTACH` are refused by SQLite itself. Plus: `mark`
   must be in `MARKS`, and every `encoding.*.field` must appear in the result's
   column set. That produces better errors than schema validation, because it
   validates against Onigiri's vocabulary rather than Vega-Lite's.
2. **Date-only strings shift every daily bucket back one day.** ECMAScript parses
   a date-only ISO string as *UTC* midnight, so `new Date("2026-08-01").getDate()`
   is `31` in `America/Denver`. Emit `2026-08-01T00:00:00`, and **test it with
   `TZ=America/Denver`** so the bug cannot come back.
3. **Script order is load-bearing:** `vega` → `vega-lite` → `vega-embed`.
   vega-lite reads `window.vega` and vega-embed reads both; wrong order gives
   `mr.compile is not a function`. Assert the order in the rendered HTML.
4. **The theme is vega-embed's third argument, never part of the spec.** Read the
   CSS custom properties at runtime so the stylesheet stays the only definition
   of colour; on a theme flip call `view.finalize()` and re-embed.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_chart_config_becomes_a_vega_lite_spec(tmp_path) -> None: ...
def test_an_unknown_mark_is_refused(tmp_path) -> None: ...
def test_a_field_absent_from_the_result_is_refused(tmp_path) -> None: ...

def test_chart_sql_cannot_write(tmp_path, conn) -> None:
    # The guard is the read-only connection, not a regex on the SQL string.
    for statement in ("INSERT INTO item (key) VALUES ('X')",
                      "UPDATE item SET title = 'x'",
                      "DELETE FROM item",
                      "ATTACH DATABASE '/tmp/x.db' AS x"):
        with pytest.raises(ChartError):
            charts.render(path, _cfg(sql=statement), {})

def test_daily_buckets_serialize_as_local_midnight(monkeypatch) -> None:
    # Run under a non-UTC zone: date-only ISO parses as UTC midnight in JS,
    # rendering every bar a day early in America/Denver.
    monkeypatch.setenv("TZ", "America/Denver")
    ...
    assert spec["data"]["values"][0]["day"] == "2026-08-01T00:00:00"

def test_the_vega_scripts_load_in_dependency_order(client) -> None:
    body = client.get("/charts").text
    assert body.index("vega.min.js") < body.index("vega-lite.min.js") \
        < body.index("vega-embed.min.js")

def test_a_chart_is_embedded_as_json_not_executable_js(client) -> None:
    body = client.get("/charts").text
    assert 'type="application/json"' in body
```

- [ ] **Steps 2–5:** run red, implement, run green, commit.

```bash
git commit -m "feat(web): charts from TOML configs over a read-only connection"
```

---

### Task 10: Documentation

**Files:**
- Create: `docs/web.md`
- Modify: `README.md`, `CLAUDE.md`, `docs/spec.md`

`docs/web.md` covers: starting it, the five views, **the security model stated
plainly** (loopback bind plus Host guard, no auth because no account, and what
that means if you are on a shared machine), the label vocabulary, and how to
write a chart TOML with a worked example.

Record the two spec deviations in `docs/spec.md` itself — the polars omission at
§11 and the server-side ordering at §7 — the way the routines plan amended §8
rather than leaving the spec and the code disagreeing.

`AGENTS.md` is a symlink to `CLAUDE.md` and CI asserts `diff -q CLAUDE.md
AGENTS.md`. Edit `CLAUDE.md` only.

- [ ] Write the docs, verify every command in them actually runs, then:

```bash
uv run pytest
diff -q CLAUDE.md AGENTS.md
git commit -m "docs(web): the UI, its security model, and writing a chart"
```

---

## Verification

Per task: `uv run pytest` — 80% floor, currently 96%.

End to end, in a real browser (use the `chrome-devtools-axi` skill):

```bash
uv run oni serve --port 8766
```

- Every view renders and the nav works.
- Drag a card between columns, then `oni show KEY --json` shows the new status —
  proving the browser and the CLI write through the same funnel.
- Drag a task whose test is red into Done: a toast carries the gate's message and
  the card returns to its column. Then `oni show KEY --json` confirms the status
  never changed.
- Add a label in the UI, then `oni ls --label <name> --json` finds it.
- Charts render, and a burndown's daily buckets are correct under
  `TZ=America/Denver`.
- Kill the network and reload: everything still works, because nothing is fetched
  from a CDN.

Then the security checks, which are the ones worth doing by hand:

```bash
curl -s -o /dev/null -w '%{http_code}\n' -H 'Host: evil.example.com' http://127.0.0.1:8766/
uv run python -c "from onigiri.web import app; app.serve(host='0.0.0.0', port=8766)"
```
Expected: `421`, then a `ValueError` refusing the routable bind.

## Deferred

The voice tagger — rules against the label vocabulary, then an optional local
GGUF via `llama-completion` — now has a vocabulary to tag against and is the
obvious next plan. Also deferred, per spec §16: semantic search, the graph view,
multi-machine sync, a WYSIWYG editor, and cross-project epics.
