# Core Record Separation and Goals UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (- [ ]) syntax for tracking.

**Goal:** Make Onigiri track only the project hierarchy, standalone notes, and standalone goals; remove inbox/triage and core voice capture; and add a complete Goals CLI and web UI with future-facing accountability fields.

**Architecture:** Keep SQLite as the only source of truth and preserve the existing service-first boundaries. A single `PRAGMA user_version` migration upgrades legacy stores transactionally, removes parentless tasks, separates goal events from note events, and evolves goal fields. Server-rendered FastAPI/Jinja views and one small JSON endpoint provide the Goals UI without adding a frontend framework or dependency.

**Tech Stack:** Python 3.12, SQLite STRICT tables and FTS5, frozen dataclasses, argparse, FastAPI, Pydantic, Jinja2, plain JavaScript/CSS, pytest.

**Approved design:** `docs/superpowers/specs/2026-09-01-core-record-separation-design.md`

## Global Constraints

- Preserve `project -> epic -> story -> task`; only projects may have `parent_id IS NULL`.
- Preserve existing projects, notes, goals, repos, links, labels, and event history. Delete only parentless tasks, as explicitly approved.
- Every migration mutation and ordinary mutation must keep its event in the same transaction. Migration deletion events use `actor="agent:onigiri-migration"`.
- A record event has exactly one address: `item_key`, `note_slug`, or `goal_slug`.
- Normalize whitespace-only goal accountability and check-in cadence to SQL `NULL` and support clearing them after creation.
- Do not add dated check-ins, reminders, streaks, a plugin system, goal labels, goal FTS, or cross-type goal search.
- Keep Table and Board item-only. Do not redesign the responsive board in this change.
- Use `apply_patch` for hand-authored edits. Preserve unrelated worktree changes.
- Run the narrow red/green command in every task and the complete suite before claiming completion.

---

## Task 1: Add the one-time core-schema migration and typed goal event identity

**Files:**

- Modify: `src/onigiri/schema.sql`
- Modify: `src/onigiri/db.py`
- Modify: `src/onigiri/models.py`
- Modify: `src/onigiri/events.py`
- Modify: `src/onigiri/docs.py`
- Modify: `tests/test_schema.py`
- Modify: `tests/test_docs.py`
- Modify: `tests/test_events.py`
- Create: `tests/test_migrations.py`

- [ ] **Write migration and domain tests first.**

  In `tests/test_migrations.py`, add a `_downgrade_to_v0(conn)` helper that starts from the current empty v1 schema, then transactionally:

  1. recreates the two hierarchy triggers with the legacy parentless-task clause;
  2. adds `triaged_at` to `note` and `goal`;
  3. drops `goal.accountability` and `goal.checkin_cadence`;
  4. rebuilds `event` without `goal_slug` or the address `CHECK`; and
  5. sets `PRAGMA user_version = 0` and commits.

  Add tests that seed legacy rows directly and prove all of the following after `db.init_schema(conn)`:

  - one parentless `INBOX-1` task is gone;
  - one `deleted` event remains at `item_key='INBOX-1'` with actor `agent:onigiri-migration`;
  - `keys.next_key(conn, 'INBOX') == 'INBOX-2'`;
  - a project, note, goal, repo, link, and label join survive;
  - `triaged_at` is absent from both document tables;
  - the two new goal columns and `event.goal_slug` exist;
  - re-running `init_schema` does not add a second deletion event;
  - goal-only legacy slugs move all their events to `goal_slug`;
  - for a colliding note/goal slug, `created/new='goal'` and `measure`, `target`, and `status` events move, while `title` and `body` remain under `note_slug`;
  - an intentionally malformed legacy event carrying both `item_key` and `note_slug` makes migration fail and roll back, leaving `user_version == 0`, the parentless task present, and `triaged_at` intact.

  In `tests/test_schema.py`, replace `test_unfiled_task_is_allowed` with a database-level rejection test for a parentless task. In `tests/test_events.py`, replace the “requires a subject” case with a parameterized exact-one-address test and add `for_goal` ordering/limit coverage. In `tests/test_docs.py`, remove `triaged_at` and `mark_triaged` expectations and assert that goal create/update events use `goal_slug`, never `note_slug`.

