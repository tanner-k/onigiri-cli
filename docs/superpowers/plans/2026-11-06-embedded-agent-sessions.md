# Embedded agent sessions implementation plan

> Execute in this chat with delegated implementation and independent review. Tanner authorized: "build this out so we can test it" after choosing embedded terminals, confirmed quit/stop/resume, and a general product planning session.

## Outcome and boundaries

Launch the installed Claude Code or Codex interactive CLI from Onigiri's authenticated desktop UI. A session belongs to a project, epic, story, or task; project sessions provide ongoing product planning. A session can focus on a descendant task without claiming a whole subtree. Onigiri remains the source of planning truth. Native conversation IDs are distinct from Onigiri task claim credentials. Session termination never completes work.

Terminal input, ANSI output, keyboard interaction, resize, reconnect, stop, and exact-conversation resume must work. Hidden windows and page navigation preserve processes. Confirmed explicit quit stops owned process groups; cancelling quit preserves them. Relaunch lists saved sessions and offers resume. Existing standalone browser and CLI behavior stays compatible.

## Implementation and ownership

- ONI-142: `src/onigiri/agent_sessions.py` (or a focused package), additive SQLite session tables in `schema.sql`, and `tests/test_agent_sessions.py`. Durable identity, scoped context, provider discovery/arguments, PTY supervision, bounded output and shutdown. Every session mutation records an event in the same transaction.
- ONI-143: `web/templates/base.html`, `item.html`, new `sessions.html`/terminal partial; `web/static/sessions.js`, `sessions.css`, vendored xterm assets and license; UI tests. Match existing styles, accessible labels, clear empty/error states. No custom replacement for the agent's approvals UI.
- ONI-144: `web/session_api.py`, route/app wiring and `desktop/runtime.py`/`_cocoa.py`; API and desktop lifecycle tests; documentation, build and local acceptance. Parent coordinates common interfaces and verifies the complete result.

## Shared manager contract

`SessionManager(path: Path)` owns the processes for one desktop app/store. Public methods return JSON-compatible dictionaries; `ValueError` means invalid user input, `KeyError` a missing session, `RuntimeError` a conflict/unavailable process.

```python
manager.capabilities()  # {providers: [{id, label, available, reason}]}
manager.create(item_key, provider, *, cwd=None, prompt="", task_key=None)
manager.list(scope=None)  # sessions at scope and descendants
manager.get(session_id)
manager.resume(session_id)
manager.stop(session_id)
manager.output(session_id, after=0)  # {data, cursor, reset, session}
manager.write(session_id, data)
manager.resize(session_id, cols, rows)
manager.focus(session_id, task_key)  # record focus; does not inject keystrokes
manager.active_count()
manager.shutdown()
```

Session fields: `id`, `item_key`, `item_title`, `item_kind`, `provider`, `cwd`, `native_id` (nullable until captured), `status` (`running`, `stopped`, `exited`, `failed`, `interrupted`), `task_key` (nullable), `created_at`, `updated_at`, `exit_code` (nullable), `error` (nullable), `can_resume`. Optional `tasks` lists prior focused keys. Backend reports process lifecycle honestly; it does not guess model activity from terminal text. Claimed task ownership is visible through normal Onigiri records.

## HTTP contract

All routes below require desktop authentication; normal `oni serve` cannot launch terminals. MutationGuard requires same-origin JSON. Output is served with no-store and bounded cursors; no untrusted output becomes HTML.

- GET `/api/sessions/capabilities`
- GET `/api/sessions?scope=KEY` => `{sessions: [...]}`
- POST `/api/sessions` with `{item_key, provider, cwd?, prompt?, task_key?}` => session
- GET `/api/sessions/{id}` => session
- GET `/api/sessions/{id}/output?after=N` => output envelope
- POST `/api/sessions/{id}/input` with `{data}` => `{ok: true}`
- POST `/api/sessions/{id}/resize` with `{cols, rows}` => `{ok: true}`
- POST `/api/sessions/{id}/stop`, `/resume` with `{}` => session
- POST `/api/sessions/{id}/focus` with `{task_key}` => session

UI polls output while a panel is open, serializes input, and stores selected session locally for navigation. Reload restores from bounded output; server owns lifecycle. A Sessions page lists active/saved work, with a project product-planning entry and launch form; item detail launches at that item's scope. The scoped options endpoint will provide selectable hierarchy items and registered checkout defaults for the launch form. Agent context comes from current Onigiri records and refreshes on resume, retaining user decisions as decisions and ideas as proposals.

## Verification gates

- [x] Fresh baseline suite on dev-derived worktree (exit 0).
- [x] Durable sessions cover all four hierarchy kinds, ancestry filters, validated task focus, events, startup recovery and native-ID resume. Existing stores initialize additively without dropping/replacing records.
- [x] Real PTY fixture process proves input/output, UTF-8, resize, bounded reconnect, duplicate-resume rejection, process-group cleanup and shutdown races.
- [x] Authenticated HTTP tests reject missing/foreign origin and unauthenticated launch/read/input; ordinary browser serving remains compatible.
- [x] Browser/native UI checks cover project planning entry, item launch, terminal interaction, navigation/reconnect, stop and resume with recorded IDs.
- [x] Native quit tests prove cancel preserves running sessions, confirmed quit stops them, close hides, and shutdown is idempotent.
- [x] Fresh complete test suite and JS tests pass; independent review findings resolved.
- [x] Build and open a local test app; document a reproducible test flow and any provider authentication limitations actually observed.

Evidence: [local acceptance report](../../reports/2026-11-06-agent-sessions-local-acceptance.md).

No release, merge, publication, or replacement of the installed app is necessary to deliver the test build.
