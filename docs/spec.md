# Onigiri — Design Spec

> **Status notice (2026-09-01):** The inbox and voice sections in this
> historical specification are superseded by the approved core-record
> separation design. Core now contains parented project work, standalone
> notes, and goals; voice parsing belongs to the separate `onigiri-voice`
> project. The sections below remain as historical rationale and are not a
> description of current behavior.

**Date:** 2026-08-03
**Status:** draft, pending review
**License:** MIT
**Repo:** new, `tanner-k/onigiri` (this spec moves there once the repo exists)
**CLI:** `oni` · **PyPI distribution:** `onigiri-cli`

---

## 1. What Onigiri is

A local-first planning and tracking system designed to be operated by a human and an
LLM agent at the same time, over one store, with no sync layer between them.

The metaphor: discrete pieces of work are gathered, shaped, and held together into
something complete and portable.

**The thesis, in one sentence:** a task cannot be marked done until its test is green,
and an agent can read, plan, and close that loop through a CLI without ever reading a
file by hand.

### Why this exists rather than adopting an existing tool

Boards and wiki-notes are a solved problem. Trilium, Vikunja, Plane, Huly, AppFlowy,
and Leantime all ship mature versions of that half, and this project does not try to
beat them on it. Research for this design concluded, independently and unprompted:

> Nothing on this list is designed to be co-edited by a human UI and an LLM agent at
> the same time. If something new gets built, that is the thing worth building — an
> agent-facing layer — not another board renderer.

So the effort goes into three things nobody else has built:

1. **The test gate.** A task carries a test target; the system runs it; the card cannot
   close while it is red.
2. **An agent CLI** that returns structured answers in one call, instead of an agent
   burning tokens grepping markdown.
3. **Routines** — a morning brief, an end-of-day digest, and voice capture — that run
   unattended and push to your phone.

The UI is deliberately thin. It is a viewer and a drag surface, not the product.

---

## 2. Non-goals

Explicitly out of scope for v1. Each of these is a decision, not an oversight.

| Not building | Why |
|---|---|
| Multi-user, auth, permissions | Single user. Adding it later is a schema change, not a rewrite. |
| Cloud sync, hosted service | Local-first is the point. |
| Windows / Linux support | macOS first. The automation layer is macOS-specific; the core is portable when someone wants it. |
| WYSIWYG block editor | Markdown in a `textarea` with preview. Storage format = edit format = no round-trip loss. |
| Semantic / vector search | FTS5 first. Add `sqlite-vec` when a real search demonstrably fails, not before. |
| Network graph view | Deferred to v2. The `link` table (§4.6) already backs it, so it becomes a query plus a canvas rather than new modelling. |
| Per-board custom status workflows | One global status enum. Per-board workflows are the complexity bomb that Linear and Plane both regret. |
| Real-time collaborative editing | Single user, single machine. |
| Mobile app | The phone receives push notifications and subscribes to a calendar. That is the mobile story. |

---

## 3. Architecture

```
                    ┌──────────────────────────────┐
   you ───────────► │  web UI (FastAPI + Jinja2)   │
                    │  board · table · notes       │
                    └───────────────┬──────────────┘
                                    │
   agent ─────────► ┌───────────────▼──────────────┐
   (Claude Code,    │      oni  (CLI, --json)      │
    Codex, Cursor)  └───────────────┬──────────────┘
                                    │
   launchd ───────► ┌───────────────▼──────────────┐
   (routines)       │   core  (Python, stdlib+)    │
                    └───────────────┬──────────────┘
                                    │
                    ┌───────────────▼──────────────┐
                    │  SQLite  (WAL, STRICT, FK)   │  ← single source of truth
                    │  + FTS5                      │
                    └──────────────────────────────┘
                                    │
                    derived, one-directional, disposable
                    ├─► markdown export  (git-versioned, human reading)
                    ├─► .ics             (calendar subscription)
                    └─► polars           (reports, charts)
```

**One store, three surfaces.** The UI, the CLI, and the routines all talk to the same
SQLite file. There is no synchronization, because there is nothing to synchronize.

### The derived-artifact invariant

Everything downstream of SQLite is a build artifact:

> **Deleting any derived artifact must be a rebuild, never data loss.**

Markdown export, the `.ics` file, the FTS index, and every report can be regenerated
from the database. Nothing reads them back. This is the invariant that prevents the
two-sources-of-truth failure — where a checklist is `[x]` on disk and `[ ]` in the DB,
and a dispatcher loops forever re-running completed work.

### Stack, with reasoning

| Layer | Choice | Why |
|---|---|---|
| Store | SQLite, stdlib `sqlite3` | ACID, WAL, FK cascades, FTS5, zero dependencies. Measured: moving one card is 1.26 ms vs 14.5 ms for a dataframe+parquet rewrite, and the dataframe path silently loses concurrent writes. |
| Reporting | polars | `pl.read_database()` over query results. Rolling windows and reshaping, which SQL is clumsy at. Read-only, derived, never in the write path. |
| Archive | parquet | Periodic snapshots of the event table for long-horizon analytics. |
| API/UI | FastAPI + uvicorn (bare) | ~10 packages, free `/docs`, Pydantic validation at the HTTP boundary. **Not** `fastapi[standard]` — that pulls in `sentry-sdk` and `fastapi-cloud-cli`, i.e. telemetry and a commercial CLI, into a local-only app. |
| Templating | Jinja2 | Server-rendered. No build step. |
| Drag-and-drop | vendored `Sortable.min.js` | MIT, zero dependencies, 15 kB gzip, self-contained UMD, stable API since 2019. `dnd-kit` is mid-rewrite (frozen v6 vs pre-1.0 v0.5); `react-beautiful-dnd` is deprecated. |
| Markdown render | vendored `marked.min.js` | MIT, zero dependencies, 12 kB gzip. |
| Charts | vendored Vega + Vega-Lite + vega-embed | BSD-3, 272 kB gzip, fetched once. A chart is pure JSON, which is the customization seam. Adds **zero** Python packages. |
| Transcription | `parakeet-mlx` (default) | Better English WER than whisper-large-v3 at ~10× throughput, 0.9 GB measured RSS, CC-BY-4.0, no torch. Optional — the app runs without it. |
| Config parsing | stdlib `tomllib` | No dependency. |
| Tests | pytest | The project's own suite. |

**No node_modules. No bundler. No frontend framework.** JS assets are vendored files
committed to the repo, served from `/static`. The app is fully functional offline.

---

## 4. Data model

Four tables plus two FTS indexes and two join tables. `STRICT` on every table,
`PRAGMA foreign_keys = ON` on every connection (SQLite defaults it **off**, per
connection — the cascade guarantee silently does not exist otherwise).

### 4.1 `repo` — projects on disk

```sql
CREATE TABLE repo (
  id        INTEGER PRIMARY KEY,
  identity  TEXT UNIQUE NOT NULL,   -- `git remote get-url origin`, else absolute path
  path      TEXT NOT NULL,          -- absolute path on this machine
  added_at  TEXT NOT NULL
) STRICT;
```

