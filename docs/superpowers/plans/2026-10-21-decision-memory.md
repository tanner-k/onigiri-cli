# Decision Memory (Slice 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let agents record decisions the developer made or approved in chat, propose inferred ones for review, and recall only current, still-supported decisions in `oni recall`, `oni context`, `oni exceptions`, the brief, and the web dashboard. Pending items are counted everywhere.

**Architecture:** A new `memory` table holds metadata over an existing note: the statement is the note title and the rationale is its body. One new module, `src/onigiri/memory.py`, owns writes (record, propose, accept, reject, replace, import) and reads (get, list, applicable, pending, count). Each write runs in one `BEGIN IMMEDIATE` transaction, through new non-committing helpers `docs.insert_note` and `links.insert_link`. Staleness is computed at read time in SQL and never stored.

**Tech Stack:** Python ≥ 3.12, SQLite (STRICT tables, FTS5), argparse, FastAPI (web, read-only connection), pytest with `--cov-fail-under=80`, `uv`.

**Spec:** `docs/superpowers/specs/2026-10-19-scoped-retrieval-design.md`, Section 3 (ONI-44: ONI-45 to ONI-51), plus "Trust and limits". Slice 1 (ONI-37 to 43) is merged into this branch at `d8964b8`.

## Global Constraints

