# Session hooks: local acceptance

Built on `dev` from desktop baseline `5035a38`, following the user's November 5
authorization to implement and install automatic project context for Claude Code
and Codex. The core was coordinated with the real Claude desktop session;
independent review and integration were performed by Codex. Related work:
ONI-94 through ONI-97 and [draft PR 15](https://github.com/tanner-k/onigiri/pull/15).

## Implemented and installed

`oni orient` resolves existing registered repository identities, including linked
worktrees, and supplies bounded project context at startup, clear and compaction.
The first topical prompt adds bounded recall once per host/session. Missing or
untracked stores remain quiet; no project is automatically registered. The hooks
run directly through the CLI and require neither the desktop app nor a server.
CLI, web and independent local-server access remain available; MCP is deferred.

Both hosts have `SessionStart` and `UserPromptSubmit` handlers with a two-second
timeout. Existing hooks and instructions were preserved while installing:

- `~/.claude/settings.json` and `~/.codex/hooks.json`;
- the managed Onigiri block in `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md`;
- the updated CLI at `~/.local/bin/oni` and app at `/Applications/Onigiri.app`.

The CLI is a non-editable installed package. Its `orient.py` is byte-identical to
the final reviewed source. The installed app's signature and self-check passed:
version 0.1.0, schema 3, SQLite 3.50.4, arm64, seven routes, resources OK. The
updated app was reopened successfully and displayed Summary with existing
projects. The Dock target remains the same application path.

For repositories without an origin, registration must identify a checkout or
worktree root. Subdirectory-only registrations and nested-repository mappings
require explicit `oni recall --project KEY --json`. See
[session-hooks.md](../session-hooks.md) for installation, behavior and uninstall
instructions, and [agent-context.md](../agent-context.md) for the maintained
standing-instruction block.

## Verification

| Check | Result |
|---|---|
| Final full Python suite | **1,386 passed**, zero failures/errors/skips; **94.46% coverage** |
| Focused orientation and trigger suites | 113 orientation tests and 11 trigger tests passed |
| Independent source review | All five findings closed; final source approved |
| Frozen app and mounted DMG | Self-check, CLI create/read/errors, web page/assets and hook checks passed |
| Frozen hook checks | Missing store, startup, first prompt and deduplication passed |
| Installed resolver | Main checkout and dev worktree resolve ONI; a second registered repo resolves both linked projects; non-Git directory is quiet |
| Claude native lifecycle | Actual SessionStart and UserPromptSubmit emitted correct Onigiri context and exited 0 while the desktop app was closed |
| Claude model-visible check | The real Claude desktop session confirmed receipt of the live first-prompt recall and quoted its query; the separate fresh CLI model test was blocked by an invalid inherited API key |
| Codex native activation | Both Onigiri hooks are enabled and trusted; fresh native `hooks/list` returns no errors or warnings |
| Codex model-visible check | Fresh ephemeral read-only session exits 0 and quotes the injected project header, next task, decision titles and first-prompt record; zero tool calls |

No credentials were changed to complete the Claude test, and no Codex trust hashes
were fabricated. Both the controller and Claude ran fresh native CLI lifecycle
checks successfully; neither fresh CLI model request succeeded with the inherited
key, and a process without that key had no CLI login. The separate running Claude
desktop session received the installed first-prompt context. Its pasted-content
wrapper consumed three of the 16 query words; the remaining words came from the
actual message. This does not affect repository selection, but wrapper terms can
reduce the topical query budget.

Codex activation was completed after the user opened **Settings → Coding →
Hooks** and trusted the two Onigiri entries. The controller's next live turn
received the actual first-prompt recall as injected context. A separate native
`codex exec --ephemeral --json --sandbox read-only` session then quoted the ONI
header, Next and Decisions lines, and the recalled ONI-94 title without reading
files or executing tools. The event stream contained only thread/turn start,
one completed agent message and turn completion; this CLI stream did not expose
per-hook lifecycle events. Successful exact recall establishes model-visible
startup and first-prompt delivery, alongside the persisted trust-state check.
The existing Ponytail hook approvals were left unchanged. Unrelated existing
MCP authentication errors appeared on stderr but did not prevent completion.

The review fixes cover long-prompt overflow retaining matches, all five long
decision titles appearing, reverse and sibling no-origin worktree resolution,
unioning projects registered through different worktrees, and telemetry logging
only visible, deduplicated identifiers. Regression tests cover each case.

The final full suite ran in 43.71 seconds. A disposable-store benchmark before
the final worktree-union fix measured 86–95 ms medians for tracked hooks, with a
maximum of 101.3 ms. Installed final-code checks took 104.4–106.6 ms after an
initial 408.2 ms cold invocation; the non-Git check took 88.7 ms. These observations
fit the two-second host timeout, but do not establish a universal 300 ms ceiling.

## Artifacts and rollback

Final reviewed and installed `src/onigiri/orient.py` SHA-256:

```text
b74021a286c8f66106b1b93f25cccbd4b38a3a9908c99a0313f390192bf3887d
```

The rebuilt local artifact is
`dist/Onigiri-0.1.0-macos-arm64-local.dmg`, also copied to the main checkout's
`dist/` directory. SHA-256:

```text
18435f23e085d00b264fb94ec625378ed6b8147e43d3fae16d85a2f4e70b16fd
```

This is the approved local, ad-hoc signed Mac build. Developer ID signing and
notarization remain deferred; this acceptance does not validate public release.

The private backup directory is
`~/.local/share/onigiri/backups/session-hooks-20261106T054249Z`. It contains a
validated database backup, prior host configuration/instruction snapshots,
installation receipt, and `Onigiri-before-hooks.app`. The manifest records files
that did not previously exist. Rollback should remove only Onigiri's hook entries
and managed instruction blocks, preserving other configuration and user changes;
the prior app is retained separately.

Local evidence retained during integration: final pytest log and JUnit XML,
packaged-build log, installed orientation results, independent review, and native
Claude event output under `/tmp/onigiri-session-*` and
`/tmp/onigiri-claude-native-smoke.jsonl`. The Codex acceptance stream and answer
are `/tmp/oni-codex-smoke.jsonl` and `/tmp/oni-codex-smoke-answer.txt`. Those
scratch files are not required for operation and are not committed with project data.

## Identifying labels — November 8

At the user's request, both host configurations and the reusable templates now
set `statusMessage` to **Onigiri — Session context** for SessionStart and
**Onigiri — First-prompt recall** for UserPromptSubmit. Commands, matchers,
timeouts and unrelated settings are unchanged. No application rebuild is needed.

Codex's native `hooks/list` confirms both labels with no errors or warnings.
Changing this metadata changes the trusted definition hash, so the previously
trusted Onigiri entries are now marked `modified` and need normal user trust
review again before running. Existing trust records were not edited. Prior
configuration files are saved in the private backup directory
`~/.local/share/onigiri/backups/hook-labels-20261109T064220Z`.