- [ ] **Run the new tests and confirm they fail for the expected missing schema/version behavior.**

  Run: `uv run pytest -q tests/test_migrations.py tests/test_schema.py tests/test_events.py tests/test_docs.py`

  Expected: failures mention missing `goal_slug`, missing accountability fields, legacy rows not migrated, and old triage fields.

- [ ] **Change the current schema to the final v1 shape.**

  In `schema.sql`:

  - remove `triaged_at` from `note` and `goal`;
  - add `accountability TEXT` and `checkin_cadence TEXT` to `goal`;
  - add `goal_slug TEXT` to `event`;
  - add this exact invariant to `event`:

  ```sql
  CHECK (
       (item_key IS NOT NULL AND note_slug IS NULL     AND goal_slug IS NULL)
    OR (item_key IS NULL     AND note_slug IS NOT NULL AND goal_slug IS NULL)
    OR (item_key IS NULL     AND note_slug IS NULL     AND goal_slug IS NOT NULL)
  )
  ```

  - add `event_note(note_slug, ts)` and `event_goal(goal_slug, ts)` indexes;
  - remove the `(NEW.kind = 'task' AND NEW.parent_id IS NULL)` clause from both hierarchy triggers.

- [ ] **Implement a version-aware, transactional initializer in `db.py`.**

  Use `SCHEMA_VERSION = 1`. `init_schema` must inspect `PRAGMA user_version` before running the current schema: an empty database receives the current schema and version 1; an existing version-0 database runs `_migrate_v0_to_v1`; version 1 gets the idempotent schema pass; a newer version raises a clear `RuntimeError`.

  The migration must use `conn.execute` calls inside one explicit `BEGIN IMMEDIATE`/`commit`, never `executescript` inside the transaction. Its event copy uses this exact classification expression in both `CASE` expressions:

  ```sql
  e.note_slug IS NOT NULL
  AND EXISTS (SELECT 1 FROM goal g WHERE g.slug = e.note_slug)
  AND (
    NOT EXISTS (SELECT 1 FROM note n WHERE n.slug = e.note_slug)
    OR (e.field = 'created' AND e.new = 'goal')
    OR e.field IN (
      'measure', 'target', 'status', 'accountability', 'checkin_cadence'
    )
  )
  ```

  Before rebuilding `event`, append deletion rows with one timestamp supplied by `keys.now()`:

  ```sql
  INSERT INTO event (ts, item_key, note_slug, field, old, new, actor)
  SELECT ?, key, NULL, 'deleted', NULL, 'parentless task removed',
         'agent:onigiri-migration'
  FROM item
  WHERE kind = 'task' AND parent_id IS NULL
  ```

  Then delete those tasks, alter `note`/`goal`, drop the old event indexes, rename `event` to `event_v0`, create the v1 event table, copy rows with the classification rule, drop `event_v0`, recreate event indexes and strict hierarchy triggers, set `PRAGMA user_version = 1`, and commit. On every exception, call `rollback()` and re-raise.

- [ ] **Update row models and event services.**

  Make the dataclass fields exactly:

  ```python
  @dataclass(frozen=True, slots=True)
  class Note:
      id: int
      slug: str
      title: str
      body: str
      kind: str | None
      created_at: str
      updated_at: str

  @dataclass(frozen=True, slots=True)
  class Goal:
      id: int
      slug: str
      title: str
      body: str
      measure: str | None
      target: str | None
      status: str
      accountability: str | None
      checkin_cadence: str | None
      created_at: str
      updated_at: str

  @dataclass(frozen=True, slots=True)
  class Event:
      id: int
      ts: str
      item_key: str | None
      note_slug: str | None
      goal_slug: str | None
      field: str
      old: str | None
      new: str | None
      actor: str
  ```

  Extend `events.record` with `goal_slug` and reject both zero and multiple addresses:

  ```python
  subjects = (item_key, note_slug, goal_slug)
  if sum(subject is not None for subject in subjects) != 1:
      raise ValueError(
          "record() needs exactly one of item_key, note_slug, or goal_slug"
      )
  ```

  Add `events.for_goal(conn, slug, limit=200)` using `ORDER BY ts DESC, id DESC LIMIT ?`.

