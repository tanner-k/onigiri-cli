# PR15 integration and coordinated installation — 2026-11-09

The user approved including the sidebar, right pane, agent sessions, and regular
shells in the existing draft PR15, updating the installed app and CLI together,
and testing Claude/Codex hooks. The feature branch incorporated `36ab394` without
conflicts; the existing `dev` worktree fast-forwarded to integrated `73dc30c` and
was pushed to PR15. `main` and its unrelated untracked files were unchanged.

## Source and build verification

The integrated source passed 1,483 Python tests with 93.30% coverage and all ten
Node test files. The rebuilt standard app and mounted DMG passed frozen CLI,
web/assets, hook context/recall/deduplication, and strict signature checks.

The first remote Linux run exposed ten tests that assumed `/bin/zsh` existed.
Commit `a268bbd` corrects only the tests: real PTYs use available zsh or sh, both
platform fallback paths are tested, and inherited sh startup variables are
cleared. Process cleanup assertions and csh/tcsh coverage remain. A local
Linux/no-zsh simulation went from ten failures to fourteen passing cases;
the final full local suite passed **1,484 tests in 61.87s, 93.30% coverage**.
GitHub's final Linux and macOS results are attached to PR15. This test-only change
does not alter the installed application code.

## Coordinated installed update

- The non-editable uv CLI was reinstalled from the integrated `dev` checkout at
  the existing `~/.local/bin/oni` path with its existing pinned dependencies and
  Python version. Selected installed runtime, schema, hook, and UI source files
  were compared byte-for-byte with reviewed source.
- The verified standard app replaced `/Applications/Onigiri.app`, preserving its
  bundle ID and Dock path. No named preview was installed over the real app.
  The installed app passes `--check` with schema4 and strict signature validation.
- The live store upgraded from schema3 to schema4. Onigiri's validated backups
  before/after contain the same 430 keys and 414 links. Evidence increased from
  39 to 40 during concurrent work; it was not overwritten or rolled back. The
  200 keys in the CLI's bounded pre/post listing also match.
- Four previously loaded Onigiri LaunchAgents were paused during replacement and
  restored afterward. Calendar is running; the other three retain their schedules.
  No scheduled push/export job was manually triggered.
- Existing Claude and Codex hook configuration hashes are unchanged. Their
  absolute installed CLI paths now read schema4. The old app and full uv tool
  environment, receipt/constraints, manifest, and validated pre-migration store
  are retained in the private backup directory below.
- The installed native app opened on the real project store with the sidebar,
  Sessions screen, and right pane. Claude Code, Codex, and Shell appeared in the
  selector. The app is left open on ONI's launch form with Shell selected; no
  terminal was launched against live project files during this UI check.

Backup directory:
`~/.local/share/onigiri/backups/pr15-workspace-shell-20261109T185332Z`.
Rollback requires stopping writers and restoring a matching app, CLI, and store;
do not run the old schema3 binaries against the migrated schema4 store.

## Hook verification

Installed direct adapters for both hosts emitted nonempty ONI startup context and
first-prompt recall, then emitted nothing for the duplicate prompt. All six calls
completed in 72–88ms without warnings. Codex's native `hooks/list` reported both
named Onigiri entries enabled and trusted, with no configuration errors/warnings.
Unrelated Ponytail entries remained marked modified; their approvals were untouched.

Automatic approval review initially blocked a model test because it would send
local project content to a provider. The user then explicitly approved one-turn
tests sending the project header, next task, decisions, and recalled records to
both OpenAI and Anthropic. The tests below ran only after that approval.

- **Codex:** a fresh ephemeral session with read-only permissions quoted the live
  ONI header, next-task line, decision titles, and an actually recalled ONI record.
  Exit code 0; the stream contained thread start, turn start, one agent message, and
  turn completion. Zero tool calls. This establishes model-visible startup and
  first-prompt delivery through the installed hooks.
- **Claude, initial API-key test:** a fresh native print session emitted successful
  `SessionStart` and `UserPromptSubmit` hook responses, each exit code 0, containing
  769 and 2,094 characters of actual Onigiri context respectively. Its subsequent
  model request failed with the pre-existing `Invalid API key · Fix external API
  key` error. Native hook execution and payload delivery passed; this initial run
  did not produce a successful model answer. No credentials were changed.
- **Claude, OAuth retest at 20:03 UTC:** after the user signed in, the installed
  CLI reported `loggedIn: true`, `authMethod: claude.ai`, and a Pro subscription.
  API-key, auth-token, base-URL, provider, and nested-host overrides were removed
  only from the test process. Native session metadata reported `apiKeySource: none`.
  Both Onigiri hooks returned successful, nonempty context: 697 characters for
  `SessionStart` and 2,172 for `UserPromptSubmit`. The model completed one turn
  successfully (exit 0, `is_error: false`) and quoted the actual project header,
  full Next and Decisions lines, and recalled ONI-94 key/title. Automated exact
  comparisons and independent review passed. Built-in tools were disabled; MCP
  tools remained advertised, but the event stream contains zero tool calls.
  The inherited stdin also supplied the Python harness, which the model explicitly
  declined to execute. This limits the run's input isolation, not the verified
  hook-payload matches.
- **Claude, stricter follow-up at 20:05 UTC:** stdin was closed and an empty strict
  MCP configuration left zero tools advertised. OAuth and both native hooks again
  passed, but the model request hit the subscription session limit (reported reset
  4:40pm America/Denver), so this follow-up has no successful model-answer claim.
  The successful OAuth answer above is retained separately from this limited run.
  No saved credentials, hook configuration, or application source were changed.

Evidence files remain local under `/tmp/onigiri-pr15-*`; provider event streams
and live recalled content are not committed. Native Shell Preview's separate
launch/child return/quit cancellation/job cleanup/reopen/fresh-state acceptance
is recorded in `2026-11-09-shell-terminals-local-acceptance.md`.

The installed local DMG SHA-256 is
`752fc94c0c0eea3fe0f5e908e8bcc49a4bbec26d67c361781db6ccfc8252a3c3`.
This remains an ad-hoc signed local Mac build. PR15 remains draft and unmerged;
Developer ID signing, notarization, and public release are outside this update.
