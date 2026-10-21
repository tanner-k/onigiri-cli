# Scoped Recall (Slice 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give agents one cheap orientation command, `oni recall`, that combines project-scoped, injection-safe text search over epics, stories and notes, the most recent epics and stories, and one-hop expansion. Every call is logged for later evaluation.

**Architecture:** Extend `search.py` with a kind filter and a safe plain-text query builder. Add one new module, `src/onigiri/recall.py`, that composes search, recent work, expansion and logging. The CLI gains `oni recall` and new `oni search` flags. Logs go to a new `recall_log` table, never to `event`, because `brief.py` reads every event for the daily digest.

**Tech Stack:** Python ≥ 3.12, SQLite FTS5 (`porter unicode61`), argparse, pytest with `--cov-fail-under=80`, `uv`.

**Spec:** `docs/superpowers/specs/2026-10-19-scoped-retrieval-design.md` (same branch, `feat/scoped-recall`), Sections 1–2. Onigiri items ONI-37, 38, 40, 41, 42, 43.

## Global Constraints

- Work in `~/coding/onigiri-retrieval-design` on branch `feat/scoped-recall` (rebased onto `main` at `b10da74`). Never edit `~/coding/onigiri` (main checkout).
- Pilot ceilings, verbatim from the spec: recall shows **8 search rows, 5 recent rows, 6,000 characters total**; expansion shows **20 rows, 4,000 characters**. Truncation is always stated, with the command that shows the rest.
- Recall covers **epics, stories and notes**. Tasks appear only through `--expand`.
- One note-to-project rule: `query._linked_project` / `query.related_to_project` (a direct link to an item in the project path, either direction). Do not invent a second rule.
- Project scoping filters before `LIMIT`, as `search.search(project=...)` already does.
- Caller text is never interpreted as FTS5 syntax unless `oni search --raw` is used.
- Recall logging never writes `event` rows, and a logging failure never changes recall output or its exit code.
- Every new error is a `KeyError` or `ValueError`, so `cli.main` turns it into exit 2 with `{"error": ...}` under `--json`.
- Tests use the existing fixtures: `conn` (tests/conftest.py) and `home` / `run(...)` (tests/test_cli.py pattern). Coverage stays ≥ 80%.
- Commits: conventional, each ending with a blank line + `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Mutating `oni` calls use `--actor agent:claude`.

## Review Focus

- **Agent-supplied queries with FTS syntax** (`"`, `-`, `:`, `(`, `*`, `NEAR(`, a bare `AND`) must return results or an explicit no-match, never a traceback. → Task 2 `test_search_text_never_raises_on_fts_syntax`.
- **A `--project` value that is not a project** (unknown key, a task key, a prefix like `ON` for `ONI`) must be an exit-2 error, never silently unscoped. → Task 1 `test_search_non_project_key_is_rejected`, Task 3 `test_unknown_or_non_project_key_raises`.
- **Expansion across a cross-project link** (for example, a blocker in another project) must omit and count the far side, not show it. → Task 4 `test_expand_omits_and_counts_other_project_links`.
- **Logging failure** (locked or read-only store) must leave stdout and the exit code unchanged. → Task 5 `test_log_failure_does_not_change_output`.
- **Very long titles and snippets** must stay within the character ceiling, with truncation stated identically in JSON and human output. → Task 3 `test_char_ceiling_drops_rows_and_marks_truncation`.

---

### Task 1: Kind and project filters for `oni search` (ONI-37)

**Files:**
- Modify: `src/onigiri/search.py` (`search`)
- Modify: `src/onigiri/query.py` (add `require_project`)
- Modify: `src/onigiri/cli.py` (search parser near line 505; `case "search"` near line 812)
- Test: `tests/test_search.py`, `tests/test_cli.py`

**Interfaces:**
- Produces: `search.search(conn, query, *, want_items=True, want_notes=True, limit=20, project=None, kinds: Sequence[str] | None = None) -> list[SearchHit]`. `kinds` restricts item hits to those kinds in SQL, combined with the project scope, before `LIMIT`. An unknown kind raises `ValueError("unknown kind 'x'; expected one of project, epic, story, task")`. Notes are unaffected by `kinds`.
- Produces: `query.require_project(conn, key: str) -> Item`. Raises `KeyError(f"no project {key!r}")` when no item has that key, and `ValueError(f"{key} is a {item.kind}, not a project")` otherwise.
- CLI: `oni search QUERY [--items-only|--notes-only] [--project KEY] [--kind epic,story]`. `--kind` is comma-separated and validated at parse time.