Identity is derived from the git remote so nothing has to be written into the managed
repo. Path is machine-local and may change; identity does not.

### 4.2 `item` — the work hierarchy

One table, four kinds. Project → Epic → Story → Task.

```sql
CREATE TABLE item (
  id           INTEGER PRIMARY KEY,
  key          TEXT UNIQUE NOT NULL,     -- 'AUTH', 'AUTH-7' — immutable, never reused
  kind         TEXT NOT NULL CHECK (kind IN ('project','epic','story','task')),
  parent_id    INTEGER REFERENCES item(id) ON DELETE CASCADE,
  path         TEXT NOT NULL,            -- 'AUTH/AUTH-1/AUTH-7/AUTH-42' — derived
  repo_id      INTEGER REFERENCES repo(id),  -- set on project rows; inherited by lookup
  title        TEXT NOT NULL,
  body         TEXT NOT NULL DEFAULT '', -- markdown: spec on a story, notes on a task
  type         TEXT,                     -- feature|fix|chore|spike|docs
  status       TEXT NOT NULL DEFAULT 'backlog'
               CHECK (status IN ('backlog','working','waiting','done','dropped')),
  test_target  TEXT,                     -- 'tests/test_auth.py::test_login' — NOT a command
  test_status  TEXT NOT NULL DEFAULT 'none'
               CHECK (test_status IN ('none','red','green')),
  test_ran_at  TEXT,
  priority     INTEGER NOT NULL DEFAULT 0,
  position     REAL NOT NULL DEFAULT 0,  -- order within its status column
  due          TEXT,                     -- ISO date; drives .ics export
  created_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL,
  done_at      TEXT
) STRICT;

CREATE INDEX item_parent  ON item(parent_id);
CREATE INDEX item_path    ON item(path);
CREATE INDEX item_status  ON item(status);
CREATE INDEX item_test    ON item(test_status) WHERE test_status = 'red';
```

**Why one table and not four.** The morning brief — "everything red across all
projects" — is `WHERE test_status='red'`, not a four-way UNION. One FTS index instead
of four. One CLI code path, so an agent does not have to know which table a thing lives
in before it can ask about it. Adding a fifth level, or relabelling the existing four,
becomes config rather than a migration. The cost is nullable columns on rows that do
not use them; SQLite does not store NULL padding, so this is free.

**Why not a table per epic.** Tables are for kinds of things, rows are for things. A
table per epic means 20 projects × 5 releases = 100 tables, a UNION over tables
discovered at runtime for every cross-cutting query, and 100 `ALTER`s to add one field.

**`key` is immutable and never reused.** Format: project keys are a short uppercase
slug (`AUTH`); everything below is `AUTH-<n>` with `n` monotonic within the project and
allocated one past the highest ever issued, including retired ones. This is ported
directly from the existing `tasks_sync.py` allocation rule, which exists because
reissuing an id silently reattaches history to the wrong thing.

**`path` is a denormalized chain of keys.** It makes "everything under this project" a
`WHERE path LIKE 'AUTH/%'` instead of a recursive CTE, and it gives an agent full
lineage in the row it already fetched. It is rewritten for the subtree on a move.

> `onigiri:` `path` is denormalized — a move rewrites every descendant row. Fine at
> personal scale (tens of rows per move). If a move ever touches thousands, replace the
> `LIKE` queries with a `WITH RECURSIVE` CTE over `parent_id` and drop the column.

**Hierarchy is enforced by the schema, not by application code.** A `CHECK` cannot
subquery in SQLite, so a trigger does it:

```sql
CREATE TRIGGER item_hierarchy_ins BEFORE INSERT ON item
BEGIN
  SELECT RAISE(ABORT, 'invalid parent for kind')
  WHERE NOT (
       (NEW.kind = 'project' AND NEW.parent_id IS NULL)
    OR (NEW.kind = 'epic'    AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'project')
    OR (NEW.kind = 'story'   AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'epic')
    OR (NEW.kind = 'task'    AND (SELECT kind FROM item WHERE id = NEW.parent_id) = 'story')
  );
END;
-- matching BEFORE UPDATE trigger, same predicate
```

**Status is one global enum** — `backlog · working · waiting · done · dropped` — ported
from the existing ledger vocabulary. For one user, per-board workflows are pure cost:
every cross-board view needs a mapping layer and every rollup has to answer "is
`Reviewing` on board A done or not?"

**Semantic of the levels.** Project = a repo/product. Epic = a release or version.
Story = a feature. Task = a unit of work, ideally with a test.

**Ordering** is a `REAL` position set to the midpoint of its neighbours on drop, so a
reorder writes one row rather than renumbering the lane.

> `onigiri:` float midpoints degrade after roughly 50 insertions into the same gap.
> Renormalize the column for that status group when the gap underflows.

### 4.3 `note` — the document layer

Notes are documents, not units of work. They have no status, no test, no position in a
board. Keeping them out of `item` avoids putting five NULL columns on every note and a
special case in the hierarchy trigger.

```sql
CREATE TABLE note (
  id          INTEGER PRIMARY KEY,
  slug        TEXT UNIQUE NOT NULL,
  title       TEXT NOT NULL,
  body        TEXT NOT NULL DEFAULT '',   -- markdown
  kind        TEXT,                       -- idea|spec|decision|reference|meeting|log
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
) STRICT;

CREATE TABLE note_item (
  note_id  INTEGER NOT NULL REFERENCES note(id) ON DELETE CASCADE,
  item_id  INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  PRIMARY KEY (note_id, item_id)
) STRICT;
```

The brainstorming surface is `note` rows with `kind='idea'`. No new machinery.

### 4.4 `label` — your taxonomy

```sql
CREATE TABLE label (
  id    INTEGER PRIMARY KEY,
  name  TEXT UNIQUE NOT NULL,
  color TEXT
) STRICT;

CREATE TABLE item_label (
  item_id  INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  label_id INTEGER NOT NULL REFERENCES label(id) ON DELETE CASCADE,
  PRIMARY KEY (item_id, label_id)
) STRICT;

CREATE TABLE note_label (
  note_id  INTEGER NOT NULL REFERENCES note(id) ON DELETE CASCADE,
  label_id INTEGER NOT NULL REFERENCES label(id) ON DELETE CASCADE,
  PRIMARY KEY (note_id, label_id)
) STRICT;
```

Labels are flat and user-defined. The hierarchy already provides structure; a second
tree in the labels would be two organizing systems competing.

### 4.5 `goal` — outcomes work serves

A goal has a target date, a measure, and a status, so it is more than a note. It is not
*work*, so it does not belong on the project→epic→story→task ladder. Own table, reached
through `link`.

