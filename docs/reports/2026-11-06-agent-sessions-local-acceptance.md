# Embedded agent sessions: local acceptance — 2026-11-06

Scope: the local implementation of ONI-142, ONI-143, and ONI-144 on
`codex/embedded-agent-sessions`, based on `8b4728c`. The user authorized building
and testing embedded interactive agent sessions, including project product
planning, explicit quit confirmation, and saved-conversation resume. See the
[implementation plan](../superpowers/plans/2026-11-06-embedded-agent-sessions.md)
and [desktop usage instructions](../desktop.md#agent-terminals-and-product-planning).

This report distinguishes source checks, browser checks, real Cocoa delegate
checks, and real provider checks. A passed provider check below does not itself
establish that the packaged native app passed the same flow.

## Environment and isolation

- macOS 26.6.2, Apple Silicon; Python 3.13.12; SQLite 3.50.4.
- pywebview 6.2.1 with Cocoa/WebKit; PyInstaller 6.22.3.
- FastAPI 0.141.1; Uvicorn 0.52.1; Node 22.22.2.
- Source worktree: `/Users/tannerkunz/.codex/worktrees/embedded-agent-sessions/onigiri`.
- Provider acceptance used separate disposable stores and Git repositories in
  the system temporary directory. The live planning store was not test data.
- Providers used their existing sign-in and configuration. No credentials,
  global feature or permission settings, shared daemon, or user conversations
  were changed to bypass authentication, hooks, or agent approval prompts.

## Source and native lifecycle evidence

During implementation, this focused source check passed **69 tests**:

```sh
.venv/bin/pytest tests/test_desktop_runtime.py tests/test_desktop_cocoa.py \
  tests/test_desktop_main.py --no-cov -p no:cacheprovider
```

This was an implementation checkpoint; the final complete suite is recorded
separately below. The command needed local loopback and Cocoa access beyond the
restricted test sandbox.

| Check | Observed result |
| --- | --- |
| Quit cancelled | Running sessions remain active; the next window close still hides it. |
| Quit confirmed | Closing no longer hides the window; shutdown stops owned agents before the server. |
| No active agents | Quit proceeds without an agent-stop warning. |
| Hide and navigation | Preserve session processes without prompting. |
| Startup and retry | Manager is constructed after schema initialization and passed to the authenticated app; failed startup cleans resources and retry creates a fresh manager. |
| Store changed while hidden | Reopening checks schema compatibility and cleans the session manager and server when the store is incompatible. |
| Shutdown | Repeated calls are safe; a shutdown while startup waits for WebKit cannot start agents afterward. |

The Cocoa subprocess harness passed **10 tests**, included in the 69 above.
It sent real Objective-C messages to the installed delegates without opening a
native app window. Cancel returned `NSTerminateCancel`; confirm returned the
normal termination reply and termination stopped the owned sessions. The same
harness verified the native navigation policy and completion of website-data
clearing using a throwaway nonpersistent WebKit store.

Native quit uses a direct Cocoa confirmation dialog. In the
[pinned pywebview 6.2.1 implementation](https://github.com/r0x0r/pywebview/blob/6.2.1/webview/platforms/cocoa.py#L1305-L1321),
the public confirmation method schedules work on the main thread and waits for
it, so using that method inside the native termination callback would deadlock.

The source regression suites also cover session persistence, hierarchy scope,
PTY input/output and resizing, bounded reconnect output, process-group cleanup,
authentication and origin checks, and ordinary browser-server restrictions.
The final suite result below is the gate for those checks after review fixes.

## Browser acceptance

Real Chrome drove the authenticated source desktop application with a fixture
PTY agent. These browser checks exercised terminal transport and UI behavior;
the real-provider checks are recorded separately below.

| Check | Observed result |
| --- | --- |
| Terminal interaction | Keyboard input, ANSI output, resizing, and literal HTML output worked; terminal output did not become page HTML. |
| Task focus | Task-focus updates worked; an unsaved focus draft survived terminal output refresh. |
| Navigation and reconnect | Navigating away and back reattached to the running session. Hiding the terminal stopped output polling without stopping its process. |
| Stop and resume | A stopped session resumed using the same recorded native ID. |
| Launch failure | Invalid checkout returned HTTP 422; retry remained available and did not duplicate the failed launch. |
| Natural exit | Control-D exited the fixture; the saved-session card updated within four seconds. |
| Narrow window | At 900 × 600, the session UI had no horizontal overflow. |

Local screenshot:
`/tmp/onigiri-session-ui-verified-900x600.png`.

## Real provider acceptance

Both provider checks launched through the source `SessionManager` into a real
controlling PTY. The opening request was:

> Reply only ONIGIRI_SESSION_READY; do not use tools or change files.

| Provider | Version and executable | Observed result |
| --- | --- | --- |
| Claude Code | 2.1.267, `/opt/homebrew/bin/claude` | Interactive launch, stop, exact-ID resume, and restoration of the previous prompt/error transcript passed. A model response was blocked by the existing **Login expired · Please run /login** state. |
| Codex | 0.165.0-alpha.1.2, `/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex` | Returned `ONIGIRI_SESSION_READY`. Immediate stop/resume preserved the native ID; the resumed model returned the same marker when asked what it had returned before stopping. |

Claude's disposable repository trust prompt was accepted only for that test
repository. No login was attempted. Its native conversation ID remained
`eea403aa-16cd-4a2c-a2e7-be4b0e571bdb`, and resume displayed refreshed Onigiri
scope context as well as the original prompt and login error. This establishes
conversation restoration, not successful authenticated Claude model use.

Codex discovery selected the compatible CLI bundled with ChatGPT. At the
inherited hook-review prompt, acceptance selected **Continue without trusting
(hooks won't run)**. The CLI reported hook approval warnings, but the requested
model replies succeeded. No hooks were approved or permission bypass enabled.

The initial Codex experiment exposed a lifecycle problem: the shared daemon
retained a writer after the terminal stopped, and resuming the same conversation
failed with **already has an active writer**. A per-invocation `--no-daemon`
flag fixed process ownership without changing shared configuration. After that
flag was added to production code, a fresh acceptance driver using the final
source manager **without a test override** reopened the saved transcript and
passed another immediate stop/resume cycle with the same native ID:
`01a1b2fc-c6b0-78c2-804a-da638ddb838b`.

The final source command was:

```text
/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex resume \
  01a1b2fc-c6b0-78c2-804a-da638ddb838b --cd <disposable-repository> --no-daemon
```

The earlier daemon-held disposable conversation
`01a1b2fa-a397-7c10-b354-e05a01f870f8` was archived successfully through the
native `codex archive` command. The shared daemon and user conversations were
left running.

## Local provider artifacts and cleanup

The acceptance summary is `/tmp/onigiri-provider-acceptance-summary.json`;
the disposable driver is `/tmp/onigiri_provider_acceptance.py`. Each directory
below contains `onigiri.db`, `actions.jsonl`, `terminal.raw`, and its disposable
`repo/`:

- Claude:
  `/private/var/folders/gx/cg22rrrs5mx_t0gwgx3809t80000gn/T/oni-native-claude-xv6rt3lj`.
- Successful Codex check, including final source-only rerun:
  `/private/var/folders/gx/cg22rrrs5mx_t0gwgx3809t80000gn/T/oni-native-codex-giq7e8f2`.
- Initial Codex daemon diagnosis:
  `/private/var/folders/gx/cg22rrrs5mx_t0gwgx3809t80000gn/T/oni-native-codex-k7hyu3p4`.
- Aborted feature-setting experiment, before a model request:
  `/private/var/folders/gx/cg22rrrs5mx_t0gwgx3809t80000gn/T/oni-native-codex-ao2tm1wp`.

All provider acceptance drivers exited after `manager.shutdown()` and reported
`active_count() == 0`. All four disposable Git repositories remained clean.
Provider conversation history and temporary evidence were retained; temporary
paths are local evidence and may be removed by the operating system.

## Final integration evidence

The final full source suite passed **1,451 tests with 93.93% coverage in
49.75 seconds**. That run reported one SQLite `ResourceWarning` attributed to
the desktop boot-wiring test. A focused rerun with `PYTHONTRACEMALLOC=8`
reproduced it and identified the allocation in that test's fake manager:
`with sqlite3.connect(path)` committed/rolled back without closing the
connection. The fix uses `contextlib.closing` in the test; production code was
not changed. With allocation tracing and `-W always::ResourceWarning` enabled,
all **69 desktop runtime, Cocoa, and main tests passed in 31.30 seconds with no
warnings** after the fix.

All four Node test files passed: item creation, session transport, terminal
controller/navigation, and session-list refresh/focus preservation. Independent
review passed after verifying the Finder environment and SQLite contention fixes.

The final local build passed both bundled-executable verification and
mounted-DMG verification, including CLI, web assets, hooks, terminal resources,
and strict ad-hoc signature verification. Artifacts under the worktree's `dist/`:

- `Onigiri.app`
- `Onigiri-0.1.0-macos-arm64-local.dmg`
- `Onigiri Sessions Preview.app` (separate bundle identity and isolated playground)
- `Open Sessions Preview.command`

DMG SHA-256:
`0fffd83c7fbe517d51982662d15d47151efe080b1ae7df28b634b783aaf101d3`.

The packaged native preview opened with Sessions navigation and the disposable
`PLAY` project. A real Codex session launched from that project, continued
without trusting inherited hooks, and displayed the model response
`ONIGIRI_NATIVE_READY`. Command-Q showed a warning for one active session;
Cancel preserved the running terminal and its transcript. **Stop and Quit**
exited the original process with code 0. Reopening showed the saved session as
stopped and offered Resume conversation. Resume restored the original prompt
and `ONIGIRI_NATIVE_READY` reply; the owned command used native conversation
`01a1b316-5c13-7cf2-9818-7afd8dd05288` with `--no-daemon`.

The acceptance session was stopped through the native panel after verification.
The preview remains open with that saved conversation ready to resume. Its
playground repository remained clean. The preview stores data under
`build/session-preview/store` and works in `build/session-preview/repository`;
it does not use the normal planning store. Its distinct bundle identity is
`io.onigiri.sessions-preview`. The preview bundle records the absolute playground
store path in `LSEnvironment`, so it is a local artifact tied to this worktree.

To test: open the preview, choose Sessions, select the project under Product
planning or choose an epic/story/task attachment, select an installed agent,
and start a session. Resume conversation reopens the existing test conversation.
Claude requires the user's `/login` before it can answer; native Codex may ask
the user to review their existing changed hooks. Acceptance chose to continue
without trusting those hooks.

The app is ad-hoc signed for local testing, not notarized or published. The
installed app was not replaced.