- [ ] **Step 1: Write failing tests**
  - `test_kind_filter_applies_before_limit`: project with 25 tasks titled "session task N" and 1 story "session story" → `search(conn, "session", kinds=("story",), limit=5, want_notes=False)` returns exactly the story.
  - `test_kind_filter_combines_with_project_scope`: stories titled "session" in projects AUTH and BILL → `project="AUTH", kinds=("story",)` returns only AUTH's.
  - `test_unknown_kind_is_rejected`: `pytest.raises(ValueError, match="unknown kind")`.
  - CLI `test_search_project_and_kind_flags`: `--json --project AUTH --kind story` returns only the AUTH story.
  - CLI `test_search_unknown_project_is_a_structured_error`: exit 2; JSON error contains `no project`.
  - CLI `test_search_non_project_key_is_rejected`: `--project AUTH-1` (an epic) exits 2 with `not a project`. Prefix `--project AU` exits 2 with `no project`.
- [ ] **Step 2: Run** `uv run pytest tests/test_search.py tests/test_cli.py -k "kind or project" -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the three interfaces above. Call `require_project` in the CLI before searching.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(search): scope oni search by project and item kind (ONI-37)`.

### Task 2: Safe plain-text queries (ONI-38)

**Files:**
- Modify: `src/onigiri/search.py` (add `MAX_TERMS`, `fts_query`, `search_text`)
- Modify: `src/onigiri/cli.py` (search uses `search_text`; new `--raw`)
- Test: `tests/test_search.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: Task 1's `search.search(..., project=, kinds=)`.
- Produces: `search.MAX_TERMS = 16`.
- Produces: `search.fts_query(text: str, *, any_term: bool = False) -> str | None`. Terms are `re.findall(r"\w+", text)` (Unicode), the first `MAX_TERMS`, each wrapped in double quotes. They are joined with a space (implicit AND), or with `" OR "` when `any_term`. Returns `None` when there are no terms.
- Produces: `search.search_text(conn, text: str, *, want_items=True, want_notes=True, limit=20, project=None, kinds=None) -> list[SearchHit]`. It runs the AND query first and, if that finds nothing and there are 2+ terms, the OR query. Returns `[]` when `fts_query` returns `None`.
- CLI: `oni search` now calls `search_text`. `--raw` passes the text to `search.search` unchanged. In raw mode, a `sqlite3.OperationalError` becomes `ValueError(f"invalid FTS query: {exc}")`.

- [ ] **Step 1: Write failing tests**
  - `test_fts_query_quotes_every_term`: `fts_query('fix "auth" (v1): post-login*') == '"fix" "auth" "v1" "post" "login"'`.
  - `test_fts_query_or_mode`: `fts_query("a b", any_term=True) == '"a" OR "b"'`.
  - `test_fts_query_returns_none_without_words`: `fts_query("")` and `fts_query("!!! -- ::")` are `None`.
  - `test_fts_query_caps_terms`: 20 words produce exactly 16 quoted terms.
  - `test_search_text_never_raises_on_fts_syntax`: for each of `['"', 'a AND', 'NEAR(', 'x:y', '-z', '(', '*', 'OR']`, `search_text(conn, q)` returns a list.
  - `test_search_text_falls_back_to_any_term`: an item "session refresh". `search_text(conn, "session payroll")` finds it through the OR fallback; `search_text(conn, "session refresh")` finds it with AND.
  - CLI `test_search_plain_text_with_punctuation_succeeds`: `oni search 'post-login: "x"'` exits 0.
  - CLI `test_search_raw_invalid_query_is_structured_error`: `oni --json search --raw 'NEAR('` exits 2; the error starts with `invalid FTS query`.
- [ ] **Step 2: Run** `uv run pytest tests/test_search.py tests/test_cli.py -k "fts or search_text or raw or punctuation" -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `fts_query`, `search_text` and the CLI switch.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, including the existing search tests.
- [ ] **Step 5: Commit** `feat(search): treat search text as words, not FTS syntax (ONI-38)`.

### Task 3: `oni recall` — scoped matches plus recent work (ONI-40)

**Files:**
- Create: `src/onigiri/recall.py`
- Modify: `src/onigiri/cli.py` (new `recall` subparser and `case "recall"`)
- Modify: `CLAUDE.md` ("For agents" block), `README.md` (a "Recall" section before "Task context")
- Test: `tests/test_recall.py` (module) and `tests/test_recall_cli.py` (CLI, same `home` / `run` pattern as tests/test_cli.py)

