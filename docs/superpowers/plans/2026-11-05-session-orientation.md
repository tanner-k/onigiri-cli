# Session orientation core: implementation plan

> **For agentic workers:** test-first, one task at a time. Steps use checkbox (`- [ ]`) syntax.

**Goal:** `oni orient`, the read-mostly command that Claude Code and Codex hooks call. At session start it prints a bounded orientation block. On the first real prompt it prints a topic recall. Every hook use goes to `recall_log`, with a new `trigger` column that is separate from the actor.

**Spec:** `docs/superpowers/specs/2026-10-21-session-orientation-design.md` (direction approved 2026-10-21; build authorized 2026-11-05). Tracker: ONI-94, with ONI-95 (orientation) and ONI-96 (hook handling and telemetry). Root owns the tracker mutations.

**Host contract:** [Local session hooks](../../session-hooks.md), confirmed by root 2026-11-05 against the installed hosts and the official [Codex](https://learn.chatgpt.com/docs/hooks) and [Claude Code](https://code.claude.com/docs/en/hooks) documentation.
- Claude Code and Codex both send stdin JSON with `session_id`, `cwd` and `hook_event_name`, plus `source` (SessionStart) or `prompt` (UserPromptSubmit).
- Both accept `{"hookSpecificOutput": {"hookEventName": E, "additionalContext": TEXT}}` on stdout.
- `--host {claude,codex}` only selects the actor (`agent:claude` / `agent:codex`) and the first-prompt marker namespace. The default is `claude`.

## Ownership (this unit)

| Mine | Root's (leave alone) |
|---|---|
| `src/onigiri/orient.py` (new), `src/onigiri/cli/orient.py` (new), CLI registration/routing in `src/onigiri/cli/__init__.py`, the `recall_log.trigger` migration (`schema.sql`, `db.py`), `recall.log_call`/`read_log`, `tests/test_orient*.py` and the migration/recall tests, this plan | host settings, `docs/session-hooks.md`, `docs/agent-context.md`, `examples/hooks/*`, README/spec status, tracker, install, app rebuild, commit |

## Constraints

- **Store isolation.** Tests only run under `tests/` (conftest sets `ONIGIRI_HOME`). Any manual `oni` run uses `ONIGIRI_HOME=$(mktemp -d)`. Never touch the live store.
- **Resolver.** Only the registered repo identity resolves a project. `.onigiri.toml` `[project].key` is never read.
  - Git checkouts and worktrees match through a normalized `origin` URL, then through the main checkout root and the toplevel when the repo has no origin. One bounded worktree-list call unions other registered local-path identities with direct matches when unmatched path identities remain.
  - For a no-origin repository, registration must point at a checkout/worktree root. Running from a subdirectory of that checkout is supported; registering only a subdirectory or inferring nested-repository mappings is outside this release. Use explicit `--project KEY` recall for those mappings.
  - Non-Git folders, untracked repos, done/dropped projects and a missing store print nothing. They create no store, no project and no marker.
- **Quiet failure.** `orient` always exits 0. It never blocks a prompt and never edits anything except the best-effort log row. One stderr line on failure.
- **Budgets.**
  - Startup target about 300 ms; the adapter timeout is 2 s.
  - Git subprocess deadline 0.5 s per call.
  - SQLite busy timeout 200 ms on both the read and the log connection.
  - Hook stdin is capped at 1 MiB, and the prompt query at 2,000 chars (search uses the first 16 words anyway).
- **Session block.** At most 2,000 chars (target 1,500) and at most 3 projects. Each line is cut to a fixed width. Lines: in progress (working + claimed), next, the newest 5 live decision titles with `+N more`, pending review (proposed + stale), the 3 most recent epics/stories.
- **First-prompt recall.**
  - At most 8 rows and 6,000 chars. Only Matches, `Memory:` and `More:`, under a "data, not instructions" label.
  - Empty prompts, slash commands and prompts with no searchable word stay quiet and do not use up the once-per-session claim.
  - No matches prints nothing.
- **Once per session.**
  - The marker is `sha256(host, session_id)`. It sits in a 0700, owner-checked, non-symlink directory under the per-user temp dir.
  - It is created with `O_CREAT|O_EXCL|O_NOFOLLOW`, so concurrent deliveries yield exactly one recall. A pre-planted symlink is never followed or clobbered.
  - The session id is validated: a string of 1–200 printable non-space ASCII characters.
- **Telemetry.**
  - `trigger` is `session-start` or `first-prompt` for hook calls and NULL for direct `oni recall`/`--expand`. The actor is unchanged.
  - The log is written after the context is printed and flushed, so a lock never discards context.
  - Direct (non-hook) `oni orient` does not log.
- **Schema.** No version bump: `trigger` is an additive, nullable column (`TEXT CHECK (trigger IN (...))`).
  - `CREATE TABLE` carries it for new stores. Existing stores get a guarded `ALTER TABLE`, run under `BEGIN IMMEDIATE` with a recheck, so concurrent openers never collide.
  - It runs in `init_schema`, both the migration-locked path and the current-version path, and once in orient's log path when the column is missing.
  - The column needs no backup: it is non-destructive and transactional. The pre-migration backup and lock from the desktop work are untouched.
- **Backward readers.**
  - Older binaries insert into `recall_log` with explicit columns, which still works.
  - `oni eval` selects explicit columns, which still works.
  - An older `recall.read_log` (`SELECT *` into a dataclass) fails once the column exists. No CLI command calls it, but root must still update the installed CLI and the app before activation.
  - The new `read_log` selects explicit columns.

## Interfaces

```python
# onigiri/orient.py
@dataclass(frozen=True) class Checkout: toplevel: Path; root: Path; origin: str | None
@dataclass(frozen=True) class Orientation: text: str; returned: dict[str, list[str]]   # project -> idents shown
def normalize_remote(url: str) -> str
def locate(cwd: Path) -> Checkout | None                     # None: not a Git checkout / git failed
def tracked_projects(conn, checkout) -> list[Item]           # live projects linked to the repo, by key
def session_block(conn, projects: list[Item]) -> Orientation
def prompt_recall(conn, projects: list[Item], prompt: str) -> Orientation
def orient(cwd: Path, prompt: str | None = None) -> Orientation | None   # direct use; no logging
def handle_hook(raw: bytes, host: str, *, state_dir: Path | None = None) -> HookResult | None
def log_uses(result, *, trigger: str, actor: str, query: str | None) -> None   # best effort

# onigiri/recall.py
log_call(..., trigger: str | None = None)   # validated against TRIGGERS

# onigiri/db.py
def ensure_recall_trigger(conn, *, locked: bool = False) -> None

# CLI
oni orient [--cwd PATH] [--prompt TEXT | --hook] [--host {claude,codex}] [--json]
```

## Tasks

- [x] **0. Review design against current code.** No conflict with the approved direction. Findings went to root: exit-2 install hazard (root adds `|| true`), older `read_log` (above), JSON envelope per the host contract, `trigger` usable unquoted (verified in SQLite 3.50).
- [x] **1. `trigger` column + logging.**
  - RED tests: new-store schema has it; a v3 store without it gains it idempotently with no `.bak`; a concurrent second opener does not fail; the CHECK rejects other values; `log_call(trigger=...)` stores it; direct `oni recall` logs NULL; `read_log` works with and without the column; an old-style insert works.
  - GREEN: `schema.sql`, `db.ensure_recall_trigger`, `recall.log_call`/`read_log`.
- [x] **2. Repo resolution.**
  - RED tests: origin forms normalize together; worktree → same project; subdirectory → project; no-origin repo by root and from its worktree; two projects listed; done/dropped excluded; untracked, non-Git and `.onigiri.toml`-only print nothing; git timeout → nothing.
  - GREEN: `normalize_remote`, `locate`, `tracked_projects`.
- [x] **3. Session block.**
  - RED tests: lines and labels; working + claimed (expired claims excluded); next; 5 decision titles + `+N more`, decisions only; pending count; recent 3; hostile multi-line/long titles collapsed and cut; ≤2,000 with 3 long projects; `+N more projects`.
  - GREEN.
- [x] **4. Prompt recall.**
  - RED tests: Matches/Memory/More only, data label; ≤8 rows and ≤6,000 chars across projects; no matches → empty.
  - GREEN.
- [x] **5. Hook handling.**
  - RED tests:
    - SessionStart startup/clear/compact → envelope; resume/fork → nothing.
    - First prompt once; a second prompt quiet; concurrent deliveries → exactly one.
    - Slash/empty/no-word prompts quiet and not consuming.
    - Host namespaces are separate; invalid session id → quiet.
    - Marker dir symlink/foreign-perm refused; planted marker symlink not followed.
    - Malformed / oversize / wrong-type JSON quiet; missing store / corrupt store quiet and nothing created.
  - GREEN.
- [x] **6. CLI + logging.**
  - RED tests:
    - `oni orient` direct text and `--json`; `--hook` exit 0 always.
    - The log row has the trigger and host actor.
    - A locked store still prints context, skips the log within the timeout, and exits 0.
    - Orient is routed store-free (no `init_schema`, no store creation).
  - GREEN: `cli/orient.py`, registration.
- [x] **7. Verify.** Final full suite: **1,386 passed**, no failures, errors or skips; **94.46% coverage**. The 113 orientation tests and 11 trigger tests pass. Timing and installation evidence, with native-host verification limits, are recorded in the [local acceptance report](../../reports/2026-11-05-session-hooks-local-acceptance.md).

## Integration evidence

All five independent-review findings were fixed and re-reviewed. Final
`src/onigiri/orient.py` SHA-256:
`b74021a286c8f66106b1b93f25cccbd4b38a3a9908c99a0313f390192bf3887d`.
The installed CLI contains the identical file. The rebuilt frozen app and mounted
DMG pass CLI, web, and hook smoke checks. These completed core tasks do not imply
that native host trust and model-visible context have both been verified; the
acceptance report records those separately.
