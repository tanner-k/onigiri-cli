# Optional shell terminals: local acceptance — 2026-11-09

Implemented on `codex/embedded-agent-sessions` after `281ece3`, in the isolated
embedded-agent-sessions worktree. No merge or publication.

## Delivered behavior

- **Open with** offers Claude Code, Codex, and Shell. New terminal forms remember
  the last launched type through the existing SQLite session registry, including
  app restarts. Changing the selector alone does not launch anything.
- Shell opens the account's configured interactive login shell in the selected
  registered checkout/worktree. Child commands return to the same prompt.
  Opening requests are hidden and disabled for shells and rejected by the API.
- Project, epic, story, task attachment, task focus, project accents, navigation,
  and the right pane use the existing terminal infrastructure.
- Shell exit ends the terminal. **Open new shell** creates a fresh session with
  the original attachment, launch directory, and task focus. It does not restore
  jobs, environment changes, or a later directory change.
- Stop/Quit covers the shell and foreground/background process groups in its
  owned POSIX session. The native quit copy distinguishes fresh shells from
  resumable managed agent conversations.
- Transactional schema3-to-schema4 migration permits Shell while preserving
  agent rows, rowids, conversation IDs, references, indexes, and backup/rollback
  behavior. The installed CLI and live tracked-project store were not upgraded.

## Verification

Final complete suite, with native WebKit, loopback sockets, and process inspection
available outside the restricted command sandbox:

```sh
.venv/bin/pytest --basetemp=/tmp/oni-shell-tests-final \
  -o tmp_path_retention_policy=failed \
  -o addopts='--cov=onigiri --cov-report=term-missing --cov-fail-under=80' -q
node --test tests/*js.cjs
```

**1,483 Python tests passed in 56.20 seconds; 93.30% coverage. All ten Node test
files passed.** The final runs reported no warnings. `git diff --check` passed.
The activation fixture also passed its complete disposable upgrade, backup,
environment guard, and migrated-server rendering checks.

Real PTY regressions cover ordinary commands, cwd, child return, resize, explicit
exit, provider preference after manager recreation, csh/tcsh login compatibility,
foreground/background jobs, unrelated-process survival, and failure recovery.
Independent review reproduced and resolved csh/tcsh flag incompatibility and
cleanup errors that could skip later terminals or disable input after a failed
Stop. No actionable review findings remained.

The initial broad run was blocked by sandbox restrictions on sockets and process
inspection. It also exposed two diagnostics fixtures that hardcoded schema4 as
a future version; they now derive old/new versions from `SCHEMA_VERSION`. The
final complete run above includes those corrections.

## Browser acceptance

A desktop-authenticated fixture on port8892 used a disposable SHELL project,
sample repository, and real `/bin/zsh` with isolated startup configuration.
No Claude/Codex request or provider trust prompt was used.

- Selecting Shell hid/disabled the opening request and required explicit launch.
- Keyboard input printed `SHELL_READY`, ran a child `/bin/sh` exiting7, printed
  `CHILD_STATUS:7`, and returned to the same running shell prompt.
- Hiding the pane, inspecting the story, and returning to Terminal retained the
  same process and original attachment/project identity.
- Typing `exit` produced exited status and exposed **Open new shell**. That action
  created a different session ID in the same launch directory.
- Stop produced stopped status. Reloading the launch form selected Shell, with
  no active terminals and no automatic launch. No JavaScript console errors were
  observed; Chrome reported only a form-field naming advisory.
- The disposable browser tab and server were closed after verification.

## Packaged preview and native acceptance

The local build completed, and both the app and read-only mounted DMG passed the
bundled CLI, web/assets, hooks, and schema4 self-checks. Strict ad-hoc signatures
passed for the app and the separate Shell Preview. DMG SHA-256:
`3eb601e4d8cf741644932949f367b3ebb4e7f97443bba41df6082b9b0942df4c`.

Artifacts:

- `dist/Open Shell Preview.command`
- `dist/Onigiri Shell Preview.app`
- `dist/Onigiri.app`
- `dist/Onigiri-0.1.0-macos-arm64-local.dmg`

Shell Preview uses bundle ID `io.onigiri.shell-preview` and the isolated
`build/shell-preview/store`. PLAY and IDEA have sample repositories in that
directory. Its absolute store path ties this preview to this worktree. The
previous Workspace Preview and installed app were preserved.

The initial native check was blocked by the locked Mac. After the user unlocked
it, native acceptance completed on November 9 using the unchanged `bfb659b` build:

- First launch migrated the preview store to schema4. The bundled `oni doctor`
  confirmed current schema and accessible sample repositories. The schema3 backup
  passed an integrity check; all ten original item keys survived. Strict signature
  verification was repeated successfully.
- **Open with → Shell** removed the opening request and launched the configured
  zsh in PLAY's repository. A child `/bin/sh` exited with code 7 and returned to the same
  prompt, where a disposable `sleep 300` background job was started.
- Command-Q displayed the terminal-specific warning. **Cancel** retained shell
  PID 54570, the probe variable, and background job PID 54647; subsequent commands
  and `jobs -l` confirmed all three.
- **Stop and Quit** exited the app, shell, and background job. Independent process
  checks found neither PID alive. The saved session was stopped without an error.
- Reopening displayed the saved stopped session without launching it. The new
  session form still selected Shell. **Open new shell** created a distinct session
  and PID 54825 in the original directory; the probe variable was unset and there
  were no jobs, confirming fresh shell state.
- Typing `exit` ended that shell with exit code 0 and exposed **Open new shell** again.
  Independent read-only registry checks confirmed two distinct Shell rows, one
  stopped and one exited, both attached to PLAY with null conversation IDs. All
  three test PIDs were absent and there were zero running sessions.

The preview is left open on the launch form with Shell selected, ready for user
testing. No production code changed during this follow-up, so the earlier full
suite was not repeated. Only acceptance documentation and tracker evidence were
updated; integration remains a separate user decision.

Manually started Claude/Codex commands use their own context and resume controls;
Onigiri does not capture their conversation IDs. Deliberately detached daemons
in another POSIX session are outside ordinary terminal-job cleanup. If the OS
denies job enumeration or signaling, the runtime reports cleanup uncertainty.
The preview is ad-hoc signed for local testing, not notarized.