- [ ] **Update goal services without losing nullable-field clearing.**

  Remove `TRIAGE_TABLES` and `mark_triaged`. Define:

  ```python
  GOAL_STATUSES: tuple[str, ...] = ("active", "met", "missed", "abandoned")

  class _Missing:
      pass

  _MISSING = _Missing()

  def _nullable_text(value: str | None) -> str | None:
      if value is None:
          return None
      cleaned = value.strip()
      return cleaned or None
  ```

  `create_goal` accepts `accountability` and `checkin_cadence`, normalizes all four nullable goal text fields, and records `created` with `goal_slug=slug`. Refactor `_update` so its input contains only intended changes and it compares/records `None` as a real value. `update_note` still omits arguments whose value is `None`. `update_goal` uses `_MISSING` defaults for `measure`, `target`, `accountability`, and `checkin_cadence`, so omitted means “unchanged” while explicit `None` means “clear”; its events use `goal_slug`.

- [ ] **Run the focused tests until green.**

  Run: `uv run pytest -q tests/test_migrations.py tests/test_schema.py tests/test_events.py tests/test_docs.py`

  Expected: all pass.

- [ ] **Commit the storage layer.**

  ```bash
  git add src/onigiri/schema.sql src/onigiri/db.py src/onigiri/models.py src/onigiri/events.py src/onigiri/docs.py tests/test_migrations.py tests/test_schema.py tests/test_events.py tests/test_docs.py
  git commit -m "feat: separate core record storage"
  ```

---

## Task 2: Remove inbox/triage behavior and enforce parented work everywhere

**Files:**

- Modify: `src/onigiri/items.py`
- Modify: `src/onigiri/query.py`
- Modify: `src/onigiri/brief.py`
- Modify: `src/onigiri/export.py`
- Modify: `src/onigiri/cli.py`
- Modify: `src/onigiri/web/views.py`
- Modify: `src/onigiri/web/templates/summary.html`
- Modify: `tests/test_items.py`
- Modify: `tests/test_items_update.py`
- Modify: `tests/test_query.py`
- Modify: `tests/test_brief.py`
- Modify: `tests/test_export.py`
- Modify: `tests/test_cli.py`
- Modify: `tests/test_web_views.py`

- [ ] **Replace inbox tests with final-boundary tests.**

  Add service tests that `create_item(kind='task', parent_key=None)` raises `ValueError` containing `task requires a story parent`, and that moving an existing task to `None` raises the same error without changing its row or event count. Add a CLI test that `oni add --kind task --title Loose` exits 2, prints that message, and leaves the item table empty.

  Delete tests for `query.unfiled`, `Brief.unfiled_*`, `oni triage`, the markdown `## Unfiled` section, and Summary’s `.unfiled-section`. Replace them with negative assertions that those public outputs do not contain `Unfiled` and that `oni --help` does not list `triage`.

- [ ] **Run the affected tests and confirm the old behavior is still present.**

  Run: `uv run pytest -q tests/test_items.py tests/test_items_update.py tests/test_query.py tests/test_brief.py tests/test_export.py tests/test_cli.py tests/test_web_views.py`

  Expected: the new rejection and no-Unfiled assertions fail.

- [ ] **Enforce the hierarchy in the item service before SQLite does.**

  In `create_item`, immediately after kind validation, add:

  ```python
  if kind != "project" and parent_key is None:
      expected = {"epic": "project", "story": "epic", "task": "story"}[kind]
      raise ValueError(f"{kind} requires a {expected} parent")
  ```

  Update its docstring so `parent_key=None` is project-only. In `move_item`, before deriving the new path, reject `new_parent_key is None and before.kind != 'project'` with the matching required-parent message. Let the database triggers continue to enforce wrong *kinds* of non-null parents.

- [ ] **Delete triage read paths and outputs.**

  - Delete `query.unfiled`.
  - Remove all unfiled fields and `unfiled_total` from `Brief`, the query from `build_brief`, and the final line from `render_brief`.
  - Change `export.render_index` to end after the Projects table; remove its call to `query.unfiled`.
  - Remove the `triage` parser and dispatch branch from `cli.py`.
  - Remove unfiled queries/context from the Summary route and delete the Unfiled block from `summary.html`.
  - Update `_event_line` to resolve `event.item_key or event.note_slug or event.goal_slug or '?'`.

