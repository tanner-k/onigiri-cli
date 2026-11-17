# Optional Shell Terminals Implementation Plan

> For agentic workers: use subagent-driven development with focused regression
> tests and independent review. Execution is authorized in this chat.

**Goal:** Let users choose a normal shell and remember that choice for new terminals.

**Architecture:** Extend the existing session provider enum and PTY lifecycle.
Derive the remembered type from the latest registered launch. Share attachment,
colors, transport, and lifecycle UI; shell reopening creates a fresh session.

**Tech Stack:** Python/SQLite/POSIX PTY, FastAPI/Jinja, existing JavaScript/xterm.

## Global constraints and interfaces

- Spec: `docs/superpowers/specs/2026-11-08-shell-terminals-design.md`.
- Parent owns ONI-143 claim; delegates do not mutate tracking or commit.
- `GET /api/sessions/capabilities` adds `preferred_provider: str | null` to
  existing `providers` entries, including `{id:'shell',label:'Shell',available,
  reason,executable}`. Remember the latest session's provider across launches.
- `POST /api/sessions` accepts provider shell; rejects nonempty prompt for it.
  Same validated attachment/cwd/task_key. Shell rows have null native_id and
  `can_resume:false`. No changes to managed provider resume.
- Open new shell uses POST create with the old row's item_key, cwd, task_key,
  provider shell and empty prompt. Existing resume endpoint continues rejecting
  shell rows. No persisted shell process-state restoration.
- Shell argv comes from validated account shell, with interactive/login flags;
  no prompt injection or `-c`. Include tests for separate job process groups.
- Schema4 migration keeps backup/rollback behavior and historical sessions.

## Task 1: Runtime, migration, and API (backend delegate)

Files: agent_sessions.py, db.py, schema.sql, web/session_api.py; new shell runtime
and migration tests plus affected schema/session API tests.

- [x] Add failing tests for schema3 upgrade preserving agent rows/FKs/indexes,
  rollback, repeat initialization, shell prompt rejection and availability.
- [x] Add real PTY tests: `printf`/cwd, disposable child exit returns to same
  shell, explicit shell exit, terminal resize, fresh-shell creation and no
  native_id/context setup; persisted provider preference after manager recreation.
- [x] Add Stop/shutdown tests with foreground/background job groups and prove
  unrelated processes survive. Bound shutdown and handle vanished processes.
- [x] Implement shell provider, transactional v4 migration, preferred_provider,
  validation and session-wide child cleanup using standard library/platform tools.
- [x] Run focused pytest suites with disposable homes; report red/green evidence.

## Task 2: Selector and lifecycle UI (frontend delegate)

Files: sessions.js, terminal.html, sessions.html, necessary item action copy;
Node session suites and web sessions UI tests. Do not edit backend/native files.

- [x] Add failing Node checks for remembered shell selection, same-form selection
  retention, unavailable preference fallback, and no auto-launch on selection.
- [x] Label selector Open with; include capability-provided Shell. Hide/disable
  opening request and send empty prompt for shell; explicit Start opens it.
- [x] Use three-way provider labels everywhere, shell-specific stop/new-shell
  controls and honest lifecycle/help text. Preserve colors/focus/transport.
- [x] Open new shell creates exactly one fresh session using prior attachment,
  cwd and task focus, without calling resume. Cover errors/duplicate actions.
- [x] Run all session Node checks and focused rendered UI checks; report results.

## Task 3: Native copy, acceptance, and delivery (parent)

Files: desktop/runtime.py and native tests, desktop docs, acceptance report.

- [x] Update quit warning to cover agents and shells and distinguish fresh shell
  reopening from saved agent conversation resume; verify native focused tests.
- [x] Review integration independently, run full Python suite and all Node files.
- [x] Exercise real shell through browser/native preview using disposable data,
  proving command completion returns to the shell and stop/reopen are explicit.
- [x] Build/verify a distinct local shell preview; preserve old preview/live store.
- [x] Record limitations and exact evidence, commit, update task and release claim.

Native acceptance completed after the Mac was unlocked: launch, child return,
quit cancellation, confirmed shutdown/job cleanup, remembered Shell selection
after restart, fresh-shell creation, and explicit exit passed. Browser acceptance,
automated native/PTY tests, and packaged build verification also passed. See
`docs/reports/2026-11-09-shell-terminals-local-acceptance.md` for exact evidence.