```sql
CREATE TABLE goal (
  id          INTEGER PRIMARY KEY,
  slug        TEXT UNIQUE NOT NULL,
  title       TEXT NOT NULL,
  body        TEXT NOT NULL DEFAULT '',
  measure     TEXT,                    -- how you know it's met, in prose
  target      TEXT,                    -- ISO date
  status      TEXT NOT NULL DEFAULT 'active'
              CHECK (status IN ('active','met','missed','abandoned')),
  triaged_at  TEXT,
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
) STRICT;
```

Goals are what make the summary page an *executive* view rather than a list of boards:
`link(epic —advances→ goal)` turns it into progress toward outcomes.

### 4.6 `link` — relationships across types

```sql
CREATE TABLE link (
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

CREATE INDEX link_src ON link(src_type, src_id);
CREATE INDEX link_dst ON link(dst_type, dst_id);
```

**The predicate list is closed on purpose.** An agent that can invent predicates will,
and then `relates_to`, `related-to`, `is_related`, and `refs` all mean the same thing
and no query finds all four. This is the lesson already recorded in the old repo's
`docs/contracts/predicate-registry.md`. Widening the list is a deliberate migration.

**Honest cost: polymorphic references cannot have foreign keys**, so there is no
cascade. One `AFTER DELETE` trigger per source table sweeps links pointing either way:

```sql
CREATE TRIGGER link_gc_item AFTER DELETE ON item
BEGIN
  DELETE FROM link
   WHERE (src_type = 'item' AND src_id = OLD.id)
      OR (dst_type = 'item' AND dst_id = OLD.id);
END;
-- identical triggers for note and goal
```

Three triggers in the schema, rather than cleanup code every caller must remember.
This table is also what the deferred graph view will read; it is not built for the
graph, but the graph gets it free.

### 4.7 `event` — append-only telemetry

```sql
CREATE TABLE event (
  id        INTEGER PRIMARY KEY,
  ts        TEXT NOT NULL,
  item_key  TEXT,                -- NULL for note events
  note_slug TEXT,
  field     TEXT NOT NULL,       -- 'created'|'status'|'test_status'|'moved'|'title'|...
  old       TEXT,
  new       TEXT,
  actor     TEXT NOT NULL        -- 'human' | 'agent:claude' | 'system'
) STRICT;

CREATE INDEX event_ts   ON event(ts);
CREATE INDEX event_item ON event(item_key, ts);
```

**Never update tracking columns; append events and derive.** Cycle time, lead time,
weekly throughput, how long tests sit red, and burndown per epic all come out of this
table. The end-of-day digest is `WHERE ts > date('now','-1 day')`.

`actor` gives attribution nobody else tracks: *the agent wrote 40 tasks this week, you
wrote 6, 31 of the agent's went green first try.* That is the number that says whether
the system is working.

Every mutation goes through one `record()` helper that writes the row and the event in
the same transaction. No caller writes to `item` directly.

### 4.8 Full-text search

```sql
CREATE VIRTUAL TABLE item_fts USING fts5(
  title, body, key UNINDEXED,
  content='item', content_rowid='id', tokenize='porter unicode61'
);
CREATE VIRTUAL TABLE note_fts USING fts5(
  title, body, slug UNINDEXED,
  content='note', content_rowid='id', tokenize='porter unicode61'
);
```

External-content tables, so text is not duplicated. **Three sync triggers each**
(INSERT/UPDATE/DELETE) — external-content FTS drifts silently if any are skipped.

`rank` gives BM25 ordering free; `snippet()` gives result highlighting free. Verified
present on the target machine: FTS5, porter, trigram, JSON1, STRICT, WAL all compiled
in to the system Python's SQLite.

---

## 5. The test gate

This is the feature the product exists for, and it is also the only place with a real
security boundary.

### 5.1 Where the command comes from

Each managed repo carries a git-tracked `.onigiri.toml` at its root:

```toml
[project]
key = "AUTH"

[commands]
test    = "uv run pytest {target}"
collect = "uv run pytest --collect-only -q {target}"
lint    = "uv run ruff check"

[limits]
timeout = 300
```

Parsed with stdlib `tomllib`. A single file, language-agnostic — deliberately **not**
`[tool.onigiri]` in `pyproject.toml`, because the projects being managed are not all
Python (the existing project template emits JS/TS), and a two-path lookup to save a file
for half the repos is a bad trade.

### 5.2 The trust boundary

**An LLM parsing a voice memo can write to this database. If the test command came from
a database field, that is remote code execution triggered by a mumble.**

The split:

| | Source | Writable by an agent? |
|---|---|---|
| The **command** | `.onigiri.toml`, git-tracked, code-reviewed | **No** |
| The **target** | `item.test_target` | Yes |

Execution:

1. `shlex.split()` the template → `['uv','run','pytest','{target}']`.
2. Replace the `{target}` **element** with the literal target string. It is never
   re-split, so a target containing `;`, spaces, or `$()` is one inert argv element.
3. Validate the target before it is ever persisted: no shell metacharacters, no `..`,
   and the file portion must resolve inside `repo.path`.
4. `Popen(argv, shell=False, cwd=repo.path, start_new_session=True, ...)`, with the
   timeout enforced by the caller and expiry handled with `os.killpg`.
5. Exit 0 **plus proof the target actually ran** → `green`; non-zero → `red`; exit 0
   with no proof → `red`, with an event naming the reason. Write `test_ran_at`.

**Exit code alone is not evidence. This was verified empirically and it is the most
dangerous assumption in the original design.** Three of the five supported runners
exit 0 when the target matches nothing:

```
$ go test -run 'TestDoesNotExistZZZ' ./...
ok   probe/t  0.359s [no tests to run]        exit 0
$ npx jest -t 'matches nothing'
Tests: 2 skipped, 2 total                     exit 0
$ cargo test doesnotexistzzz -- --list
0 tests, 0 benchmarks                         exit 0
```

A stale or mistyped `test_target` would therefore mark a task **green having run
nothing** — defeating the gate silently, which is worse than not having it. `go test
-run` and `jest -t` take a pattern rather than an identifier, so they also *over*-match:
a target containing regex metacharacters can run more tests than intended.

**The runner must therefore require positive evidence that the named target executed.**
The mechanism is runner-agnostic: the `test` command emits a JUnit XML report, and the
runner asserts the target appears in it as an executed testcase. Onigiri already parses
JUnit for `oni sync-ci` (§5.6), so this reuses machinery that exists rather than adding
any.

`vitest run {target}` is a separate problem: its positional argument is a **file path**
filter, not a test selector, so it cannot express "one test" at all. A target naming one
test in a multi-test file goes false-red on an unrelated sibling failure, or stays green
behind a passing sibling. Vitest targets are either downgraded to file granularity and
documented as such, or the command shape becomes `vitest run FILE -t NAME`, which needs
two substitution slots rather than one.

Only `pytest` satisfies the original design unmodified — exact `path::name` selection,
non-zero exit on a bad node id for both run and collect.

**Why not `subprocess.run(..., timeout=)`.** Its timeout kills only the *direct*
child, and the internal `communicate()` then blocks on a grandchild still holding
the pipe. `uv run pytest` is exactly that shape — uv spawns python, python spawns
the test — so the obvious form hangs on the precise case the timeout exists to
handle. `start_new_session=True` puts the child in its own process group and
`os.killpg` takes the whole tree down. A timeout is recorded as `red` plus an
event, never a crash.