- [ ] **Make the CLI error happen before unrelated add work.**

  At the start of the `case "add"` branch, before repo/test resolution, mirror the service guard:

  ```python
  if args.kind != "project" and args.parent is None:
      expected = {"epic": "project", "story": "epic", "task": "story"}[args.kind]
      raise ValueError(f"{args.kind} requires a {expected} parent; pass --parent")
  ```

  Keep `--slug` for projects only; do not invent an inbox project.

- [ ] **Run the focused tests until green.**

  Run: `uv run pytest -q tests/test_items.py tests/test_items_update.py tests/test_query.py tests/test_brief.py tests/test_export.py tests/test_cli.py tests/test_web_views.py`

  Expected: all pass.

- [ ] **Commit the inbox removal.**

  ```bash
  git add src/onigiri/items.py src/onigiri/query.py src/onigiri/brief.py src/onigiri/export.py src/onigiri/cli.py src/onigiri/web/views.py src/onigiri/web/templates/summary.html tests/test_items.py tests/test_items_update.py tests/test_query.py tests/test_brief.py tests/test_export.py tests/test_cli.py tests/test_web_views.py
  git commit -m "feat: remove inbox and require parented work"
  ```

---

## Task 3: Remove frozen core voice capture and voice-only configuration

**Files:**

- Delete: `src/onigiri/capture.py`
- Delete: `src/onigiri/segment.py`
- Delete: `src/onigiri/transcribe.py`
- Modify: `src/onigiri/config.py`
- Modify: `src/onigiri/cli.py`
- Delete: `tests/test_capture.py`
- Delete: `tests/test_segment.py`
- Delete: `tests/test_transcribe.py`
- Delete: `tests/fixtures/audio/README.md`
- Delete: `tests/fixtures/audio/sample.wav`
- Delete: `tests/fixtures/audio/expected/sample.parakeet.json`
- Delete: `tests/fixtures/audio/expected/sample.txt`
- Modify: `tests/test_config.py`
- Modify: `tests/test_cli.py`

- [ ] **Add the final CLI/config boundary tests first.**

  Add a parameterized CLI help test proving `capture` and `doctor` are absent. Remove all tests whose subject is transcription, segmentation, recording, capture filing, `[voice]` parsing, voice project naming, or ffmpeg command construction. Keep the ntfy/ICS/home/config type-safety tests.

- [ ] **Run the narrow tests and confirm help still advertises the old commands.**

  Run: `uv run pytest -q tests/test_cli.py tests/test_config.py`

  Expected: the help assertions fail for `capture` and `doctor`.

- [ ] **Remove the voice implementation and CLI wiring.**

  Delete the three source modules and audio fixtures/tests listed above. In `cli.py`:

  - remove `capture` and `transcribe` imports;
  - remove the `capture` and `doctor` parsers;
  - remove `_capture`, `_doctor`, and their dispatch branches;
  - remove `capture.CaptureError` and `transcribe.TranscribeError` from the caught exceptions.

  In `config.py`, remove `re`, `field`, `_PROJECT_RE`, all `DEFAULT_VOICE_*`/record/prefix constants, `VOICE_KINDS`, `Voice`, `_prefixes`, `_project`, `_voice`, and `Settings.voice`. Return only ntfy and ICS settings from `load`. Unknown legacy `[voice]` tables may remain in a user’s TOML and are ignored like any other unrelated top-level table.

- [ ] **Run the focused tests until green, then prove no runtime import remains.**

  Run: `uv run pytest -q tests/test_cli.py tests/test_config.py`

  Run: `rg -n "from onigiri import .*capture|\bcapture\.|\btranscribe\.|config\.Voice|settings\.voice|oni capture|oni doctor" src tests --glob '*.py'`

  Expected: tests pass and `rg` returns no matches.

- [ ] **Commit the extraction from core.**

  ```bash
  git add -A src/onigiri/capture.py src/onigiri/segment.py src/onigiri/transcribe.py src/onigiri/config.py src/onigiri/cli.py tests/test_capture.py tests/test_segment.py tests/test_transcribe.py tests/fixtures/audio tests/test_config.py tests/test_cli.py
  git commit -m "refactor: remove voice capture from core"
  ```

---

## Task 4: Complete goal create/set behavior in the CLI

**Files:**

- Modify: `src/onigiri/cli.py`
- Modify: `tests/test_cli.py`

