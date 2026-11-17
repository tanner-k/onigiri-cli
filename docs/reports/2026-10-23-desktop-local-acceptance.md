# Mac desktop local acceptance — 2026-10-23

Scope: Apple Silicon local development build. The developer approved building
and testing locally before obtaining an Apple Developer signing identity. MCP
is deferred. Independent CLI, browser, and local-server access remain supported.

## Environment and isolation

- macOS 26.6.2, arm64; bundled Python 3.13.12 and SQLite 3.50.4.
- pywebview 6.2.1 with Cocoa/WebKit; PyInstaller 6.22.3.
- All functional checks used disposable `ONIGIRI_HOME` directories. The live
  planning store was not test data.
- The main checkout stayed on `main`; implementation is on `dev` in a linked
  worktree. The existing separate user server was left running.

## Observed behavior

| Check | Result |
| --- | --- |
| Missing-store prompt | Shows the selected data directory; Cancel exits successfully without creating SQLite data. |
| First launch and relaunch | App loads its authenticated local interface, including after WebKit website-data clearing. |
| Native creation | Project created using keyboard navigation in the native form; bundled CLI reads that same project. |
| Window lifecycle | Closing keeps the process available; a second launch focuses the existing instance and exits. Command-Q stops the private server. |
| Independent server | A separately started browser server still responds after desktop Quit. |
| Navigation | Clicked HTTPS link opens Safari; Onigiri stays on its note. A local-file link leaves the native view unchanged. |
| Native menu | Navigate → Reload is present. |
| Browser workflow | Created a project, epic, story, and dated task through the shared UI. |
| Concurrent edit | CLI changes an item after the browser opens it; browser save reports a stale revision and preserves the draft. |
| Frozen bundle | Self-check, CLI help/error exit codes, create/read, and browser page/static assets pass outside the checkout. |
| DMG | Mounted read-only; contained app signature and the same frozen CLI/web checks pass. |
| Final frozen UI | After the final rebuild, signed-in launch, Markdown preview, charts, and Quit pass. Another loopback origin receives zero requests from preview image, linked CSS, CSS import, and background probes. |

## Automated verification and review

The final full suite passed **1,262 tests with 94.22% coverage**. The separate
Node behavior test passed for uncertain creation outcomes, draft retention, and
the in-flight submission guard. Shell syntax and `git diff --check` also passed.

A real, nonpersistent WKWebView regression checks resource restrictions without
touching persistent WebKit data. All five foreign image/style probes reached
the fixture server before the fix; zero did afterward. Local scripts/styles,
the sandboxed preview, Strict-cookie sign-in, and Vega charts still work.
Automated checks also cover session bootstrap, Origin/Host guards, lifecycle,
store migration/backup concurrency, and create/edit service gates. Independent
DB, UI, and whole-change reviews passed after their findings were addressed.

Final local artifact: `Onigiri-0.1.0-macos-arm64-local.dmg` (approximately 25 MiB).
SHA-256: `5df144ac311fea27439dc7ab522f35cc5f95eeb0d6ba28858b8be0f61486ad64`.
The final build passed both pre-DMG and mounted-DMG frozen executable checks.
All task-owned test servers and the native acceptance instance were stopped.

## Delivery limits

This is an ad-hoc signed local build, not a notarized public release. Developer
ID signing and notarization still need credentials and their own validation.
Only Apple Silicon on the macOS version above was manually tested; minimum-OS
metadata is not a compatibility test. Updates are manual DMG installs. Save
before quitting: there is no unsaved-change prompt or restoration of window,
route, and display preferences in this build.