This is the same `run_cmd()` shape already proven in `scripts/tasks_audio.py`, and it
matches the trust model the project template's own CI already uses: commands live in a
git-tracked file, the runner never accepts an ad hoc string.

### 5.3 Validate targets at write time

`oni add --test tests/test_auth.py::test_login` runs the `collect` command first, which
exits non-zero if the target does not exist. A voice-memo typo fails **synchronously**,
while you are still looking at it, instead of silently at the Done gate three days
later. If the repo has no `collect` command configured, the target is stored unvalidated
and flagged.

### 5.4 The gate itself

`oni set KEY --status done` **refuses** when `kind='task'` and `test_status != 'green'`.

`--force` overrides, and writes an event with `actor` and a required reason. Overrides
are visible in the digest. One enforcement point in `core`, not in the CLI and again in
the UI.

### 5.5 When tests run

**On demand only.** `oni test KEY`, or the UI button, or an agent finishing a task.

Not on a schedule. Running a suite unattended at 3am against a repo with uncommitted
changes is how you wake up to a dropped table. Scheduled runs can be opt-in per repo
later, and are not in v1.

### 5.6 Learning results from CI — pull, never push

GitHub Actions **cannot reach this machine**. Onigiri binds `127.0.0.1`. Making Actions
push results in would require a public endpoint, authentication, and secrets in CI — a
permanent attack surface bolted onto a single-user local tool.

Inverted:

```
oni sync-ci AUTH
  ├─ gh run list --branch <branch> --limit 1     latest run
  ├─ gh run download --name junit                the JUnit XML artifact
  ├─ parse per-test node ids and outcomes
  └─ update test_status for every matching test_target, one event each
```

Outbound only, uses the `gh` auth already present, no secrets stored anywhere.

This works because JUnit XML is **per-test**, not per-suite, so a CI run maps onto
individual tasks instead of flipping a whole project green. It requires the managed
repo's CI to upload that artifact — see §13. pytest emits it with `--junitxml`; vitest
and jest both have JUnit reporters.

For the fast loop, a local git `pre-push` hook running `oni test` on items whose target
files changed beats waiting on CI.

### 5.7 Filing work from an AI coding session

A **skill the agent invokes deliberately** (`/oni-file`), not an automatic `Stop` hook.

A hook that files everything from every session floods the board with noise inside a
week, and a board you do not trust is worse than no board. The precedent is already in
the old repo: `crystallize` is a skill you invoke, with a hook that only *prompts*.
Same shape here. Automatic capture is what you add after you have seen what deliberate
capture produces.

---

## 6. The `oni` CLI

The agent-facing surface, and the reason this project is worth building. Every command
takes `--json` for structured output; the default is compact human text.

Design rule: **one call should answer the question.** An agent should never need to
fetch three things and join them itself.

```
# reading
oni next [--repo R] [--kind story]     highest-priority actionable item, with context
oni show KEY [--children]              one item, its body, labels, parent chain
oni tree KEY [--depth N]               indented subtree
oni ls [--status S] [--kind K] [--label L] [--repo R] [--test red] [--due today]
oni search QUERY [--notes] [--items]   FTS5, ranked, with snippets; an item key in QUERY ranks first
oni brief [--date D] [--publish] [--push]    morning brief text
oni digest [--date D] [--publish] [--push]   end-of-day change summary

# writing
oni add --kind K --parent KEY --title T [--test TARGET] [--type feature] [--due D]
oni set KEY [--status S] [--title T] [--priority N] [--test-target X] [--due D]
oni mv KEY --parent NEWKEY             reparent; rewrites subtree paths
oni label KEY +bug -wip
oni note new --title T [--kind idea]   read body from stdin
oni goal new --title T [--target D] [--measure M]
oni link SRC PREDICATE DST            e.g. `oni link AUTH-1 advances ship-v1`
oni links KEY [--predicate P]         everything linked to this, both directions

# doing
oni test KEY                           run the test, record result
oni sync-ci REPO                       pull JUnit results from the latest CI run
oni capture [FILE.wav]                 voice memo → task|note|goal|event, unfiled
oni triage                             everything unfiled, across items/notes/goals

# plumbing
oni repo add PATH | oni repo ls
oni export [--ics [PATH]] [--md [DIR]] [--commit]   paths default under $ONIGIRI_HOME
oni serve-ics [--port 8765]            the calendar feed, loopback only
oni install-agents [--write]           launchd plists; prints unless --write
oni import TODO.md
oni doctor                             what's installed, what's missing, what's stale
oni serve [--port 8766]                the web UI
```

`--actor` is accepted on every mutating command and defaults to `human`; agents pass
`--actor agent:claude`. That is what populates the attribution telemetry.

**`oni next` selection rule**, since it is the command an agent reaches for first:
among items whose `status` is `backlog` or `working`, excluding anything whose parent
chain contains a `waiting` item, order by `priority` descending, then `due` ascending
(nulls last), then `position`, then `key`. Ties are broken deterministically so repeated
calls are stable. `--kind` narrows to a level; with no `--kind` it returns the deepest
actionable item, because that is the one you can actually start.

### The inbox is a state, not a place

Captures land unfiled across three types, so a reserved `INBOX` project would only have
covered one of them.

- A **task** may have `parent_id IS NULL`, meaning unfiled. One extra clause in the
  hierarchy trigger.
- **Notes** and **goals** carry a nullable `triaged_at`.
- `oni triage` unions all three and lists everything awaiting a decision.

Better than seeding a fake project: no phantom rows polluting every project listing,
uniform across all three types, one query.

**Events are never in the inbox.** They are immutable telemetry — the record of what
happened, not something awaiting a decision.

---

## 7. Web UI

Server-rendered, localhost only, bound to `127.0.0.1`. No build step, no npm.

| View | What it is |
|---|---|
| **Board** | Kanban by status, scoped to one epic or story. Drag via Sortable → `fetch` POST `{key, status, position}`. |
| **Table** | Sortable, filterable, inline-editable grid over any item selection. The primary view — this is the Confluence/Notion-shaped surface, not a graph. |
| **Notes** | List/table of notes, filter by kind and label, markdown editor with preview. |
| **Item** | One item: body, children, labels, test status, event history. |
| **Summary** | The executive view — one page, all projects, rollup counts, what is red, what is due. Generated from a query; also written to markdown by the nightly routine. |

The markdown editor is a `textarea` plus a `marked`-rendered preview pane. Storage
format is the edit format, so there is no round-trip to lose fidelity in, and the
migration path to a real WYSIWYG (Milkdown, markdown-native) stays open precisely
because markdown is what is stored.

