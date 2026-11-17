# Onigiri for Mac

The desktop app opens the existing Onigiri interface in a native Mac window and
starts its own private local server. Keep it in the Dock like any other app.
The CLI and the browser UI remain independent ways to use the same data.
MCP is deferred.

## Install and use

The initial build targets Apple Silicon Macs. Open the DMG and drag Onigiri to
Applications. Open Onigiri from Applications. The first launch asks before
creating a missing store; an existing store is reused. Closing the window keeps
the app available; Quit Onigiri (Command-Q) ends its private server.

A `-local.dmg` is a development build with an ad-hoc signature. It is not a
Developer ID signed or notarized public download. Public distribution needs the
release signing checks below. No automatic update service is installed.

The app, CLI, and `oni serve` use `~/.local/share/onigiri/onigiri.db` by default.
`ONIGIRI_HOME` relocates the data directory for an explicitly launched process.
Finder does not inherit variables from your terminal: for a custom store, launch
both interfaces with the same environment. The app does not create a second
app-only database.

Use New item or Add child to create a project → epic → story → task chain.
Open an item and choose Edit to change its details. Existing revision, claim, and
completion checks apply. A conflicting edit keeps your draft so you can review
the latest stored version. A failed create with an uncertain response is not
retried automatically; inspect the work list before submitting again.

The sidebar contains navigation, search, project filters, and history controls.
Select a project name or item to inspect it in the right pane without changing
the center's filters. Details supports editing and expansion; Terminal keeps its
selected agent when you inspect other work. Project accents identify each tab's
project independently. Use the top-right button to show or hide the pane, or
drag its divider to resize it.

An item draft survives tab changes, hiding, resizing, and expansion. Navigation,
native Quit, and Navigate → Reload ask you to save, discard, or cancel before
leaving a dirty editor. Choosing Discard during Quit takes effect only when you
finish quitting; cancelling the later active-agent warning keeps the draft.
Saved work persists in SQLite. Layout preferences survive navigation during the
current app session, but window size, route, and display preferences are not
restored across app launches. Unsaved drafts are not persisted to disk.

## Terminals and product planning

Open **Sessions** in the desktop app, **Open terminal** on an item, or
**Product planning** on a project.
Under **Open with**, choose **Claude Code**, **Codex**, or **Shell**, an attachment,
and its registered checkout (or an existing Git worktree). Onigiri remembers the
last type you launch for new terminals, including after restarting the app. You
can change the selection before starting another terminal. If that type is no
longer available, the form explains its fallback to an available type.

Claude Code and Codex must already be installed and signed in. Their terminals
use the normal interactive interface, including the agent's own permission
prompts. No API keys are copied into Onigiri.

**Shell** opens your configured login shell in the selected directory. Run
commands such as Git, tests, `claude`, or `codex`; exiting a child command returns
you to the same shell. The opening request field is only for managed agent
sessions. Manually launched agents use their own context and conversation
controls; Onigiri does not capture their conversation IDs for managed resume.

Sessions can attach to any hierarchy level:

- **Project:** the Product planning buttons open a place for direction,
  priorities, discovery, and backlog planning across releases.
- **Epic:** release planning and coordination across stories.
- **Story:** a feature conversation that can continue across several tasks.
- **Task:** a focused unit of implementation or investigation.

For a managed agent, use the opening request to describe what you want it to do. Current
scope, ancestors, child work, and decision memory are supplied as context.
The terminal panel supports typing, paste, ANSI output, and resizing. Hide it
or navigate to another Onigiri page without stopping the terminal. **Reconnect**
reattaches to the existing process; it does not start another one.

**Current task focus** records which descendant task the session is associated
with. Tell the agent in the terminal when you want to change what it is doing;
changing this field does not inject commands into an active conversation. The
agent still claims and updates each task through the ordinary Onigiri workflow.
Attaching to a story or epic does not claim its children, and an agent exiting
does not mark work complete.

**Stop agent** ends that owned process. **Stop shell** ends the shell and its
foreground/background jobs. After `exit` or Stop shell, **Open new shell** creates
a fresh shell with the previous attachment, launch directory, and task focus.
It does not restore jobs, environment changes, or a later directory change.