- [ ] **Write CLI round-trip tests first.**

  Add tests that:

  - `oni goal new --title "Ship v1" --measure releases --target 1 --accountability "Friday review" --checkin-cadence weekly --json --actor agent:test` returns all values and stores an event addressed through `goal_slug`;
  - `oni goal set ship-v1 --status met --accountability "" --checkin-cadence "   " --json --actor agent:test` returns `None` for both nullable fields and records two clearing events under `goal_slug`;
  - setting an unknown goal exits 2;
  - setting an invalid status exits 2 without mutation.

- [ ] **Run the focused tests and confirm the parser lacks the new surface.**

  Run: `uv run pytest -q tests/test_cli.py -k goal`

  Expected: argparse rejects the new flags and `goal set`.

- [ ] **Add the goal subcommands and dispatch.**

  Extend `goal new` with `--accountability` and `--checkin-cadence`. Add:

  ```python
  gs = goal.add_parser("set", parents=[common])
  gs.add_argument("slug")
  gs.add_argument("--title")
  gs.add_argument("--body")
  gs.add_argument("--measure")
  gs.add_argument("--target")
  gs.add_argument("--status", choices=docs.GOAL_STATUSES)
  gs.add_argument("--accountability")
  gs.add_argument("--checkin-cadence")
  ```

  Dispatch on `args.sub`: `new` calls `docs.create_goal`; `set` calls `docs.update_goal` with title/body/status plus the supplied nullable fields. Emit `_d(goal)` for JSON and `f"{g.slug}  {g.title}"` for human output.

  To make omitted versus empty distinguishable, declare nullable CLI update arguments with `default=argparse.SUPPRESS`, build keyword arguments only for attributes that exist, and let the service normalize supplied blank strings:

  ```python
  changes = {
      field: getattr(args, field)
      for field in (
          "title", "body", "status", "measure", "target",
          "accountability", "checkin_cadence",
      )
      if hasattr(args, field)
  }
  g = docs.update_goal(conn, args.slug, actor=args.actor, **changes)
  ```

  This keeps `docs._MISSING` private: omitted fields never enter `changes`, while `--accountability ""` reaches the service and becomes SQL `NULL`.

- [ ] **Run goal CLI tests until green.**

  Run: `uv run pytest -q tests/test_cli.py -k goal`

  Expected: all goal CLI tests pass.

- [ ] **Commit the CLI surface.**

  ```bash
  git add src/onigiri/cli.py tests/test_cli.py
  git commit -m "feat: add goal accountability CLI"
  ```

---

## Task 5: Add goal queries, routes, validation, and history

**Files:**

- Modify: `src/onigiri/query.py`
- Modify: `src/onigiri/web/views.py`
- Modify: `src/onigiri/web/api.py`
- Modify: `tests/test_query.py`
- Modify: `tests/test_web_views.py`
- Modify: `tests/test_web_api.py`

- [ ] **Write query, page-route, and API tests first.**

  Cover:

  - `query.list_goals` orders by `updated_at DESC, slug`, filters status, and honors limit;
  - `query.goal_count(status='active')` is not capped;
  - `/goals` lists goals and filters by status;
  - `/goals/{slug}` returns 404 when absent and otherwise includes all editable fields, advancing work, and only that goal’s history;
  - a note and goal sharing a slug do not mix event history;
  - `POST /api/goals/{slug}` persists all fields and returns the row;
  - empty/whitespace accountability and cadence become JSON `null`;
  - unknown fields and invalid statuses return 422;
  - an unknown goal returns 404;
  - a successful edit writes `goal_slug` and leaves `note_slug` null.

- [ ] **Run the focused tests and confirm the routes/functions are absent.**

  Run: `uv run pytest -q tests/test_query.py tests/test_web_views.py tests/test_web_api.py -k goal`

  Expected: failures are 404s or missing attributes/functions.

- [ ] **Replace `all_goals` with bounded goal queries.**

  Implement:

  ```python
  def list_goals(
      conn: sqlite3.Connection,
      *,
      status: str | None = None,
      limit: int = 200,
  ) -> list[Goal]:
      sql = "SELECT * FROM goal"
      params: list[object] = []
      if status is not None:
          sql += " WHERE status = ?"
          params.append(status)
      sql += " ORDER BY updated_at DESC, slug LIMIT ?"
      params.append(limit)
      return [Goal.from_row(row) for row in conn.execute(sql, params)]


  def goal_count(conn: sqlite3.Connection, *, status: str | None = None) -> int:
      if status is None:
          row = conn.execute("SELECT count(*) FROM goal").fetchone()
      else:
          row = conn.execute(
              "SELECT count(*) FROM goal WHERE status = ?", (status,)
          ).fetchone()
      return int(row[0])
  ```