> `onigiri:` **as built, the board does not POST a `position`.** The client posts
> `{status, after, before}` — the keys of the cards it dropped between — and the
> server derives the position. A browser only knows its own, possibly stale, view
> of the column; it cannot compute a `position` that is still valid by the time the
> request arrives, but the server always has the current one. Same endpoint, same
> effect, one less thing the client can get wrong. See `docs/web.md`.

---

## 8. Routines

All scheduled work runs under **launchd LaunchAgents**, not cron.

The reason is specific: this Mac has `sleep 1` in `pmset`. If the lid is shut at 07:00,
cron skips the job **forever**; launchd `StartCalendarInterval` fires on wake. For a
7am brief that is the whole argument.

| Agent | Schedule | Command |
|---|---|---|
| `morning-brief` | weekdays 07:00 | `oni brief --publish --push` → ntfy |
| `evening-digest` | weekdays 18:00 | `oni digest --publish --push` → ntfy |
| `calendar` | always up (`KeepAlive`) | `oni serve-ics` |
| `markdown-export` | nightly 23:30 | `oni export --md --commit` |

The calendar is a server rather than an hourly export job. Rendering the feed from
SQLite on each request costs one indexed query and removes the staleness window an
hourly rewrite would leave; `oni export --ics` still writes a file for anyone who wants
one on disk.

Plist requirements, learned from the existing agents in `ops/launchd/`:
absolute interpreter path in `ProgramArguments` (launchd sources no profile and has a
minimal PATH), and `StandardOutPath` + `StandardErrorPath` always set — a launchd job
with no log destination is undebuggable.

### Notifications: ntfy, not iMessage

macOS TCC attaches permission to the **responsible process** — whatever launched the
script, not the script. Under launchd the responsible process is `launchd`, which has no
usage strings and **cannot display a prompt**, so access is denied silently with no
error surface. This is confirmed by live 2026 issue reports, one of them against Claude
Code itself. On top of that, AppleScript→Messages group sends are broken on macOS 26
(GUID format mismatch: sends report success and nothing arrives), Tahoe slowed
AppleScript broadly, and TCC grants are keyed to binary code hashes so they evaporate on
upgrade without an error.

`curl -d "$(oni brief)" ntfy.sh/$TOPIC` has no TCC surface, needs no GUI session, and
cannot be broken by an OS update. Topic is configured, not hardcoded; use a
high-entropy topic name or self-host.

**Retention, from ntfy's own documentation:** the server caches messages on disk for
**12 hours** by default, and their docs raise the privacy implication unprompted.
Sending `Cache: no` disables server-side storage entirely; the phone app keeps its own
local history until cleared.

**This must not matter.** Every brief and digest is persisted by Onigiri as a `note`
row *before* it is pushed. A notification service is never the system of record. You get
history you own, searchable through FTS5, and `Cache: no` becomes safe to enable.

### Calendar: generated `.ics`, subscribed

Items with a `due` date become VEVENTs, served over `127.0.0.1` and **subscribed to** in
Calendar.app with a 5-minute refresh.

**Hand-rolled from stdlib, not `icalendar`, and not served by the FastAPI app.** The
RFC 5545 subset a due date needs — `VCALENDAR`/`VEVENT`/`UID`/`SEQUENCE`/`DTSTAMP`/
`DTSTART`/`DTEND`/`SUMMARY`/`DESCRIPTION`/`STATUS` — is about 90 lines of string
formatting, and `http.server` binds a loopback port in three. Neither is worth a
dependency or a coupling to a web app that does not exist yet. The two things this has
to get right, and the reason the hand-rolled version is tested rather than trusted:
lines fold at 75 **octets** without ever splitting a multi-byte character, and an
all-day `DTEND` is **exclusive**, so a task due the 4th ends on the 5th.

Not EventKit, not AppleScript. Both need TCC and a real `.app` bundle with usage strings,
and both fail silently from launchd. The subscription path also honors `UID`/`SEQUENCE`
for updates, where Apple's manual `.ics` **import** ignores them and duplicates
everything.

- `UID` = a stable hash of the item key.
- `SEQUENCE` increments on change; `DTSTAMP` always UTC.
- Subscribed calendars are read-only in Calendar.app, which is correct — this is a
  projection of the planning system, not a place to hand-edit.

**Apple Calendar is the supported path; Google Calendar has a real catch.** The `.ics`
format is neutral, but the *fetcher* differs: Apple Calendar fetches from this machine,
so `http://127.0.0.1:8765/calendar.ics` works with nothing exposed. **Google fetches
subscribed URLs from Google's servers**, where `127.0.0.1` is meaningless — it requires
a publicly reachable URL, which puts your task titles on the open internet at a
guessable address. Tailscale Funnel or an authenticated static host solves it. Documented
as opt-in with the exposure stated, never a config flag that quietly publishes.

---

## 9. Voice capture

```
oni capture [FILE.wav]
  ├─ record       ffmpeg -f avfoundation -i ":0" -ar 16000 -ac 1  (if no file given)
  ├─ route        drop folder, else spoken prefix          → task|note|goal|event
  ├─ transcribe   configured CLI → JSON → Transcript       (config string)
  ├─ segment      regex split on punctuation + connectives
  ├─ tag          rules → optional local LLM → untagged
  └─ create       unfiled rows, one event each
```

### 9.1 Transcription backends

**Default: `parakeet-mlx` with `mlx-community/parakeet-tdt-0.6b-v3`.** Measured on the
committed 35.8 s fixture, on this machine: **919 MB peak RSS cold, ~2.9 s warm**, about
13× real time end to end.

Two claims that circulate about Parakeet on Apple Silicon are wrong and were traced to
one source: the "16 GB VRAM" figure is NVIDIA's *CUDA long-form* number (24 minutes of
audio, full attention, A100) restated as an Apple baseline — a 0.6B model at bf16 is
1.2 GB of weights, so it is arithmetically impossible — and the "2.6× slower than
Whisper" claim reads a benchmark table backwards, crediting a Parakeet row to Whisper.
Every Parakeet path beats every Whisper path on Apple Silicon.

Selection rationale, HF Open ASR leaderboard:

| Model | WER ↓ | Throughput | License | Langs |
|---|---|---|---|---|
| **parakeet-tdt-0.6b-v3** | **5.66** | **6098** | CC-BY-4.0 | 26 |
| whisper-large-v3 | 6.55 | 462 | Apache-2.0 | 99 |
| whisper-large-v3-turbo | 7.01 | 783 | MIT | 99 |

CC-BY-4.0 is commercially usable with attribution, which is clean for MIT Onigiri. It
emits word timestamps with confidence, and — being a transducer — **structurally cannot
hallucinate into leading silence**, where Whisper's encoder-decoder routinely invents
text. The fixture has 8 s of lead-in and Parakeet correctly emits nothing.

**Alternates, all documented, all one config line:**

| Backend | Status |
|---|---|
| `whisper-cli` (whisper.cpp) | Portable fallback — Linux, Intel, non-Apple |
| `mlx_whisper` | Works, but pulls `torch` as a vestigial dependency |
| Apple `speech-analyzer` | Opt-in plugin; more accurate on clean English |
| `whisperkit-cli` | The only turnkey diarization, if ever needed |
| Qwen3-ASR MLX | Watch — Apache-2.0, 52 languages, better WER, currently slower |