**Resume conversation** starts the same
agent conversation using its saved native ID and refreshes the Onigiri context.
Closing the Mac window hides it and keeps sessions running. Command-Q asks for
confirmation if sessions are active: Cancel keeps them running; Stop and Quit
ends them before shutting down the private server. After reopening, use Sessions
to resume saved conversations. A resumed conversation preserves its history;
interrupted shell commands may need restarting. Onigiri does not automatically
resume agents or run them after quitting.

Session metadata is stored in the existing SQLite store. Terminal scrollback
is bounded and held in memory; the agent maintains its conversation history in
its own normal storage. After a crash, previous running entries are shown as
interrupted. Process lifecycle is reported directly: **running** means the CLI
is open, including when it is waiting for your input.

The terminal endpoints require the desktop's per-launch cookie and same-origin
writes. Ordinary `oni serve` continues to provide the planning interface without
the ability to launch or interact with terminal processes.

## CLI and browser access

Existing Python installations continue to work:

```sh
oni next --json
oni serve --port 8766
```

The app also includes a matching standalone CLI. It works while the app is closed
and requires neither Python nor a running desktop window:

```sh
/Applications/Onigiri.app/Contents/MacOS/oni next --json
/Applications/Onigiri.app/Contents/MacOS/oni serve --port 8766
```

Open `http://127.0.0.1:8766/` for the browser interface. Quit the terminal's server
with Control-C. Quitting the desktop app does not stop this separate server.
Onigiri does not overwrite an existing `oni` executable or change your PATH.

## Build from source

On an Apple Silicon Mac with Python 3.13 and uv:

```sh
uv sync --locked --extra desktop --group desktop-build
uv run oni-desktop
bash packaging/macos/build.sh --local
```

The build produces `dist/Onigiri.app`, a versioned DMG, and a SHA-256 checksum.
PyInstaller includes Python, dependencies, schema, templates, and static assets.
The build verifies the frozen CLI and browser server using disposable data from
outside the checkout, then repeats those checks on the app inside the mounted
DMG. The macOS CI workflow builds development artifacts without release secrets;
the existing Linux CI continues to cover the CLI and web application.

The packaging experiment first tried py2app 0.28.10. Its standalone builder
assumes `zlib.__file__`, which is absent in uv's Python runtime because zlib is
built in. PyInstaller is the selected fallback; no Python or bundler fork is
required. The app's minimum-version metadata is macOS 13; this is a build target,
not a claim that every older macOS release has been tested.

## Shared-store upgrades

App and core version match; `Onigiri.app/Contents/MacOS/Onigiri --check` reports
app, schema, SQLite, and architecture information without opening user data.
The shared initializer validates a backup before migrating an older on-disk
store. Backups live beside the database with a `.pre-migration-v…-….bak` suffix.
A backup failure prevents migration. New, current, and in-memory stores do not
need this backup. A newer unsupported schema is refused.

For an incompatible version change, stop all writers, including separately
running servers and scheduled CLI jobs, and upgrade the app and CLI together.
Keep the old app and the validated backup until the upgrade is verified.
Restoring a backup can discard newer work: stop all writers first and preserve
the current database and its WAL coherently. Do not delete a live WAL file.

## Signed distribution

A public download requires an Apple Developer membership, a Developer ID
Application identity in the signing keychain, and a `notarytool` keychain profile.
Once those are configured, build from the tested release commit:

```sh
export ONIGIRI_SIGN_IDENTITY='Developer ID Application: Your Name (TEAMID)'
export ONIGIRI_NOTARY_PROFILE='onigiri-notary'
bash packaging/macos/build.sh --release
```

The script signs nested code and the app with hardened runtime, notarizes and
staples the app, creates and signs the DMG, then notarizes, staples, and verifies
the DMG and its contained app. Keep credentials out of source control and PR
builds. Signing/notarization is a separate release gate; a successful local build
does not establish that this gate has passed. V1 updates are manual DMG installs.

Build and manual acceptance evidence belongs in the release pull request,
including tested macOS version, first launch, Dock/reopen, quit, CLI concurrency,
keyboard navigation, and actual distributed artifact verification.