**Interfaces:**
- Consumes: `query.require_project` (Task 1), `search.search_text` (Task 2).
- Produces, in `recall.py`:
  - `HIT_LIMIT = 8`, `RECENT_LIMIT = 5`, `CHAR_LIMIT = 6000`, `RECALL_KINDS = ("epic", "story")`.
  - `@dataclass(frozen=True, slots=True) class RecallRow: kind: str; ident: str; title: str; status: str | None; snippet: str; updated_at: str`. `kind` is the item kind or `"note"`, and `status` is `None` for notes.
  - `@dataclass(frozen=True, slots=True) class Recall: project: str; query: str | None; terms: tuple[str, ...]; hits: list[RecallRow]; recent: list[RecallRow]; hits_truncated: bool; recent_truncated: bool; more: list[str]`.
  - `recall(conn, project: str, query: str | None = None, *, hit_limit: int = HIT_LIMIT, recent_limit: int = RECENT_LIMIT, char_limit: int = CHAR_LIMIT) -> Recall`.
  - `render(result: Recall) -> str`: human text.
- Behavior:
  - **Hits** come from `search_text(..., project=project, kinds=RECALL_KINDS, limit=hit_limit + 1)`, so epics, stories and project-linked notes.
  - **Recent** is items under the project path with kind in `RECALL_KINDS` and `status != 'dropped'`, ordered by `updated_at DESC, id DESC`, with limit `recent_limit + 1`. Their `snippet` is `""`.
  - **Character budget**: the size of a row is `len(title) + len(snippet)`. While the total exceeds `char_limit`, drop the last recent row, then the last hit, and set the matching truncation flag.
  - **More commands**: when hits are truncated, `more` gets `f"oni search {shlex.quote(query)} --project {project} --kind epic,story"`. When recent is truncated, it gets `f"oni tree {project}"`.
  - **Human output**:
    - `Matches` and `Recent work` sections, one row each: `f"{kind:<5} {ident:<14} {status or '-':<8} {title}"`, plus ` — {snippet}` when a snippet exists.
    - `No searchable words in query.` when a query was given but `terms == ()`.
    - `No matches.` when there are terms but no hits.
    - One `More: <cmd>` line per `more` entry.