Two things **not** to chase: whisper.cpp's Core ML encoder path has an open
`ANECCompile() FAILED` bug on M4 + macOS 26 that silently falls back to Metal at 2–3×
the time, and `faster-whisper` has no Metal backend at all.

Apple's `SpeechAnalyzer` stays a plugin rather than the default because PyObjC bridges
Objective-C only while `SpeechAnalyzer` is Swift-only, and it `SIGTRAP`s without
entitlements — a Homebrew `python3` has no Info.plist. Ad-hoc signing is sufficient (no
Developer ID, no notarization) and `simonw/speech-analyzer-cli` already exists as an MIT
wrapper, but requiring macOS 26 + Xcode CLT + a from-source Swift build is too much
setup for something that must work on `uv sync`.

### 9.2 The backend interface: no plugin protocol

Every candidate backend is a **CLI that writes JSON**. A plugin protocol would be one
real implementation — "run a subprocess" — wearing five hats. The existing config-string
pattern is already the right abstraction; it needs two changes.

**Change 1: the contract becomes JSON, not `.txt`.** The current `.txt` handoff works
only because two independent config keys happen to resolve to the same path; point
`--output-dir` elsewhere and it fails silently with "produced no transcription." Naming
the JSON dialect makes the contract explicit and yields timestamps for free.

**Change 2: one dataclass, one dict of readers.**

```python
@dataclass(frozen=True)
class Segment:
    text: str
    start: float                        # seconds
    end: float
    confidence: float | None = None

@dataclass(frozen=True)
class Transcript:
    text: str
    segments: tuple[Segment, ...] = ()  # empty = backend returned text only
    language: str | None = None

# onigiri: a dict of four ~6-line readers, not a plugin protocol. Every backend worth
# having is a CLI emitting JSON; only the shape varies. Promote to entry points only
# if a library-only backend ever appears.
READERS = {
    "parakeet":    _read_parakeet,     # {"text", "sentences":[{text,start,end,confidence}]}
    "openai-json": _read_openai,       # mlx_whisper / openai: {"text","segments":[…]}
    "whisper-cpp": _read_whisper_cpp,  # {"transcription":[{offsets:{from,to},text}]}  ms
    "apple":       _read_apple,        # {"text","words":[{start,end,text,confidence}]}
}
```

`transcribe()` returns `Transcript`; `segment()` takes `Transcript`. That is the diff.

`confidence` is carried because a low-confidence capture is a good candidate for
"flag for review" rather than silently filing a wrong task. Diarization and logprobs are
not carried — single speaker, no need.

**Availability detection**, one line, stdlib:

```python
def available(cmd: str) -> str | None:
    return shutil.which(os.path.expanduser(shlex.split(cmd)[0]))
```

Checked at config load, surfaced through `oni doctor`, so a fresh clone is told what to
install instead of getting a traceback. Note the `expanduser` — without it a config
value like `~/.venvs/voice/bin/parakeet-mlx` raises an uncaught `FileNotFoundError`,
which is a live bug in the current pipeline.

### 9.3 Segmentation — keep the regex, do not split on pauses

The existing `segment()` regex is the **starting baseline**, carried with its recorded
test cases rather than adopted uncritically. It encodes fixes that should not be
re-derived: comma splitting with a `(?<!\d),(?!\d)` guard so `1,500` survives;
leading-connective stripping in a loop, because a comma before a connective strands
`"and then"` at the start of the *next* segment where the split regex cannot see it; and
`(?:\s+|$)` on the filler pattern so `"I need to"` collapses to empty and is dropped by
the `min_words` check instead of standing as a card.

**Splitting on pauses instead of punctuation was tested and is a regression.** Token
gaps from the real fixture:

```
gap 3.52s   "I need to also [pause] renew the registration"   ← hesitation
gap 1.28s   mid-clause hesitation
gap 0.48s   "mow the lawn,"                                   ← REAL task boundary
gap 0.64s   "email the recruiter"                             ← REAL task boundary
```

The largest gaps are hesitations; true boundaries have the *smallest* gaps, because a
speaker lists tasks without pausing. Parakeet's own sentence splitter produced 2
segments where the fixture expects 5 tasks. The timestamps are still carried — they cost
one JSON key — but they do not drive splitting. If pause-splitting ever looks
attractive, `parakeet-mlx` already exposes `--silence-gap`, `--max-words`, and
`--max-duration`; configure it rather than building it.

### 9.4 Routing — folders and spoken prefixes

A capture can become a task, a note, a goal, or a calendar event. Two routing signals:

| Signal | Example |
|---|---|
| **Drop folder** | `inbox/tasks/`, `inbox/notes/`, `inbox/events/`, `inbox/goals/` |
| **Spoken prefix** | "todo …", "note to self …", "remind me …", "idea …", "goal …" |

A bare `inbox/` routes by prefix. **The folder wins when both are present**, because
you chose it explicitly. Prefixes are configured in TOML, not hardcoded, so the
vocabulary is yours.

### 9.5 Failure rules

**A capture is never lost to an inference failure.** Transcription failure moves the
audio to `failed/` and reports; the audio is never deleted. Tagging failure yields an
untagged item, not an exception. Both ported from the existing pipeline's stated rule.

---

## 10. Lightweight by default, AI-assisted by choice

The stated goal is low-cost and local, without hardware being a barrier to entry. Those
pull in opposite directions: whisper-small is 465 MB, a GGUF tagger is another gigabyte,
an embedding model another 400 MB.

Resolution: **every AI backend is optional, behind a config key, with a working
zero-model fallback.**

| Feature | Default (no models) | Opt-in upgrade |
|---|---|---|
| Search | FTS5 + labels | `sqlite-vec` + embeddings (v2) |
| Voice segmentation | regex | — |
| Tagging | rules table | local GGUF via `llama-completion` |
| Transcription | *unavailable* | parakeet-mlx (default), whisper.cpp, Apple, WhisperKit |
| Planning / task generation | *you write them* | any agent via the CLI |

Onigiri installs and runs fully with no models present. Everything AI is an upgrade the
hardware opts into, which is what makes it accessible rather than merely small.

---

## 11. Reporting

`polars` over `pl.read_database()` against the `event` table.

> `onigiri:` **polars is not shipped, and the charts built without it.** Trace what
> a chart actually does: a TOML file supplies SQL, SQLite returns rows, and
> Vega-Lite's own `transform` block does the binning, the running totals, and the
> quantiles — which is why §11.1 chose Vega-Lite over ECharts in the first place.
> polars would sit in the middle converting a list of dicts into a list of dicts.
> Charts run on `sqlite3` plus `json`; polars gets added the first time a chart
> needs a rolling window SQL cannot express. §11.3's first trap — the date-only
> ISO string parsing as UTC midnight — still applies and is still tested: it is an
> ECMAScript parsing bug, not a polars one, so nothing about not shipping polars
> makes it go away. See `docs/web.md`.

