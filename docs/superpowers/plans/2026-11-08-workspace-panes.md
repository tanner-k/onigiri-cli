# Workspace Panes Implementation Plan

> For agentic workers: use subagent-driven development with focused tests and independent review. Execution is authorized in this chat.

**Goal:** Deliver the approved sidebar and right-pane workspace as a runnable local preview.

**Architecture:** Reuse Jinja, existing item mutation APIs, and the owned terminal runtime. Add reusable item fragments and a workspace controller, adapt terminal visibility, and coordinate native quit with the editor.

**Tech Stack:** Python/FastAPI/Jinja, JavaScript/CSS, xterm, pywebview/Cocoa.

## Global constraints

- Approved spec: `docs/superpowers/specs/2026-11-07-workspace-panes-design.md`.
- Preserve multiple project filters, revision/claim/test gates, escaped content, desktop authentication and origin checks.
- Item inspection, center filters, and agent selection are independent. Navigation and pane visibility never retarget or terminate an agent.
- Drafts survive tab/hide/expand; guard destructive navigation and quit. Defer discard until final quit confirmation.
- Keep hierarchy colors and terminal ANSI output; add stable project accents to workspace chrome.
- Existing isolated worktree; parent owns ONI-143/144 claims and integrates commits. Delegates edit assigned files only.

## Shared interfaces

`GET /workspace/items/{key}?edit=1&show_closed=1` returns JSON `{key,title,project_key,project_title,project_color,html}`. Flags optional; missing item 404. Derive the item's own scope independently of center filters. Shared escaped Jinja partials; full-page routes retain scope checks. `project_color(key)` is sum of Unicode code points modulo 8, with CSS classes `project-color-0` through `project-color-7` and a matching frontend helper.

`window.OnigiriItemEditor.init(form, {onSaved,onDirty})` returns `{isDirty(),isPending(),save(): Promise<boolean>}`. Default initialization retains full-page redirects; callbacks enable pane saves. Initialization is idempotent. Failed/uncertain saves preserve form. Prefix pane input IDs to avoid duplicates alongside full-page forms.

Shell IDs: `workspace-main`, `workspace-pane`, `workspace-details`, `workspace-terminal`, `workspace-details-tab`, `workspace-terminal-tab`. Terminal partial goes inside `workspace-terminal` and owns its inner controls/form.

```js
window.OnigiriWorkspace = {
  show(tab), hide(), inspect(key),
  setTerminalIdentity({project_key, title, status}),
  projectColor(key),
  requestLeave(reason) // Promise<boolean>; quit defers discard
};
```

Workspace dispatches `onigiri:pane-visibility` with `{tab,visible}`. Terminal listens and suspends/reconnects without spawning. Details launch actions dispatch `onigiri:session-launch` with `{key}` and show Terminal. Adapter owns scoped launch and explicit create/resume. Session responses include `project_key` from current item path, not immutable key prefix.

Cocoa asynchronously evaluates `await window.OnigiriWorkspace.requestLeave('quit')` before active-agent confirmation. No controller means no draft gate. Cancel/evaluation failure abort quit. Reload resolves `requestLeave('reload')`. Never block WebKit's main thread waiting on JavaScript.

## Task 1: Item fragments and reusable editor

Backend delegate owns `web/views.py`, `templates/item.html`, `item_editor.html`, new partials, `static/app.js`, new workspace view/editor tests and related existing tests.

- [x] Test independent fragment scope, escaping, missing items, prefixed IDs, stable palette, failed saves and duplicate writes.
- [x] Extract shared content; add endpoint and metadata; expose editor contract with callback success/default redirect compatibility.
- [x] Run `.venv/bin/pytest tests/test_workspace_views.py tests/test_web_items.py tests/test_web_filters.py tests/test_web_projects.py --no-cov` and Node editor checks; report results.

## Task 2: Sidebar and workspace controller

Workspace delegate owns `templates/base.html`, new `workspace.html`, `static/workspace.js`, `workspace.css`, new controller/shell tests. Do not edit Task 1 files.

- [x] Test tab visibility, independent item selection, dirty navigation, Back/Forward, stale responses, and sizing persistence.
- [x] Build sidebar preserving filter forms and navigation; distinguish checkbox filtering from project inspection.
- [x] Build tabs/toggle, accessible divider, expansion and responsive 1440/900/600-pixel layouts.
- [x] Implement shared API, fragment/editor initialization, one-draft Save/Discard/Cancel dialog, navigation guards and beforeunload. Defer native-quit discard.
- [x] Save refreshes affected center content with scroll/expanded state preserved; never replace pending editors. Run controller/shell tests.

## Task 3: Right-pane terminal

Terminal delegate owns `static/sessions.js`, `sessions.css`, `templates/terminal.html`, `sessions.html`, session tests, and `agent_sessions.py` for project metadata only.

- [x] Test same-session reconnect without stop/create and project identity from ancestry.
- [x] Replace bottom-drawer height logic with pane fitting and publish session identity.
- [x] Add scoped launch in Terminal on every desktop page using options/capabilities and explicit Start; preserve Sessions list without duplicate form IDs.
- [x] Preserve serialized input, bounded output, dirty task focus, stale response and lifecycle errors. Run covering UI, Node, runtime and API checks.

## Task 4: Native integration and preview

Parent owns `desktop/_cocoa.py`, `desktop/runtime.py`, native tests, packaging checks, docs/report.

- [x] Test asynchronous draft decision, discard then quit cancellation, failed save, reload, and unchanged no-draft lifecycle.
- [x] Implement asynchronous WKWebView draft gate, cancellation and idempotence.
- [x] Integrate focused checks, browser acceptance in isolated playground and independent review; resolve findings.
- [x] Run full Python suite and all Node tests, record actual coverage/warnings.
- [x] Rebuild with `bash packaging/macos/build.sh --local`; prepare distinct playground preview bundle.
- [x] Verify editing, resize/hide, session continuity, quit/save/cancel and reopen in native preview.
- [x] Commit reviewed work, record evidence and release claims. No merge or publication.

## Progress

- [x] Approved design and clean worktree at `15392e5`.
- [x] Tasks 1–3 integrated.
- [x] Native integration and review passed.
- [x] Complete checks and rebuilt preview handoff.

## Acceptance notes

Evidence is recorded in `docs/reports/2026-11-08-workspace-panes-local-acceptance.md`. The final full suite passed 1,465 tests (93.18% coverage), and all ten Node check files passed. Independent review passed after resolving delayed-load draft loss, center refresh initialization, and explicit launch-scope restoration.

Native acceptance verified the packaged layout, draft preservation, expansion, Save, both quit-cancellation stages, confirmed Stop and Quit, and reopening with the saved session stopped and resumable. Actual provider interaction remained at Codex's hook-review prompt after automatic approval review rejected continuation; no trust setting changed. Native Save-from-quit/Reload behavior is covered by the asynchronous bridge and editor/controller tests; the native automation could not complete the Save-from-quit click.

Display preferences persist during a running app session, not across native relaunch; this matches the existing desktop preview boundary. The preview has separate PLAY/IDEA data and repositories. No merge or publication.