- [ ] **Add goal routes through service/query helpers only.**

  Add `/goals` with `status: Literal[docs.GOAL_STATUSES] | None` and render `goals.html` from `query.list_goals`. Add `/goals/{slug}` that uses `docs.get_goal`, returns the existing 404 template when absent, resolves touching `advances` links through `links_mod.links_for` plus `query.item_by_id`, de-duplicates items by id, and renders `goal.html` with `events.for_goal(conn, slug)`.

  Update Summary’s route context now, even though its template lands in Task 6:

  ```python
  "active_goals": query.list_goals(conn, status="active", limit=5),
  "active_goal_count": query.goal_count(conn, status="active"),
  ```

- [ ] **Add the strict Goal edit model and endpoint.**

  In `web/api.py`, import `field_validator` and define:

  ```python
  class GoalEdit(BaseModel):
      model_config = ConfigDict(extra="forbid")

      title: str
      body: str
      status: Literal[docs.GOAL_STATUSES]
      measure: str | None = None
      target: str | None = None
      accountability: str | None = None
      checkin_cadence: str | None = None

      @field_validator(
          "measure", "target", "accountability", "checkin_cadence", mode="before"
      )
      @classmethod
      def blank_to_none(cls, value: object) -> object:
          if isinstance(value, str):
              cleaned = value.strip()
              return cleaned or None
          return value
  ```

  `POST /api/goals/{slug}` calls `docs.update_goal(..., actor='human')`, returns `asdict(goal)`, and translates only `KeyError` to 404. Let Pydantic own 422 responses.

- [ ] **Run the focused tests until green.**

  Run: `uv run pytest -q tests/test_query.py tests/test_web_views.py tests/test_web_api.py -k goal`

  Expected: all goal-focused tests pass.

- [ ] **Commit the web backend.**

  ```bash
  git add src/onigiri/query.py src/onigiri/web/views.py src/onigiri/web/api.py tests/test_query.py tests/test_web_views.py tests/test_web_api.py
  git commit -m "feat: add goal web services"
  ```

---

## Task 6: Build the dedicated Goals UI and compact Summary overview

**Files:**

- Create: `src/onigiri/web/templates/goals.html`
- Create: `src/onigiri/web/templates/goal.html`
- Modify: `src/onigiri/web/templates/base.html`
- Modify: `src/onigiri/web/templates/summary.html`
- Modify: `src/onigiri/web/static/app.js`
- Modify: `src/onigiri/web/static/app.css`
- Modify: `tests/test_web_views.py`
- Modify: `tests/test_web_assets.py`

- [ ] **Write rendered-contract and asset tests first.**

  Assert that:

  - global nav order is `Summary, Table, Board, Notes, Goals, Charts`;
  - Summary’s `.active-goals-section` shows the total, no more than five recently updated active goals, detail links, and `View all goals`;
  - closed goals do not appear in the compact Summary section;
  - `goals.html` uses visible `<label>` elements and renders optional metadata only when present;
  - `goal.html` has one labeled control for every editable field, advancing-work links, and actor-attributed history;
  - `app.js` posts goal edits to `/api/goals/` and handles non-200 responses with the shared toast;
  - CSS colors `main a` with `var(--accent)`, defines `:focus-visible`, and includes a narrow-layout rule for `.goal-editor` and nav wrapping.

- [ ] **Run the web tests and confirm templates/assets are missing.**

  Run: `uv run pytest -q tests/test_web_views.py tests/test_web_assets.py -k "goal or nav or summary or link"`

  Expected: template-not-found and missing-contract failures.