- Cycle time (working → done), lead time (created → done)
- Throughput per week, per project, per actor
- Time-in-red distribution
- Burndown per epic
- Human vs agent authorship and first-pass-green rate

Parquet snapshots of `event` are written periodically for long-horizon analysis — which
is exactly where parquet's compression is worth having, and nowhere near the write path.

### 11.1 Charts: Vega-Lite, and zero new Python packages

Three vendored JS files — `vega.min.js` → `vega-lite.min.js` → `vega-embed.min.js`,
807 KiB raw / **272 KiB gzip**, fetched once and cached. **Script order is
load-bearing**: vega-lite reads `window.vega`, vega-embed reads both. Wrong order gives
`mr.compile is not a function`.

**Server-rendered matplotlib was rejected on measurement**, not taste: 26 ms per chart
per page load, 9 new Python packages (~40 MB) against a ~12-package budget, `pyplot` is
a global state machine that is not thread-safe under FastAPI, and no hover, zoom, or
tooltip — which makes "which day was that dip?" unanswerable on a burndown.

Vega-Lite beat ECharts (the runner-up) because a chart is **pure JSON**, which is the
seam the customization requirement needs, and because `bin`, `boxplot`, `window`,
`quantile`, and `density` are built-in transforms — a burndown's running total is a
transform, not Python code. ECharts is better maintained and themes more cleanly, but
its options object is chart-type-specific, so a config→spec mapper needs a branch per
chart type instead of one pass-through. Plotly was disqualified outright: its geo charts
**hard-fetch `cdn.plot.ly` at render time**, which breaks offline. Observable Plot's UMD
is not self-contained (it reads `window.d3`, so the real cost is 158 KiB, not 69), it is
18 months without a release, and still 0.x.

**Altair is not shipped.** `polars.DataFrame.plot` has been Altair-backed since polars
1.6.0 (not hvplot), and `alt.Chart(df).to_dict()` does emit a Vega-Lite spec — but
Altair pulls ~8 packages (`jsonschema` drags `attrs`, `referencing`, `rpds-py`) to
produce a dict that `json.dumps` already produces. `polars[plot]` goes in the **dev**
dependency group so `df.plot.line()` works while exploring in a REPL, and stays out of
the application.

### 11.2 User-defined charts

A chart is a TOML file, and the mapper is nearly a pass-through because Vega-Lite's
`encoding` object *is* the config format:

```toml
# ~/.config/onigiri/charts/cycle_time.toml
title = "Cycle time by author"
mark  = "boxplot"
sql   = """
SELECT actor, (julianday(done_at) - julianday(created_at)) * 24 AS hours
FROM   v_task_lifecycle
WHERE  done_at >= :since
"""

[encoding.x]
field = "actor"
type  = "nominal"

[encoding.y]
field = "hours"
type  = "quantitative"
title = "Cycle time (h)"
```

```python
spec = {"$schema": VL_SCHEMA, "title": cfg["title"], "mark": cfg["mark"],
        "encoding": cfg["encoding"], "data": {"values": rows}, "width": "container"}
```

Everything Vega-Lite can express becomes available with no code per feature, including
`transform` blocks.

**User-authored SQL in a config file is a trust boundary.** The guard is not a regex on
the SQL string — it is opening the connection read-only:

```python
sqlite3.connect("file:onigiri.db?mode=ro", uri=True)
```

Plus: `mark` must be in an allowlist, and every `encoding.*.field` must appear in the
result's column set. About 15 lines, and it produces better errors than schema
validation because it validates against Onigiri's vocabulary rather than Vega-Lite's.

> `onigiri:` **`mode=ro` alone is not the boundary — this line understated it.**
> Opening the connection read-only does stop `INSERT`/`UPDATE`/`DELETE` against the
> main database; verified, not assumed — SQLite raises `OperationalError: attempt
> to write a readonly database`. It does **not** stop `ATTACH DATABASE '/path' AS
> x`, which opens a *second*, ordinarily writable file that `mode=ro` says nothing
> about, and it does not stop `PRAGMA writable_schema=ON`. The implementation adds
> a `sqlite3` authorizer (`conn.set_authorizer`) that allows only `SELECT`, column
> reads, and function calls, and denies every other action code outright — an
> allowlist rather than a denylist, so a SQLite action nobody here has heard of
> fails closed instead of being quietly admitted. The read-only connection stays;
> it is necessary but was never sufficient on its own. See `docs/web.md`.

### 11.3 Serialization traps at the polars→JSON boundary

Three measured failures, all one-line fixes, all silent if missed:

1. **Date-only strings shift every daily bucket back one day.** ES parses date-only ISO
   as *UTC* midnight, so `new Date("2026-08-01").getDate()` returns **31** in
   `America/Denver` — every burndown and throughput bar renders a day early.
   Fix: `pl.col("day").dt.to_string("%Y-%m-%dT00:00:00")`.
2. **`polars.write_json()` emits `"2026-08-01 09:30:00"`** — a space, not a `T`. V8
   tolerates it; JavaScriptCore historically does not.
   Fix: `.dt.to_string("%Y-%m-%dT%H:%M:%S")`.
3. **Durations serialize as `"PT12000S"`**, which Vega cannot read.
   Fix: `.dt.total_seconds()` first.

### 11.4 Theming

The theme is vega-embed's **third argument**, never part of the spec, so charts and
theme stay decoupled and no colors are duplicated. Read CSS custom properties at
runtime so the stylesheet is the single source of truth for color; on theme flip, call
`view.finalize()` and re-embed.

### 11.5 Attribution

Vega is BSD-3 and requires retaining its copyright notice. The dist headers stay intact
and `static/vendor/LICENSES` records every vendored file's license — Onigiri is MIT and
must not silently absorb others' notices.