- CLI: `oni recall [QUERY] --project KEY [--limit N]`. `--limit` (1–50) overrides `hit_limit`. `--project` is required here (Task 4 relaxes this for `--expand`). The output is `_d(result)` with `--json`, or `render(result)` without.
- Docs: in `CLAUDE.md`, add `oni recall "<topic>" --project KEY --json   start here: related epics, stories, notes + recent work` as the first line of the "For agents" command block. In `README.md`, add a short "Recall" section covering the ceilings and the `--expand` follow-up (written now, describing Task 4's flag).

- [ ] **Step 1: Write failing tests** (`tests/test_recall.py` unless marked CLI)
  - `test_recall_finds_epics_stories_and_notes_in_project`: a story and a project-linked decision note both match "godot". Both appear in `hits`, with kinds `"story"` and `"note"`.
  - `test_recall_excludes_tasks_from_matches`: a task titled "godot" never appears in `hits`.
  - `test_recall_excludes_other_projects`: BILL's matching story is absent from `hits` and `recent`.
  - `test_recent_lists_latest_epics_and_stories_excluding_dropped`: three stories with set `updated_at` values, one dropped and one done. `recent` is newest first, includes the done story and excludes the dropped one.
  - `test_recall_without_query_returns_recent_only`: `hits == []`, `terms == ()`, `recent` non-empty.
  - `test_query_without_words_reports_no_terms`: `recall(conn, "AUTH", "!!!")` gives `terms == ()` and `hits == []`; `render` contains `No searchable words in query.`
  - `test_hit_and_recent_limits_mark_truncation`: 9 matching stories → 8 hits, `hits_truncated`, and `more[0].startswith("oni search")`; 6 stories → 5 recent, `recent_truncated`, and `"oni tree AUTH"` in `more`.
  - `test_char_ceiling_drops_rows_and_marks_truncation`: 8 matching stories with 1,000-character titles → the total size is ≤ 6,000 and at least one truncation flag is set.
  - `test_unknown_or_non_project_key_raises`: `KeyError` for `"NOPE"`, `ValueError` for an epic key.
  - CLI `test_recall_json_shape`: the keys are exactly `project, query, terms, hits, recent, hits_truncated, recent_truncated, more`.
  - CLI `test_recall_human_output_states_truncation`: with 9 matches, the output contains `More: oni search`.
  - CLI `test_recall_requires_project`: `oni recall godot` exits 2.
- [ ] **Step 2: Run** `uv run pytest tests/test_recall.py tests/test_recall_cli.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `recall.py`, the CLI subcommand and the docs. Recall is not a read-only command; do not add it to `read_only_command` in `cli.main`.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `feat: add oni recall for project-scoped orientation (ONI-40)`.

### Task 4: One-hop expansion (ONI-41)

**Files:**
- Modify: `src/onigiri/recall.py`, `src/onigiri/cli.py`
- Test: `tests/test_recall.py`, `tests/test_recall_cli.py`

**Interfaces:**
- Consumes: `links.links_for(conn, ident, *, type_, predicate=None)`, `items.get_item`, `docs.get_note`, `query.related_to_project`.
- Produces, in `recall.py`:
  - `EXPAND_ROW_LIMIT = 20`, `EXPAND_CHAR_LIMIT = 4000`.
  - `@dataclass(frozen=True, slots=True) class Neighbor: relation: str; direction: str; kind: str; ident: str; title: str; status: str | None`. `relation` is `"child"` or a link predicate. `direction` is `"down"` for a child, `"out"` when the anchor is the link's source, and `"in"` when it is the target.
  - `@dataclass(frozen=True, slots=True) class Expansion: anchor: str; anchor_kind: str; project: str | None; neighbors: list[Neighbor]; truncated: bool; omitted_other_projects: int; more: list[str]`.
  - `expand(conn, ident: str, *, row_limit: int = EXPAND_ROW_LIMIT, char_limit: int = EXPAND_CHAR_LIMIT) -> Expansion`.
  - `render_expansion(result: Expansion) -> str`.
- Behavior:
  - **Resolving the anchor**: an item key first, then a note slug (same order as `cli._record_ref`). Raise `KeyError(f"no item or note {ident!r}")` when neither matches.
  - **Item anchor**: `project` is the first path segment. Neighbors are its direct children (`parent_id`), ordered by key, then every link from `links_for`. Linked items outside the project, and linked notes for which `related_to_project` is false, are left out and counted in `omitted_other_projects`.
  - **Note anchor**: `project` is `None`, and all linked records are shown; a note is the bridge.
  - **Bounds**: at most `row_limit` rows, and the summed title length stays ≤ `char_limit`. Set `truncated` when either cuts rows.
  - **More commands**: `oni tree <ident>` for item anchors and `oni links <ident>` for all anchors.
- CLI: `oni recall --expand KEY` (QUERY and `--project` not allowed; combining them raises `ValueError("--expand takes no query or --project")`).

- [ ] **Step 1: Write failing tests**
  - `test_expand_story_lists_tasks_and_linked_notes`: a story with 2 tasks and a `documents` note gives 2 `child`/`down` rows plus 1 `documents` row.
  - `test_expand_is_one_hop`: expanding an epic shows its stories, not their tasks.
  - `test_expand_omits_and_counts_other_project_links`: an AUTH task `blocks` a BILL task. The BILL task is not in `neighbors` and `omitted_other_projects == 1`.
  - `test_expand_note_lists_linked_items`: a note linked to two items lists both, with `direction` set.
  - `test_expand_row_limit_marks_truncation`: 25 children → 20 rows and `truncated`.
  - `test_expand_unknown_ident_raises_keyerror`.
  - CLI `test_recall_expand_json_shape`: the keys are exactly `anchor, anchor_kind, project, neighbors, truncated, omitted_other_projects, more`.
  - CLI `test_recall_expand_rejects_query`: `oni recall godot --expand AUTH-2` exits 2.
- [ ] **Step 2: Run** `uv run pytest tests/test_recall.py tests/test_recall_cli.py -k expand -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `expand`, `render_expansion` and the CLI branch. `--project` is now optional only with `--expand`.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `feat: expand a recall hit to its connected records (ONI-41)`.

### Task 5: Log every recall (ONI-42)

**Files:**
- Modify: `src/onigiri/schema.sql` (new table), `src/onigiri/recall.py`, `src/onigiri/cli.py`
- Test: `tests/test_recall_cli.py`, `tests/test_schema.py`

**Interfaces:**
- Produces, in schema: `CREATE TABLE IF NOT EXISTS recall_log (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, actor TEXT NOT NULL, mode TEXT NOT NULL CHECK (mode IN ('recall','expand')), project TEXT, anchor TEXT, query TEXT, returned TEXT NOT NULL, chars INTEGER NOT NULL) STRICT;`. There is **no** `SCHEMA_VERSION` bump: an existing v3 store re-runs `schema.sql` on every write open (`db.init_schema`), so the table appears there too. Say this in a one-line comment above the table.
- Produces, in `recall.py`:
  - `@dataclass(frozen=True, slots=True) class RecallLogEntry: id: int; ts: str; actor: str; mode: str; project: str | None; anchor: str | None; query: str | None; returned: list[str]; chars: int`.
  - `log_call(conn, *, mode: str, actor: str, project: str | None, anchor: str | None, query: str | None, returned: list[str], chars: int, at: str | None = None) -> None`. `returned` is stored as a JSON array, and the call commits.
  - `read_log(conn, *, limit: int | None = None) -> list[RecallLogEntry]`, newest first.
- CLI:
  - Print the recall or expand output first.
  - Then call `log_call`, with `actor=args.actor`. `returned` is the idents of hits then recent (deduplicated, in order), or of the neighbors. `chars` is the length of the printed text.
  - Wrap it in `except sqlite3.Error as exc:`, which writes `warning: recall not logged: {exc}` to stderr and keeps exit 0.

- [ ] **Step 1: Write failing tests**
  - `test_recall_cli_logs_query_project_and_returned_keys`: after `oni recall godot --project AUTH`, `read_log` has 1 entry with `mode == "recall"`, `project == "AUTH"`, `query == "godot"`, `returned` equal to the printed idents, and `chars > 0`.
  - `test_expand_cli_logs_anchor`: `mode == "expand"`, `anchor == "AUTH-2"`, `project is None`.
  - `test_log_failure_does_not_change_output`: monkeypatch `recall.log_call` to raise `sqlite3.OperationalError("locked")`. Exit 0, stdout identical to an unpatched run, and stderr contains `recall not logged`.
  - `test_logging_writes_no_event_rows`: the `event` row count is unchanged after recall and expand.
  - `test_existing_v3_store_gains_recall_log_table` (`tests/test_schema.py`): `init_schema`, then `DROP TABLE recall_log`, then `init_schema` again restores the table, with `PRAGMA user_version` still 3.
- [ ] **Step 2: Run** `uv run pytest tests/test_recall_cli.py tests/test_schema.py -k "log or recall_log" -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the table, `log_call`, `read_log` and the CLI calls.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `feat: log recall calls for later evaluation (ONI-42)`.

### Task 6: Orient-first session step (ONI-43)

**Files (other repos, each on its existing branch):**
- `~/AI-system-template` on `feat/research-and-creative-workspace`: `docs/session-workflow.md`.
- `~/coding/project_template-profiles` on `feat/profiles`: `profiles/python/CLAUDE.md`, `profiles/web-api/CLAUDE.md` (section 6, "Workflow rules").

**Interfaces:**
- Consumes: the `oni recall` CLI (Tasks 3–4).
- Copy (use verbatim in both repos):
  > **Orient first:** run `oni recall "<topic>" --project <KEY> --json` before starting work. Expand a relevant epic or story with `oni recall --expand <KEY>`; read tasks only after that.
- In `session-workflow.md`, add it as the first step of substantial work, with `<KEY>` left literal.
- In both profiles' `CLAUDE.md`, add it as workflow rule 2, with `<KEY>` replaced by `__PROJECT_KEY__`. Renumber the following rules; the tutorial-only rule stays last, inside its markers.

- [ ] **Step 1: Edit** the three files.
- [ ] **Step 2: Verify**:
  - `cd ~/AI-system-template && uv run pytest -q` → all pass.
  - `cd ~/coding/project_template-profiles && python3 -m unittest discover -s scripts -v` → all pass (`RealTemplateTests` scaffold both profiles and run `check_scaffold`).
- [ ] **Step 3: Commit** in each repo: `docs: run oni recall before starting work (ONI-43)`.

---

## After the branch merges (controller, not a task)

Close each item with test evidence, once `main` contains the code. `oni test` runs against the registered repo, which is the main checkout.

| Item | Test target |
|---|---|
| ONI-37 | `tests/test_search.py::test_kind_filter_applies_before_limit` |
| ONI-38 | `tests/test_search.py::test_search_text_never_raises_on_fts_syntax` |
| ONI-40 | `tests/test_recall.py::test_recall_finds_epics_stories_and_notes_in_project` |
| ONI-41 | `tests/test_recall.py::test_expand_story_lists_tasks_and_linked_notes` |
| ONI-42 | `tests/test_recall_cli.py::test_recall_cli_logs_query_project_and_returned_keys` |
| ONI-43 | `--not-applicable`, citing the two doc commits |

For each item: `oni --actor agent:claude set KEY --test-target <id> --expected-revision <rev>`, then `oni test KEY --expected-revision <rev>`, then `set --status done`. Afterwards, the pending-decision line that ONI-40's body mentions ships with ONI-51 (slice 2), because memory does not exist yet.