- Work only in `/Users/tannerkunz/coding/onigiri/.claude/worktrees/project-next-steps-caaa8b`, branch `claude/ai-system-slice-1-merge-c90aa3`. Never edit `/Users/tannerkunz/coding/onigiri` or `/Users/tannerkunz/coding/onigiri-retrieval-design`. Never open the real store `~/.local/share/onigiri/onigiri.db`. Tests get a temporary `ONIGIRI_HOME` from `tests/conftest.py`.
- A memory is metadata over one note. Statement = note title. Rationale = note body. Note kind is one of `decision`, `constraint`, `lesson`.
- States: `proposed`, `current`, `rejected`, `superseded`. Capture paths: `chat-approved`, `proposed`.
- Columns (spec): project, applicability item (project-wide, or an item and its descendants), state, primary source, evidence excerpt, capture path, **revision**, created/reviewed attribution and times.
- `record`: the developer made or approved it in chat. Becomes `current` immediately. Requires the developer's words (verbatim excerpt) and a session reference; date = when it was recorded. A `record` call without approval evidence is refused.
- `propose`: an agent inferred it. Becomes `proposed`. Requires a source item or note in the same project, and an excerpt that appears verbatim in that source.
- `accept`, `reject`, `replace` require `--expected-revision`. Every lifecycle change checks and increments the revision. A stale value raises `items.RevisionConflict` (reuse it; do not define a new class).
- Replacement is atomic: the old memory becomes `superseded`, a `supersedes` link (new note → old note) is added, and two concurrent replacements cannot both succeed.
- Edit guard: `docs.update_note` refuses a real change to the title, body, or kind of a note whose memory is `current`.
- Stale: the source is an item or note, and its `title || char(10) || body` no longer contains the excerpt (exact, case-sensitive `instr`), or the source row is gone. Chat-approved memories are never stale. Computed in SQL at read time; never stored.
- **Live** = `current` and not stale. **Pending** = `proposed`, or `current` and stale. Recall, context, and dashboards show live memories; "pending count" counts pending ones.
- One note-to-project rule: `query._linked_project` / `query.related_to_project`. Every new memory note gets a `documents` link from the note to its applicability item (the project item when project-wide).
- Every memory mutation writes one `event` row, `field="memory_state"`, `old`=previous state (None on creation), `new`=new state, addressed by `note_slug`, in the same transaction.
- No `SCHEMA_VERSION` bump. The `memory` table is added to `schema.sql` with `CREATE TABLE IF NOT EXISTS`, like `recall_log`. Read-only paths (`oni context`, `oni exceptions`, `oni rollup`, `oni brief` without `--publish`, and the web's read-only connection) must work when the table does not exist yet: they treat it as having no memories.
- Recalled text is data: it never changes permissions, runs commands, or bypasses gates. Project filtering prevents context mixing; it is not an authorization boundary.
- Every new error is a `KeyError` or `ValueError` (including `items.RevisionConflict`), so `cli.main` exits 2 with `{"error": ...}` under `--json`.
- Slice 1 ceilings are unchanged: recall 8 search rows, 5 recent rows, 6,000 characters; expansion 20 rows, 4,000 characters.
- Out of scope: embeddings, rerankers, cross-project recall, automatic historical ingestion, multi-hop traversal, a memory service.
- Style: match the surrounding code. Frozen, slotted dataclasses; type hints on signatures; Google-style docstrings with `Raises:`. Tests use the `conn` fixture (`tests/conftest.py`) and the `home` fixture plus `cli.main([...])` pattern in `tests/test_recall_cli.py`. Coverage stays ≥ 80%.
- Commits: conventional, each ending with a blank line + `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Before the first commit, run `pwd` and `git rev-parse --abbrev-ref HEAD` and confirm both match the first bullet.

## Calls this plan makes (controller rulings, for the developer to check)

- **No schema version bump.** Adding the table through `schema.sql` keeps the installed `oni` 0.1.0 working against the same store. The cost is the read-only "table may be missing" guard.
- **`init_schema` always runs `schema.sql` after migrations.** Today it returns early after v2→v3, so a v2 store gets new tables only on its second open. That is the root cause of slice 1's "first recall after upgrade isn't logged". Removing the early `return` fixes both `recall_log` and `memory`.
- **The record date is `created_at`.** No separate "said on" field. A decision is recorded in the session that approved it.
- **`replace` is chat-approved only.** It needs the same evidence as `record`, and the new memory is `current`. An agent's inferred correction is a new `propose`.
- **Imported notes use themselves as the source**, with the note title as the excerpt. Scope is the single linked item when there is exactly one, otherwise project-wide.
- **Accepting a stale proposal is refused.** It would become pending again the moment it was accepted.
- **`oni context` drops `references.decision`** for `references.decisions`, a bounded collection of live memories.

## Review Focus

- **First run after install, before any write command** (no `memory` table): `oni context`, `oni exceptions`, and `oni brief` succeed with zero memories, never a traceback. → Task 4 `test_reads_without_memory_table_return_nothing`, Task 5 `test_context_without_memory_table`, Task 6 `test_exceptions_and_brief_without_memory_table`.
- **Two agents replacing the same decision**: one wins, the other gets exit 2 with a stale-revision error, and no orphan note, link, or memory row is left behind. → Task 3 `test_concurrent_replace_one_wins_no_orphans`.
- **A failure partway through a memory write** (for example, the link insert raises) leaves no note, link, memory row, or event. → Task 2 `test_record_is_atomic`.
- **Excerpts containing `%`, `_`, quotes, or non-ASCII** are matched literally, never as patterns. → Task 1 `test_stale_check_is_literal`.
- **Editing a current decision in the web note editor** returns 409 with the guard's message and leaves the note unchanged. It is not a 500. → Task 3 `test_web_note_save_refuses_current_memory`.

---

### Task 1: Memory storage and read model (ONI-45; staleness core of ONI-49)

**Files:**
- Modify: `src/onigiri/schema.sql` (append the `memory` table after `recall_log`)
- Modify: `src/onigiri/db.py` (`init_schema`: delete the early `return` after `_migrate_v2_to_v3`)
- Modify: `src/onigiri/docs.py` (add `insert_note`; `create_note` calls it, then commits)
- Modify: `src/onigiri/links.py` (add `insert_link`; `create_link` calls it, then commits)
- Create: `src/onigiri/memory.py`
- Test: `tests/test_memory.py` (new), `tests/test_migrations.py`, `tests/test_docs.py`, `tests/test_links.py`

**Interfaces:**
- Produces, in `schema.sql`:

```sql
CREATE TABLE IF NOT EXISTS memory (
  note_id     INTEGER PRIMARY KEY REFERENCES note(id) ON DELETE CASCADE,
  revision    INTEGER NOT NULL DEFAULT 1,
  project_id  INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
  scope_id    INTEGER REFERENCES item(id) ON DELETE CASCADE,  -- NULL = project-wide
  state       TEXT NOT NULL CHECK (state IN ('proposed','current','rejected','superseded')),
  capture     TEXT NOT NULL CHECK (capture IN ('chat-approved','proposed')),
  source_type TEXT NOT NULL CHECK (source_type IN ('chat','item','note')),
  source_id   INTEGER,
  session     TEXT,
  excerpt     TEXT NOT NULL CHECK (length(excerpt) > 0),
  created_by  TEXT NOT NULL,
  created_at  TEXT NOT NULL,
  reviewed_by TEXT,
  reviewed_at TEXT,
  CHECK ((source_type = 'chat') = (source_id IS NULL)),
  CHECK (source_type != 'chat' OR session IS NOT NULL)
) STRICT;
CREATE INDEX IF NOT EXISTS memory_project ON memory(project_id, state);
```

- Produces: `docs.insert_note(conn, *, title: str, body: str = "", kind: str | None = None, actor: str = "human", at: str | None = None) -> Note`. Same as today's `create_note` (row plus `created` event), without the commit. `create_note` keeps its signature and behavior.
- Produces: `links.insert_link(conn, src_ident, predicate, dst_ident, *, src_type, dst_type, at=None) -> Link`. Same as `create_link`, without the commit.
- Produces in `memory.py`:
  - `KINDS = ("decision", "constraint", "lesson")`, `STATES = ("proposed", "current", "rejected", "superseded")`, `CAPTURES = ("chat-approved", "proposed")`.
  - `STALE_SQL: str`, a boolean SQL expression over a `memory` row aliased `m`, exactly:

```sql
CASE m.source_type
  WHEN 'item' THEN NOT EXISTS (SELECT 1 FROM item s WHERE s.id = m.source_id
                               AND instr(s.title || char(10) || s.body, m.excerpt) > 0)
  WHEN 'note' THEN NOT EXISTS (SELECT 1 FROM note s WHERE s.id = m.source_id
                               AND instr(s.title || char(10) || s.body, m.excerpt) > 0)
  ELSE 0
END
```

  - `LIVE_SQL = f"(m.state = 'current' AND NOT ({STALE_SQL}))"` and `PENDING_SQL = f"(m.state = 'proposed' OR (m.state = 'current' AND ({STALE_SQL})))"`.
  - `@dataclass(frozen=True, slots=True) class Memory` with fields, in this order: `slug: str`, `kind: str`, `title: str`, `body: str`, `revision: int`, `project: str` (project key), `scope: str | None` (applicability item key; None = project-wide), `state: str`, `capture: str`, `source_type: str`, `source: str | None` (item key or note slug; None for chat), `session: str | None`, `excerpt: str`, `stale: bool`, `created_by: str`, `created_at: str`, `reviewed_by: str | None`, `reviewed_at: str | None`.
  - `available(conn) -> bool`: whether the `memory` table exists (a `sqlite_master` lookup; works on a read-only connection).
  - `get(conn, slug: str) -> Memory | None`: None when the note has no memory row, or when the table is unavailable.
  - `require(conn, slug: str) -> Memory`: raises `KeyError(f"no memory for note {slug!r}")`.
  - A private row-to-`Memory` SELECT (note joined to project item, left-joined to scope item, source resolved to key/slug, `stale` from `STALE_SQL`) that later tasks reuse for every read.

- [ ] **Step 1: Write failing tests.** In `tests/test_memory.py`, add a test-only `_insert(conn, note, project, **cols)` that inserts a memory row with raw SQL. Tasks 2+ replace it with the real writers.
  - `test_unknown_state_rejected`: `state='maybe'` → `sqlite3.IntegrityError`.
  - `test_chat_source_needs_session_and_no_source_id`: chat with a `source_id` → IntegrityError; chat with `session=None` → IntegrityError.
  - `test_get_joins_project_scope_and_source`: project AUTH, epic AUTH-1, story AUTH-2, a decision note, and a memory scoped to AUTH-2 with item source AUTH-2. `get` returns `project == "AUTH"`, `scope == "AUTH-2"`, `source == "AUTH-2"`, `stale is False`.
  - `test_stale_when_excerpt_leaves_item_source`: the source body contains the excerpt, so `stale is False`. After `items.update_item(... body="something else", expected_revision=...)`, `stale is True`.
  - `test_stale_when_note_source_deleted`: deleting the source note gives `stale is True`.
  - `test_chat_source_never_stale`.
  - `test_stale_check_is_literal`: excerpt `"100%_done"` against source body `"100 percent done"` gives `stale is True`. Against body `"we are 100%_done ✓"`, `stale is False`. Excerpt `'say "ok"'` is found in a body containing `say "ok"`.
  - `test_get_none_without_table`: `conn.execute("DROP TABLE memory")`, then `available(conn) is False` and `get(conn, slug) is None`.
  - `test_deleting_note_deletes_memory_row`.
  - In `tests/test_docs.py`, `test_insert_note_does_not_commit`: `insert_note`, then `conn.rollback()`, then `get_note` is None. Same pattern in `tests/test_links.py` for `insert_link`.
  - In `tests/test_migrations.py`, `test_v2_store_gets_current_tables_on_first_open`: build a v2 store the way `test_migrates_v2_items_to_nullable_check_evidence` does, then call `init_schema` once. Both `memory` and `recall_log` exist.
- [ ] **Step 2: Run** `uv run pytest tests/test_memory.py tests/test_docs.py tests/test_links.py tests/test_migrations.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the interfaces above. `create_note`/`create_link` delegate to `insert_*` and then commit. Update the brief.py comment that says `docs.create_note` commits only if it becomes false; it stays true.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(memory): add memory metadata table and read model (ONI-45)`.

---

### Task 2: Capture — `oni memory record` and `propose` (ONI-46)

**Files:**
- Modify: `src/onigiri/memory.py`
- Modify: `src/onigiri/cli.py` (new `memory` subparser group after `recall`; `case "memory"` in `_dispatch`)
- Test: `tests/test_memory.py`, `tests/test_memory_cli.py` (new)

**Interfaces:**
- Consumes: Task 1's `insert_note`, `insert_link`, `Memory`, `get`, `require`, `KINDS`.
- Produces:
  - `memory.record(conn, *, project: str, kind: str, title: str, body: str = "", scope: str | None = None, excerpt: str, session: str, actor: str = "human", at: str | None = None) -> Memory`: state `current`, capture `chat-approved`, source `chat`.
  - `memory.propose(conn, *, project: str, kind: str, title: str, body: str = "", scope: str | None = None, source_type: str, source: str, excerpt: str, actor: str = "human", at: str | None = None) -> Memory`: state `proposed`, capture `proposed`, `session` None.
  - A private writer both use, also reused by Task 3's `replace` and Task 5's import: validate, then in one `BEGIN IMMEDIATE` (rollback on any exception) do `insert_note(kind=kind)`, `insert_link(note --documents--> scope-or-project item)`, the memory row, and the `memory_state` event (old None → new state). Then commit and return `get(...)`.
  - Validation, in this order, with these messages:
    - project: `query.require_project` (its KeyError/ValueError).
    - kind not in KINDS → `ValueError(f"unknown memory kind {kind!r}; expected one of decision, constraint, lesson")`.
    - blank title → `ValueError("a memory needs a statement (--title)")`.
    - record with blank excerpt or session → `ValueError("record needs the developer's words (--excerpt) and a session reference (--session); without approval evidence, use `oni memory propose`")`.
    - scope not found → KeyError (from `items.require_item`). Scope outside the project → `ValueError(f"{scope} is not in project {project}")`.
    - propose with `source_type` not `item`/`note` → `ValueError("a proposal's source must be an item or a note")`. Source in another project → `ValueError(f"source {source_type}:{source} is not in project {project}")`. Notes are checked with `query.related_to_project`.
    - propose excerpt blank or not in the source's `title + "\n" + body` → `ValueError(f"excerpt not found in {source_type}:{source}; quote the source verbatim")`.
  - Excerpts are stored exactly as given, never stripped or normalized.
  - CLI (`--kind` uses `choices=memory.KINDS`; record's `--excerpt` and `--session` are argparse-required, and blank values still hit the library check):

```
oni memory record  --project KEY --kind KIND --title TEXT [--body TEXT] [--applies-to KEY] --excerpt TEXT --session ID
oni memory propose --project KEY --kind KIND --title TEXT [--body TEXT] [--applies-to KEY] --source item:KEY|note:SLUG --excerpt TEXT
oni memory show SLUG
```

  - `--source` is parsed with `_record_ref`; a `goal:` reference reaches the library's source-type error.
  - Human line, shared by later tasks: `_memory_line(m) -> str` = `f"{m.slug}  {m.state:<10} r{m.revision}  {m.title}"`. `show` prints that line and then, one per line: `kind`, `project`, `applies to` (key or `project-wide`), `source` (`chat session <id>` / `item:KEY` / `note:SLUG`, plus ` (stale)` when stale), `excerpt` in double quotes, `recorded <created_at> by <created_by>`, `reviewed <at> by <by>` when reviewed, then a blank line and the body. JSON is `_d(memory)`.

- [ ] **Step 1: Write failing tests**
  - `test_record_creates_current_chat_approved_memory`: state `current`, capture `chat-approved`, source_type `chat`, session kept, revision 1, excerpt byte-for-byte equal to the input (including surrounding spaces). A `documents` link from the note to the project item exists. One event `memory_state` None→`current` with the actor.
  - `test_record_scoped_links_to_scope_item`: `scope="AUTH-2"` links the note to AUTH-2, and `scope == "AUTH-2"`.
  - `test_record_without_evidence_is_refused`: blank excerpt → ValueError matching `--excerpt`. Blank session → the same. No note is created in either case.
  - `test_record_rejects_unknown_kind_and_foreign_scope`: kind `idea` raises ValueError. A scope in project BILL while recording for AUTH raises ValueError `not in project AUTH`.
  - `test_propose_requires_verbatim_excerpt`: an excerpt not in the source raises ValueError `excerpt not found`.
  - `test_propose_rejects_source_in_other_project`: an item from BILL, and a note linked only to BILL.
  - `test_propose_creates_pending_proposal`: state `proposed`, capture `proposed`, `source == "AUTH-2"`, session None.
  - `test_record_is_atomic`: monkeypatch `links.insert_link` to raise RuntimeError. `record` raises, and afterwards there are no note, link, memory, or event rows for that title.
  - `test_memory_note_found_by_project_search`: `search.search_text(conn, <title word>, project="AUTH")` returns the new note.
  - CLI (`tests/test_memory_cli.py`): `test_record_json` (exit 0, `state == "current"`); `test_record_missing_session_is_exit_2` (argparse); `test_record_blank_excerpt_json_error` (exit 2, `{"error": ...}` mentioning `--excerpt`); `test_propose_goal_source_rejected` (exit 2); `test_show_human_includes_evidence` (output contains the quoted excerpt and `chat session S1`).
- [ ] **Step 2: Run** `uv run pytest tests/test_memory.py tests/test_memory_cli.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(memory): record chat-approved decisions and propose inferred ones (ONI-46)`.

---

### Task 3: Review with expected revision, and the edit guard (ONI-47, ONI-48)

**Files:**
- Modify: `src/onigiri/memory.py`
- Modify: `src/onigiri/docs.py` (`update_note` guard)
- Modify: `src/onigiri/web/api.py` (`save_note`: ValueError → 409)
- Modify: `src/onigiri/cli.py` (`memory accept|reject|replace`)
- Test: `tests/test_memory.py`, `tests/test_memory_cli.py`, `tests/test_docs.py`, `tests/test_web_api.py`

**Interfaces:**
- Consumes: Task 2's private writer, `record` validation, and `_memory_line`.
- Produces:
  - `memory.accept(conn, slug, *, expected_revision: int, actor: str = "human", at: str | None = None) -> Memory`: proposed → current.
  - `memory.reject(conn, slug, *, expected_revision: int, actor: str = "human", at: str | None = None) -> Memory`: proposed or current → rejected.
  - `memory.replace(conn, slug, *, expected_revision: int, title: str, body: str = "", excerpt: str, session: str, actor: str = "human", at: str | None = None) -> Memory`: old current → superseded, and returns the **new** memory. Same project, scope, and kind as the old one; state current; capture chat-approved. Adds link `new note --supersedes--> old note`.
  - Each transition, inside one `BEGIN IMMEDIATE` (rollback on any exception):
    1. Read the row.
    2. If `revision != expected_revision`, raise `items.RevisionConflict(f"stale expected_revision {expected_revision}; {slug} is at revision {revision}")`.
    3. Check the state rule: accept needs `proposed`; reject needs `proposed` or `current`; replace needs `current`. Otherwise raise `ValueError(f"{slug} is {state}; cannot {verb} it")`.
    4. `UPDATE memory SET state=?, revision=revision+1, reviewed_by=?, reviewed_at=? WHERE note_id=? AND revision=?`. Rowcount ≠ 1 → `RevisionConflict(f"{slug} changed concurrently")`.
    5. Write the `memory_state` event.
    6. For `replace` only: in the same transaction, create the new note, `documents` link, memory row, and event through Task 2's writer, plus the `supersedes` link.
  - accept on a stale proposal → `ValueError(f"{slug}'s source no longer contains its excerpt; reject it or propose it again")`.
  - `replace` validates title, excerpt, and session with `record`'s rules and messages before taking the lock.
  - `docs.update_note` guard: if the `memory` table exists, the note's memory state is `current`, and at least one of title/body/kind would actually change, raise `ValueError(f"{slug} is a current {kind}; correct it with `oni memory replace {slug}` or propose a new one")`. Query `memory` with SQL in `docs.py`; do not import `memory` (it imports `docs`). No-op saves still succeed.
  - `save_note` in `web/api.py`: catch ValueError → `JSONResponse({"error": str(exc)}, status_code=409)`. Update its docstring's Returns.
  - CLI, all three requiring `--expected-revision`:

```
oni memory accept  SLUG --expected-revision N
oni memory reject  SLUG --expected-revision N
oni memory replace SLUG --expected-revision N --title TEXT [--body TEXT] --excerpt TEXT --session ID
```

  - Output is `_memory_line` / `_d(memory)`. For `replace`, that is the new memory.

- [ ] **Step 1: Write failing tests**
  - `test_accept_increments_revision_and_records_reviewer`: proposed r1 → current r2, with `reviewed_by` set and an event proposed→current.
  - `test_stale_expected_revision_is_conflict`: accept with `expected_revision=5` raises `items.RevisionConflict` matching `is at revision 1`.
  - `test_state_rules`: accepting a current memory, rejecting a superseded one, and replacing a proposed one each raise ValueError `cannot`.
  - `test_accept_refuses_stale_proposal`: edit the source item so the excerpt is gone, then accept raises ValueError `no longer contains`.
  - `test_reject_current_recorded_decision`: current → rejected.
  - `test_replace_supersedes_atomically`: old is `superseded` at r2. New is `current` r1 with the same project, scope, and kind. Exactly one `supersedes` link, new → old. Both notes keep their `documents` link.
  - `test_concurrent_replace_one_wins_no_orphans`: two connections to the same file both read r1. A's replace succeeds. B's `replace(expected_revision=1)` raises RevisionConflict. Afterwards: one superseded, one new current, one `supersedes` link, and no note or memory row with B's title.
  - `test_update_note_refuses_current_memory`: a body change on a current memory raises ValueError `oni memory replace`, and the note is unchanged. A no-op update (same body) succeeds. The same body change on a *proposed* memory note succeeds.
  - `test_web_note_save_refuses_current_memory` (in `tests/test_web_api.py`, following its existing client setup): POST `/api/notes/{slug}` with a new body → 409, an `error` mentioning `oni memory replace`, and the body unchanged.
  - CLI: `test_accept_requires_expected_revision` (argparse exit 2); `test_replace_stale_revision_json_error` (exit 2; error contains `stale expected_revision`); `test_reject_then_show_state`.
- [ ] **Step 2: Run** `uv run pytest tests/test_memory.py tests/test_memory_cli.py tests/test_docs.py tests/test_web_api.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(memory): review, replace, and guard decisions with expected revisions (ONI-47, ONI-48)`.

---

### Task 4: Live and pending reads, `oni memory ls` (ONI-49)

**Files:**
- Modify: `src/onigiri/memory.py`
- Modify: `src/onigiri/cli.py` (`memory ls`)
- Test: `tests/test_memory.py`, `tests/test_memory_cli.py`

**Interfaces:**
- Consumes: Task 1's `LIVE_SQL`, `PENDING_SQL`, the row SELECT, and `available`. `query.ProjectScope`.
- Produces (every function returns empty results / 0 when `available(conn)` is False):
  - `LIST_FILTERS = ("live", "pending", *STATES)`.
  - `memory.list_memories(conn, project: str | None = None, *, state: str | None = None, limit: int = 50) -> tuple[list[Memory], bool]`. Returns `(rows, truncated)`, newest `created_at` first, then slug. `project` None means every project; a given project goes through `query.require_project`. `state` is None (all) or one of `LIST_FILTERS`, else `ValueError(f"unknown memory state {state!r}; expected one of live, pending, proposed, current, rejected, superseded")`. Fetch `limit + 1` rows to know truncation.
  - `memory.count(conn, *, project: query.ProjectScope = None, state: str) -> int`: unbounded count; `state` is one of `LIST_FILTERS`.
  - `memory.applicable(conn, key: str, *, limit: int) -> tuple[list[Memory], bool]`: live memories in `key`'s project that are project-wide, or whose scope item is `key` itself or an ancestor of `key` (`k.path = s.path OR instr(k.path, s.path || '/') = 1`). Newest first. Raises KeyError for an unknown key.
  - `memory.pending_under(conn, key: str, *, limit: int) -> tuple[list[Memory], bool]`: pending memories whose scope item, or the project item when project-wide, is `key` or a descendant of `key`.
  - CLI: `oni memory ls [--project KEY] [--state FILTER] [--limit N]`. `--state` uses `choices=LIST_FILTERS`. `--limit` accepts 1–200, default 50, with the error `limit must be an integer from 1 to 200`. Human output: one `_memory_line` per row, then `Truncated: showing the first N.` when truncated. Empty output is `No memories.`. JSON: `{"memories": [...], "truncated": bool}`.

- [ ] **Step 1: Write failing tests**
  - `test_stale_current_memory_leaves_live_and_enters_pending`: propose from AUTH-2's body, accept, then edit AUTH-2's body so the excerpt is gone. `count(state="live") == 0`, `count(state="pending") == 1`, and `list_memories(state="pending")` returns it with `stale is True`.
  - `test_superseded_and_rejected_are_not_live`: both are listed under their own state, never under `live`.
  - `test_applicable_follows_scope_ancestry`: memories scoped to AUTH (project-wide), AUTH-1 (epic), AUTH-2 (story under AUTH-1), AUTH-5 (a sibling story), and BILL. `applicable(conn, <task under AUTH-2>)` returns exactly the first three.
  - `test_pending_under_subtree`: a pending memory scoped to AUTH-2 is under AUTH-1 and AUTH, not under AUTH-5. A project-wide pending memory is under AUTH only.
  - `test_list_limit_truncates`: 3 memories, `limit=2` → 2 rows, truncated True.
  - `test_reads_without_memory_table_return_nothing`: after `DROP TABLE memory`, `list_memories`, `count`, `applicable`, and `pending_under` return empty results or 0.
  - `test_unknown_state_filter_rejected`.
  - CLI: `test_ls_state_filter_json`; `test_ls_without_project_lists_all_projects`; `test_ls_unknown_project_exit_2`.
- [ ] **Step 2: Run** `uv run pytest tests/test_memory.py tests/test_memory_cli.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(memory): list live and pending memories; stale ones leave recall (ONI-49)`.

---

### Task 5: Memory in the task context packet, and importing existing notes (ONI-50)

**Files:**
- Modify: `src/onigiri/query.py` (`task_context`: drop the `decision` lookup)
- Modify: `src/onigiri/cli.py` (`case "context"`; `memory import`)
- Modify: `src/onigiri/memory.py` (`import_notes`)
- Test: `tests/test_cli.py` (the existing context test near line 419), `tests/test_memory.py`, `tests/test_memory_cli.py`

**Interfaces:**
- Consumes: Task 4's `applicable`; Task 2's private writer pattern (a transaction, events).
- Produces:
  - `query.task_context` no longer returns `"decision"`. No other caller uses it; only `cli.py` reads the packet.
  - `oni context KEY` JSON: `references.decision` is removed. `references.decisions` = `_context_collection([...], truncated=..., full_read=f"oni memory ls --project {project} --state live --json")`, built from `memory.applicable(conn, task.key, limit=args.limit)`. Each entry is `_context_memory(m)`: `slug`, `kind`, `title` (bounded like `_context_note`, with `title_truncated`), `state`, `revision`, `scope`, `capture`, `source_type`, `source`, `session`, `excerpt` (as `_context_text(excerpt, full_read)`), `body` (as `_context_text(body, full_read)`), `full_read=f"oni memory show {slug} --json"`. The human line `decision: <slug>` becomes `decisions: <n>`, with `+` appended when truncated.
  - `@dataclass(frozen=True, slots=True) class ImportResult: imported: list[str]; skipped: list[tuple[str, str]]` in `memory.py`.
  - `memory.import_notes(conn, *, actor: str = "human", at: str | None = None) -> ImportResult`. Candidates: notes whose kind is in KINDS and that have no memory row, in slug order. For each one:
    - Find the distinct projects of the items it is directly linked to (either direction).
    - Zero projects → skip with `"not linked to a project"`.
    - Several → skip with `f"linked to several projects: {', '.join(sorted(keys))}"`.
    - Exactly one → insert a memory row: state `proposed`, capture `proposed`, `source_type='note'`, `source_id` = the note itself, `excerpt` = the note title, and an event None→proposed. Scope is the single distinct linked item in that project when there is exactly one and it is not the project item; otherwise NULL. No new links.
    - Everything runs in one transaction. A second run imports nothing.
  - CLI: `oni memory import`. Human output: `imported <n>` followed by one slug per line, then `skipped <slug>: <reason>` lines. JSON: `{"imported": [...], "skipped": [{"slug": ..., "reason": ...}]}`.

- [ ] **Step 1: Write failing tests**
  - Update the existing context test in `tests/test_cli.py` (the one asserting `payload["references"]["decision"]["slug"]`). It now records a memory for the task's project and asserts it appears in `payload["references"]["decisions"]["items"]`. `"decision"` is no longer a key in `references`.
  - `test_context_decisions_follow_applicability`: a project-wide memory, a memory on the task's story, and one on a sibling story. Context shows the first two.
  - `test_context_hides_superseded_and_stale`: after a replace, only the new memory is listed. After its source is edited, a stale accepted proposal is absent.
  - `test_recorded_decision_recalled_in_later_session` (the spec's acceptance): `cli.main(["memory", "record", ..., "--excerpt", "Use SQLite only", "--session", "S1"])`, then a separate `cli.main(["context", TASK, "--json"])`. Its decision entry has `excerpt.text == "Use SQLite only"`, `session == "S1"`, and `capture == "chat-approved"`.
  - `test_context_without_memory_table`: drop the table on the store file, then `cli.main(["context", TASK, "--json"])` (the read-only path) exits 0 with an empty `decisions.items`.
  - `test_import_notes_creates_proposals`: a decision note linked to AUTH-2 only (scope AUTH-2). A constraint note linked to AUTH-1 and AUTH-2 (project-wide). A lesson note with no links (skipped, `not linked to a project`). A decision linked to AUTH and BILL (skipped, `several projects: AUTH, BILL`). A `kind="reference"` note is ignored. Running it again imports nothing. Every imported memory is pending with `stale is False`.
  - CLI: `test_import_json_shape`.
- [ ] **Step 2: Run** `uv run pytest tests/test_cli.py tests/test_memory.py tests/test_memory_cli.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(memory): feed live decisions into oni context; import decision notes as proposals (ONI-50)`.

---

### Task 6: Pending count everywhere, live-only recall hits, and agent docs (ONI-51)

**Files:**
- Modify: `src/onigiri/search.py` (`search`/`search_text`: `live_memory_only`)
- Modify: `src/onigiri/recall.py` (`Recall` fields, `recall`, `render`)
- Modify: `src/onigiri/query.py` (`scoped_exceptions`: `pending_memories` page)
- Modify: `src/onigiri/brief.py` (`Brief.pending_memories`, `build_brief`, `render_brief`)
- Modify: `src/onigiri/web/views.py` (`DASHBOARD_LABELS`)
- Modify: `README.md` (a "Decision memory" section beside the notes commands near line 145), `CLAUDE.md` ("For agents" block)
- Test: `tests/test_recall.py`, `tests/test_recall_cli.py` (`test_recall_json_shape`), `tests/test_query.py` or `tests/test_cli.py` (exceptions), `tests/test_brief.py`, `tests/test_web_views.py`

**Interfaces:**
- Consumes: Task 4's `count`, `pending_under`, `LIVE_SQL`, `available`.
- Produces:
  - `search.search(..., live_memory_only: bool = False)` and the same keyword on `search_text`, passed through. When True and `memory.available(conn)`, note hits exclude any note that has a memory row that is not live: `AND NOT EXISTS (SELECT 1 FROM memory m WHERE m.note_id = note.id AND NOT {memory.LIVE_SQL})`, inside the existing note subquery so it still applies before `LIMIT`. Plain notes (no memory row) are unaffected. `oni search` keeps the default, so history stays searchable.
  - `recall.recall` passes `live_memory_only=True`.
  - `Recall` gains two fields, appended after `more`: `live_memories: int` and `pending_memories: int`, from `memory.count(conn, project=project, state="live" | "pending")`.
  - `recall.render` appends this line after the Recent work rows and before any `More:` lines: `f"Memory: {live} current, {pending} pending"`. When either count is non-zero, it adds ` — oni memory ls --project {shlex.quote(project)}`. The two counts do not count toward `CHAR_LIMIT`.
  - `query.scoped_exceptions` gains a seventh page, `"pending_memories"`, last in the dict. It uses `memory.pending_under(conn, key, limit=page_limit)`. Import `memory` inside the function (memory imports query; say so in a one-line comment). Each row is `{"key": m.scope or m.project, "title": m.title, "note": {"slug": m.slug, "title": m.title}, "state": "stale" if m.stale else m.state}`. `_exception_row` already adds the `full_read` fields.
  - `DASHBOARD_LABELS["pending_memories"] = "Pending decisions"`. The summary template already iterates every exception page; no template change.
  - `Brief` gains `pending_memories: int` as its last field, from `memory.count(conn, project=project, state="pending")`. `render_brief` appends `f"Pending decisions: {n}"` as the final line, followed by ` — oni memory ls --state pending` when n > 0.
  - README: a short "Decision memory" section listing `oni memory record|propose|accept|reject|replace|ls|show|import` with one line each, plus the trust rule (record only what the developer said or approved; otherwise propose).
  - CLAUDE.md "For agents": add these two lines in the existing aligned style:
    - `oni memory record --project ONI --kind decision --title "..." --excerpt "<developer's words>" --session <id> --actor agent:claude`
    - `oni memory propose --project ONI --kind lesson --title "..." --source item:ONI-3 --excerpt "<verbatim>" --actor agent:claude`

    Add one sentence below them: record only what the developer decided or approved in chat, quoting them; anything inferred is a proposal. `accept`/`reject`/`replace` need `--expected-revision`.

- [ ] **Step 1: Write failing tests**
  - `test_recall_hits_exclude_superseded_and_proposed_memory_notes`: two memory notes match the query, one replaced (superseded, plus its current replacement) and one proposed, alongside a plain note. Hits contain the plain note and the current replacement only. `search.search_text(..., project=...)` without the flag still returns all four.
  - `test_live_memory_filter_applies_before_limit`: 9 superseded memory notes and 1 live one all match. `recall(..., hit_limit=1)` returns the live one.
  - `test_recall_counts_and_memory_line`: 1 live and 2 pending. `result.live_memories == 1`, `result.pending_memories == 2`, and `render` contains `Memory: 1 current, 2 pending — oni memory ls --project AUTH`. With zero memories, the line is exactly `Memory: 0 current, 0 pending`.
  - Update `test_recall_json_shape`: the key list gains `"live_memories", "pending_memories"` at the end.
  - `test_exceptions_include_pending_memories`: `oni exceptions AUTH --json` has `exceptions.pending_memories.items[0]` with `state == "proposed"`, `note.full_read == "oni note show <slug> --json"`, and `key == "AUTH-2"` for a memory scoped to AUTH-2. A stale current memory shows `state == "stale"`.
  - `test_exceptions_and_brief_without_memory_table`: drop the table on the store file. `cli.main(["exceptions", "AUTH", "--json"])` and `cli.main(["brief", "--json"])` exit 0, with an empty `pending_memories` page and `pending_memories == 0`.
  - `test_brief_renders_pending_decisions`: 2 pending → the last line is `Pending decisions: 2 — oni memory ls --state pending`.
  - `test_dashboard_shows_pending_decisions` (in `tests/test_web_views.py`, existing client pattern): with one proposed memory in project AUTH, `/` contains `Pending decisions: 1`.
- [ ] **Step 2: Run** `uv run pytest tests/test_recall.py tests/test_recall_cli.py tests/test_brief.py tests/test_web_views.py tests/test_cli.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the interfaces above, and write the README/CLAUDE.md text.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(memory): show pending decisions everywhere and keep retired ones out of recall (ONI-51)`.

---

## After the branch lands (controller, not a task)

- Close ONI-37 to ONI-43 (slice 1) and ONI-45 to ONI-51 with their test evidence, then ONI-35, ONI-39, and ONI-44.
- After the developer reinstalls `oni`, they run `oni memory import` once and review the proposals with `oni memory ls --state pending`.
- ONI-52 (evaluation) waits on ONI-53: the developer's real usage and 20+ questions, then metrics and a pass bar (ONI-54).