Charts are embedded as `<script type="application/json">` and read with `JSON.parse`,
never inlined into executable JS. Jinja2's `tojson` escapes `<`, `>`, `&`, and `'`,
which matters because task titles flow into chart labels.

---

## 12. Ported from claude-obsidian

Your own code, MIT, carried over deliberately:

| From | What | Why |
|---|---|---|
| `tasks_sync.py:68-84` | id allocation, never reuse a retired id | Reissuing silently reattaches history to the wrong item |
| `tasks_sync.py:105-108` | first-seen-done stamping | Makes reruns idempotent → becomes `done_at` |
| `tasks_audio.py:29-63` | `segment()` + its fixture | Baseline to beat, not gospel — see §9.3. Carried with the recorded test cases so any rewrite has something real to measure against |
| `tasks_tag.py:133-185` | rules → model → untagged; last-valid-label parsing | llama.cpp output shape varies by build |
| `tasks_audio.py:78-91` | `run_cmd()` config-string shell-out | Backend swap = config edit. **Port with the `expanduser(argv[0])` fix** — without it a `~`-prefixed backend path raises an uncaught `FileNotFoundError` |
| `tasks_audio_log.py` | JSONL run log + content-addressed prompt archive | Good pattern, ~120 lines |
| `refresh_hot.py` | regenerated projection with a size cap | Becomes the summary page and markdown export |
| `tasks_ledger.py:19` | status vocabulary | Proven, and eases migration |

**Deliberately not ported:** markdown-as-database, `_minipq.py` (17 KB of hand-rolled
Parquet, written only because a sandboxed agent had no network), the Obsidian Kanban
dependency, `tasks_report.py`'s 190 lines of markdown string-building, and every
Obsidian-specific skill (canvas, bases, wikilinks).

Also inherited from the project template: `context.md` per folder, the
`CLAUDE.md`↔`AGENTS.md` symlink with a CI `diff -q` check, SHA-pinned Actions with the
verification date recorded, and `permissions: contents: read` + `timeout-minutes` on
every job.

---

## 13. Changes to the project template

Four, all small:

1. **Add `.onigiri.toml`** at template root, using the existing `__PLACEHOLDER__`
   mechanism so `PROJECT_INIT` fills it and the existing
   `grep -r "__[A-Z0-9_]\+__"` audit catches misses.
2. **Add a `__TEST_ONE_CMD__` row per stack** to the command table in
   `skill/PROJECT_INIT.md`. This is the biggest gap — the template currently derives
   only whole-suite commands and has no precedent for running one test by node id.
   pytest → `pytest {target}` · vitest → `vitest run {target}` ·
   jest → `jest -t {target}` · cargo → `cargo test {target}` · go → `go test -run {target}`.
3. **Retire `TODO.md` + `scripts/done.py`.** A hand-edited checklist promoted to a
   CHANGELOG by regex is exactly what the `item` table replaces. `oni import TODO.md`
   migrates existing projects.
4. **One line in the template's `CLAUDE.md`**: this project is managed by Onigiri, run
   `oni next` rather than reading `TODO.md`.
5. **Upload a JUnit XML artifact from CI**, so `oni sync-ci` (§5.6) can map results onto
   individual tasks instead of flipping a whole project green. `pytest --junitxml`;
   vitest and jest both have JUnit reporters.
6. **Add `docs/testing.md`** — the TDD contract, how a `test_target` maps to a node id
   per stack, the JUnit artifact requirement, the injected-clock and injected-runner
   fixture patterns, and the coverage bar. The template's testing story is currently
   implied rather than stated.

### What the repo may and may not know about Onigiri

`.onigiri.toml` already carries `[project] key = "AUTH"`, and that is correct — a stable
identifier makes a cloned repo self-describing, so `oni` recognizes what it is looking
at without a registration step.

The rule is narrower than "repos do not know about the planner":

> **A stable identifier in the repo is good. Mutable planner state in the repo is the bug.**

Task status, ids of open work, and anything else that can disagree with the database
must never be written into the managed repo. Status living in two places is the failure
already cited in §3 — a checklist `[x]` on disk and `[ ]` in the database, and a
dispatcher looping forever on completed work. Repo → planner is a name. Planner → repo
is everything else.

---

## 14. Error handling

Boundaries and their rules:

| Boundary | Rule |
|---|---|
| CLI arguments | Validated before any write. Unknown key → exit 2 with the nearest matches. |
| HTTP requests | Pydantic models. 422 with the field path on failure. |
| `.onigiri.toml` | Missing → clear message naming the file and the repo. Malformed → the `tomllib` error plus the line. Missing `[commands].test` → `oni test` refuses rather than guessing. |
| `test_target` | Rejected at write time if it contains shell metacharacters, contains `..`, or resolves outside the repo. |
| Subprocess | Hard timeout from `[limits]`. Timeout → `red` plus an event recording the timeout, not a crash. |
| Transcription | Failure moves audio to `failed/`, reports, exits non-zero. Never deletes the audio. |
| Tagging inference | Failure yields an untagged item. A capture is never lost to an inference failure. |
| DB writes | One transaction per mutation, row and event together. `PRAGMA foreign_keys=ON` asserted at connect. |
| Concurrency | WAL. Writers take an `IMMEDIATE` transaction; `busy_timeout` set. Two processes cannot interleave a half-write. |

Nothing is silently swallowed. Every failure either raises to the caller with a message
naming the file or key involved, or records an event that the digest surfaces.

---

## 15. Testing

pytest, TDD, targeting the 80% line coverage bar. Injected clock and injected
subprocess runner so no test needs a model, a repo, or a wall clock — a pattern already
proven in `tests/test_tasks_audio.py`.

Invariants that must have a test each:

- The hierarchy trigger rejects every invalid parent/kind pairing.
- The Done gate refuses a task whose test is not green; `--force` succeeds and records
  a reason.
- A retired key is never reissued.
- `path` is rewritten for every descendant on a move, and for no one else.
- Every mutation writes exactly one `event` row, in the same transaction.
- A `test_target` containing `; rm -rf /` is rejected at write time, and if it somehow
  reaches the runner it lands as a single inert argv element.
- Deleting the FTS tables and rebuilding produces identical search results.
- Deleting the markdown export and regenerating produces identical files.
- `segment()` reproduces the recorded 5-segment result on the committed sample WAV.
- Cascade delete of an epic removes its stories and tasks and leaves no orphans.
- Deleting an item, note, or goal removes every `link` row pointing either direction.
- An unknown `predicate` is rejected by the schema, not silently stored.
- A chart config's SQL cannot write — the read-only connection rejects `INSERT`/`UPDATE`
  /`DELETE`/`ATTACH`, and a config naming a field absent from the result set errors
  before rendering.
- Daily buckets serialize as local midnight, verified in a non-UTC timezone so the
  off-by-one-day bug cannot regress.
- A backend command containing `~` resolves, and a missing backend produces an
  actionable error rather than `FileNotFoundError`.
- A brief is persisted as a note *before* any push is attempted, and survives the push
  failing.

---

## 16. Deferred

Named here so they are decisions rather than omissions: semantic search over notes,
the graph view derived from a links table, multi-machine sync, Linux/Windows support,
scheduled unattended test runs, a WYSIWYG editor, and cross-project epics. Cross-project
links, if ever needed, become an `item_link(from, to, kind)` table rendered as a
reference — never a second parent.

---

## 17. Open questions

1. **Repo name confirmation** — `tanner-k/onigiri`, CLI `oni`, PyPI `onigiri-cli`.
2. **Where the database lives** — proposed `~/.local/share/onigiri/onigiri.db` with
   `ONIGIRI_HOME` overriding; config at `~/.config/onigiri/config.toml`.
3. ~~**Whether the markdown export is committed to a git repo automatically**, and if so,
   which one.~~ **Resolved.** It writes to `$ONIGIRI_HOME/export` and commits nothing
   unless `oni export --md --commit` asks it to. The destination may never be a repo
   Onigiri manages — exporting into a registered repo is refused outright, because
   planner state inside a managed repo is the two-sources-of-truth failure from §3 and
   §13.
