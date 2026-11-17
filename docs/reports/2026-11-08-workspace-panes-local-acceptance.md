# Sidebar and right-pane workspace: local acceptance — 2026-11-08

The approved workspace design is implemented on `codex/embedded-agent-sessions`
in `/Users/tannerkunz/.codex/worktrees/embedded-agent-sessions/onigiri`, following
base `15392e5`. This is a local testing build; no merge or publication.

## Delivered behavior

- Left sidebar for navigation, search, multiple project filters, and history.
  Project checkboxes filter the center; project names inspect their details.
- Resizable, toggleable right pane with Details and Terminal tabs. The center
  stays on its board, table, hierarchy, or other view.
- Editable Details with expansion and one retained draft. Save/Discard/Cancel
  protects replacement navigation, Back/Forward, native Quit, and Reload.
- Inspection, center filters, and selected agent remain independent. Browsing
  another project never retargets or stops a session. Project accents identify
  the sidebar, Details, Terminal, and session cards; terminal ANSI remains intact.
- Explicit scoped agent launch from the current item or project planning entry.
  Hide/reveal reuses the selected process and terminal, and resumes output reads.
- Existing full-page/no-JavaScript routes, revision/claim checks, desktop
  authentication, origin checks, and the existing session lifecycle are retained.

## Automated verification and review

Final command:

```sh
.venv/bin/pytest --basetemp=/tmp/oni-workspace-tests-final \
  -o tmp_path_retention_policy=failed \
  -o addopts='--cov=onigiri --cov-report=term-missing --cov-fail-under=80' -q
node --test tests/*js.cjs
```

**1,465 Python tests passed in 55.67 seconds, with 93.18% coverage.** No warnings
were reported in the final run. **All ten Node check files passed.** The native
bridge tests exercise actual PyObjC delegate callbacks and a real WKWebView
awaiting a Promise without blocking the UI thread. The subprocess native
coverage is not included in the parent Python coverage percentage.

Independent source review initially found three issues: a delayed Details
response could replace newly typed text, center refresh could detach Sessions
handlers or blank Charts, and restoring inspection could override an explicit
launch attachment. All three were fixed with regression checks. Independent
rereview ran nine focused Node files and found no remaining actionable issue.
The final verdict was Pass / Ship with the documented native preference limit.

The first broad run exposed an old asset-fingerprint fixture missing the new
workspace files; it was updated to verify all four always-loaded assets. A later
run and ad-hoc signing were interrupted by disk exhaustion. Only this run's
build intermediates and disposable failed fixtures were removed. The final full
run above passed after space was recovered; production code was not changed to
mask those environmental failures.

## Browser acceptance

A separate desktop-authenticated fixture on port 8891 used a disposable store,
DEMO and OTHER projects, and an echoing PTY provider. It did not use live data or
send a model request. Observed behavior:

- Story selection opened Details alongside the board. Editing survived tabs,
  hide/reveal, expansion, and cancelled navigation.
- Save refreshed the center and the Details body. Sessions retained its actual
  DOM and working Open terminal handler; all three Charts canvases rendered
  after a Details save.
- A session attached to DEMO-2 accepted keyboard input and echoed
  `workspace_ready`. Inspection of OTHER, pane changes, and project filtering
  kept the same session and original DEMO project identity.
- `/sessions?scope=DEMO-2&inspect=OTHER` retained DEMO-2 in the launch form after
  the OTHER inspector loaded. Multiple project checkboxes preserved both scopes.
- Keyboard divider resizing changed the pane width. At 1440, 900, and 600-pixel
  viewports, the layout stayed within the viewport and the pane toggle remained
  available. Light and dark appearances were inspected.
- Literal HTML-looking terminal output stayed text. Browser console had no
  JavaScript errors at the final healthy check.

The later disk exhaustion affected this disposable fixture's SQLite I/O and
terminal state reporting. It was shut down, its browser tab closed, and no
fixture provider process remained. Browser evidence above was collected before
that environmental failure. Final packaged native acceptance used a fresh store.

## Packaged native acceptance

`Onigiri Workspace Preview.app` uses bundle ID `io.onigiri.workspace-preview` and
an isolated `build/workspace-preview/store`. PLAY and IDEA each have their own
sample repository under that directory. The bundle's `LSEnvironment` contains
its absolute test-store path, so the preview is tied to this worktree. The
existing preview and installed application were not replaced.

The packaged app opened with the sidebar, board, and right-side story editor.
A typed draft survived switching to Terminal and expanding Details. A real
Codex process started attached to PLAY-2 and displayed its hook-review prompt.
Command-Q displayed the asynchronous draft dialog. Cancel retained the draft
and process. On a second attempt, Discard opened the active-agent warning;
Cancel there also retained the original draft. Escape also cancelled a pending
quit dialog. Saving through the Details editor persisted the exact draft, as
confirmed by the bundled CLI at revision 2 with no due date.

Command-Q with the clean editor then showed the active-agent warning. Stop and
Quit exited the preview process. Reopening showed the saved session as stopped
with Resume conversation available. Opening that terminal and navigating back
to the board did not restart it. Inspecting IDEA showed its distinct project
accent while Terminal remained attached to PLAY. The preview is left open in
that state, with no active test agent.

Automatic approval review rejected selecting Codex's **Continue without
trusting hooks**, classifying it as a security-bypass action. No alternative
route past that prompt was attempted and no trust setting changed. Consequently
this turn verifies native launch and lifecycle, not a new model reply or native
conversation resume. The previous sessions acceptance report contains earlier
provider interaction evidence, which is not relabeled as this turn's result.

Native automation could not complete a Save-from-quit click after a later
window-selection error; Escape recovered the UI and ordinary Save succeeded.
Save-from-quit and Reload decisions are covered by the editor/controller and
real-WebKit asynchronous bridge tests, rather than claimed as manually verified.

## Preview limits and artifacts

Display preferences persist through navigation during one native app session,
but reset after full quit/relaunch. The existing bootstrap clears WebKit website
data and uses a new loopback port. Saved items and sessions remain in SQLite;
unsaved drafts are not persisted. Cross-launch layout restoration remains future
work, consistent with `docs/desktop.md`.

The signed `dist/Onigiri.app` passed `packaging/macos/verify_bundle.py`, including
its frozen CLI, hooks, web assets, and workspace item fragments. Both the app and
isolated preview passed strict ad-hoc signature verification. Local artifacts:

- `dist/Onigiri Workspace Preview.app`
- `dist/Open Workspace Preview.command`
- `dist/Onigiri.app`
- `dist/Onigiri-0.1.0-macos-arm64-local.dmg` and its SHA-256 file

After space was recovered, the packaging tail created the DMG and mounted it
read-only. The mounted app passed strict signature and bundled-executable
verification, including the workspace fragment. The image was detached and
temporary staging removed. SHA-256 verification passed:
`c4e28ab5f62a8e81a96365aca83bcb53536865a97919a9b7c5a061de47e70365`.

This preview is ad-hoc signed for local testing, not notarized. Launch it, use
project checkboxes to filter, select names or cards to open Details, and use
Product planning or Start agent to open a scoped terminal launch form. Handle
provider authentication and permission prompts in the terminal yourself.