- [ ] **Create the list and detail templates.**

  `goals.html` must contain a visible Status label and select (`all`, then `docs.GOAL_STATUSES` supplied as `goal_statuses`), submit with GET, and a `.goal-list` whose rows link to `/goals/{slug}` and conditionally show measure, target, accountability, and check-in cadence.

  `goal.html` must contain:

  - a Goals breadcrumb;
  - `<form class="goal-editor" data-slug="{{ goal.slug }}">`;
  - labeled title, body, status, measure, target, accountability, and check-in-cadence controls whose names match `GoalEdit` exactly;
  - a `Save goal` submit button;
  - an Advancing work list linking to `/item/{key}`;
  - an event-history table showing timestamp, field, old, new, and actor, with the existing `actor-agent`/`actor-human` classes.

  Pass `goal_statuses=docs.GOAL_STATUSES` from both goal routes instead of duplicating the status vocabulary in templates.

- [ ] **Replace Summary’s old goal presentation with the compact active list.**

  Render `.active-goals-section` whenever `active_goal_count > 0`, show the count in the heading, list the supplied five rows, and always include `<a href="/goals">View all goals</a>`. Update the empty-state condition to include `active_goal_count == 0`. Do not restore any Unfiled content or query advancing work on Summary.

- [ ] **Add the Goals nav and save behavior.**

  Insert `<a href="/goals">Goals</a>` between Notes and Charts. In `app.js`, add a DOMContentLoaded handler that:

  ```javascript
  const form = document.querySelector(".goal-editor");
  if (!form) return;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const fields = new FormData(form);
    const payload = {
      title: fields.get("title"),
      body: fields.get("body"),
      status: fields.get("status"),
      measure: fields.get("measure"),
      target: fields.get("target"),
      accountability: fields.get("accountability"),
      checkin_cadence: fields.get("checkin_cadence"),
    };
    let response;
    try {
      response = await fetch(`/api/goals/${encodeURIComponent(form.dataset.slug)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } catch (error) {
      toast("Could not reach the server; the goal was not saved.");
      return;
    }
    if (response.ok) {
      toast("Saved.");
      return;
    }
    let message = `Save failed (${response.status}).`;
    try {
      const body = await response.json();
      if (body && body.error) message = body.error;
    } catch (error) {
      // Keep the status-based message for non-JSON responses.
    }
    toast(message);
  });
  ```

- [ ] **Add accessible, narrow-safe styles without changing the board layout.**

  Add `main a { color: var(--accent); }`, a two-column `.goal-editor` grid with `.goal-field-body` spanning both columns, shared label/control styling, and `.goal-list` row styling. Add:

  ```css
  :focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }

  @media (max-width: 600px) {
    nav {
      flex-wrap: wrap;
      gap: 0.5rem 0.75rem;
    }

    nav .search {
      flex-basis: 100%;
      margin-left: 0;
    }

    nav .search input,
    .goal-editor input,
    .goal-editor textarea,
    .goal-editor select {
      width: 100%;
      min-width: 0;
    }

    .goal-editor {
      grid-template-columns: minmax(0, 1fr);
    }

    .goal-field-body {
      grid-column: auto;
    }
  }
  ```

  Keep every literal color inside `:root`/dark `:root`; use existing variables elsewhere.

- [ ] **Run the web tests until green.**

  Run: `uv run pytest -q tests/test_web_views.py tests/test_web_api.py tests/test_web_assets.py`

  Expected: all pass.

- [ ] **Commit the Goals UI.**

  ```bash
  git add src/onigiri/web/templates/goals.html src/onigiri/web/templates/goal.html src/onigiri/web/templates/base.html src/onigiri/web/templates/summary.html src/onigiri/web/static/app.js src/onigiri/web/static/app.css tests/test_web_views.py tests/test_web_assets.py
  git commit -m "feat: add dedicated goals UI"
  ```

---

## Task 7: Align current documentation and remove stale core-voice guidance

**Files:**

- Modify: `README.md`
- Modify: `AGENTS.md`
- Modify: `CLAUDE.md`
- Modify: `docs/models.md`
- Modify: `docs/web.md`
- Modify: `docs/routines.md`
- Modify: `docs/spec.md`
- Modify: `docs/specs/2026-08-08-onigiri-voice.md`
- Delete: `docs/voice.md`

- [ ] **Update the current user and agent documentation.**

  - README: describe core, test gate, routines, and web; remove Voice; add `oni goal new`, `oni goal set`, and the Goals route; make `oni brief` omit unfiled.
  - AGENTS/CLAUDE: remove triage/capture/doctor examples; say project work always follows the four-level hierarchy and loose content is a note.
  - `docs/models.md`: document project-only null parents, no triage fields, the two goal placeholders, and exact-one-of three event addresses.
  - `docs/web.md`: document Goals list/detail/API and compact active goals on Summary; state Table/Board are item-only.
  - `docs/routines.md`: remove unfiled from brief/export descriptions.
  - `docs/spec.md`: add a prominent opening notice that its inbox/voice sections are superseded by the approved 2026-09-01 design; do not silently rewrite the historical rationale.
  - dated voice spec: add a status note that core extraction happened by explicit product decision before parity, while the separate `onigiri-voice` architecture remains future work.
  - delete the obsolete core `docs/voice.md` guide.

- [ ] **Scan maintained surfaces for stale behavior.**

  Run:

  ```bash
  rg -n "oni (triage|capture|doctor)|triaged_at|query\.unfiled|unfiled" README.md AGENTS.md CLAUDE.md docs/models.md docs/web.md docs/routines.md src tests
  ```

  Expected: no matches. Dated designs/plans outside that maintained-file list may retain historical mentions with their status notes.

- [ ] **Run documentation-adjacent smoke tests.**

  Run: `uv run pytest -q tests/test_smoke.py tests/test_cli.py tests/test_web_app.py`

  Expected: all pass.

- [ ] **Commit documentation cleanup.**

  ```bash
  git add README.md AGENTS.md CLAUDE.md docs/models.md docs/web.md docs/routines.md docs/spec.md docs/specs/2026-08-08-onigiri-voice.md docs/voice.md
  git commit -m "docs: align core around work notes and goals"
  ```

---

## Task 8: Full verification, live migration, and browser smoke test

**Files:**

- Modify only if a verification failure proves a defect in an in-scope file.

- [ ] **Run static stale-reference checks.**

  Run: `rg -n "triaged_at|query\.unfiled|TRIAGE_TABLES|mark_triaged|from onigiri import .*capture|config\.Voice|settings\.voice" src tests`

  Expected: no matches.

- [ ] **Run the complete automated suite.**

  Run: `uv run pytest -q`

  Expected: all tests pass with no skips newly introduced by this work.

- [ ] **Exercise the CLI against an isolated store.**

  Use a new explicit temporary directory path returned by `mktemp -d`, then run source-tree `uv run oni` with that path in `ONIGIRI_HOME`. Create `project -> epic -> story -> task`, create a note, create a goal with accountability/cadence, clear those fields with `goal set`, and inspect every result with `--json --actor agent:codex`. Confirm a parentless task exits 2 and neither `triage` nor `capture` appears in `uv run oni --help`.

- [ ] **Back up and migrate the real local store through the application.**

  Stop the existing development server. Copy the database and its `-wal`/`-shm` companions, when present, to timestamped backup filenames in the same Onigiri data directory before opening it with the new code. Start `uv run oni serve --port 8766`; this application startup is the authorized migration path. Query through `oni` rather than ad-hoc SQL to confirm notes and goals remain and no parentless work is returned.

- [ ] **Smoke-test the UI in the in-app browser.**

  Visit Summary, Table, Board, Notes, Goals, and Charts. Confirm:

  - nav order and every route return 200;
  - Summary has no Unfiled section and shows at most five active goals plus total;
  - Table and Board contain the full work hierarchy but no note/goal rows;
  - Notes and Goals have separate list/detail URLs;
  - a goal edit saves, clears accountability/cadence, and survives reload;
  - an invalid goal payload produces 422 and an unknown goal produces 404;
  - at a 375px viewport on `/goals` and one goal detail, `document.documentElement.scrollWidth <= window.innerWidth`;
  - in simulated dark mode, the computed contrast ratio for a content link against `--bg` is at least 4.5:1;
  - keyboard Tab shows a visible focus ring.

  Recheck the previously observed global-search Enter behavior. If it still fails, record it as a separate bug because search behavior and the deferred responsive Board redesign are outside this change.

- [ ] **Inspect the final diff and schema changes.**

  Run: `git status --short`

  Run: `git diff --check HEAD~7..HEAD`

  Run: `git log --oneline -10`

  Expected: only planned changes, no whitespace errors, and reviewable commits in task order.

- [ ] **Record any verification-only repair in a focused commit.**

  If verification required a repair, rerun the failing narrow test plus `uv run pytest -q`, then stage only the repaired files and commit with a message naming the defect. If no repair was needed, do not create an empty commit.
