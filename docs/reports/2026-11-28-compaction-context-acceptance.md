# Compaction context: implementation acceptance

Date: 2026-11-28. Scope: the first implementation increment toward revised Plan 1, tracked as ONI-96 under ONI-94. Tanner's outcome review is ONI-176.

## Result

When Claude Code or Codex delivers `SessionStart` with `source=compact`, Onigiri now rebuilds the project overview and retrieves current records for the last successful automatic lookup. It labels those records as a previous retrieval topic, caps the combined packet at 6,000 characters, and allows one new eligible prompt lookup. A no-hit continuation preserves the previous useful query; a successful new lookup replaces it. Clear/reset forgets it.

Private session state stores only bounded search terms, a claim flag and a scope hash. Hosts, sessions, stores, checkouts and selected project sets are isolated. Subfolders of the same checkout share scope. A bounded file lock serializes lookup/state writes with resets. Current-memory filtering, quiet failures and best-effort telemetry remain in place. No new dependencies, schema migration, host events or search-ranking changes were introduced.

The implementation and independent review are complete. **1,508 tests passed; total coverage is 93.32%**, above the configured 80% gate. This is source-level acceptance in an isolated worktree, not an installed-client or native scheduling certification.

## Source and environment

- Base: `dev` at `418d984d48dea820d3d7462f21ef9d16ceb066ed`, matching the existing orientation implementation. Main did not yet contain it.
- Branch: `codex/plan-one-compaction`.
- Tested `src/onigiri/orient.py` SHA-256: `e786d08c81b856faec70bc6ee8a25636868a004a15d814676bf891bae977b92f`.
- Worktree: `/Users/tannerkunz/.codex/worktrees/plan-one-compaction/onigiri`.
- Runtime: macOS, Python 3.13.12, existing development environment at `/Users/tannerkunz/coding/onigiri/.claude/worktrees/voice-tracking-ui-plan-d5f967/.venv/bin/python`.
- Installed hosts inspected: Codex CLI 0.134.0; Claude Code 2.1.311.
- Production task records were used only through authorized Onigiri CLI tracking. Tests used disposable stores. Existing dirty main-checkout files and other active stories were preserved.

## Verification and review

| Check | Observed result |
|---|---|
| Orientation baseline before implementation | 124 passed |
| Initial recovery regressions, before implementation | 11 expected failures, 1 passed |
| Initial focused implementation checks | Exposed and fixed a bound-default budget regression; a new subfolder check exposed and fixed scope resolution |
| Pre-review focused/full runs | 146 focused passed; 1,506 full passed, 93.32% coverage |
| Independent review round 1 | Reproduced topic loss after compact → no-hit `continue` → compact |
| Regression for that finding | Both host cases failed before the fix; both pass afterward |
| Final focused suite | 148 passed in 7.92 seconds |
| Independent recheck | Same 148 tests passed in 6.92 seconds; no remaining required fixes |
| Final full suite | 1,508 passed in 60.76 seconds; 93.32% total coverage, orientation module rounded to 98% |
| Patch hygiene | `git diff --check` passed |

One supporting agent performed both the bounded host investigation and independent diff review. The reviewer inspected callers, scope isolation, file ownership and permissions, malformed-state handling, same-inode locking, output budgets and current-memory filtering. Its final verdict was to ship this increment, while retaining the native-delivery qualification.

The suite covers repeated compact/prompt cycles for both hosts, fresh changed records, excluded superseded/proposed memories, clear/reset, no-hit continuations, workspace boundaries, subfolders, input/state/output limits, invalid IDs, symlinks, damaged legacy state, lock timeout, concurrent prompts, a reset/claim race, and telemetry failure after useful context is produced.

An earlier full run in the restricted sandbox reported 30 failures, 1,465 passes and 17 setup errors, plus a coverage write error. The reports identified blocked loopback sockets, process inspection and native desktop services, and an unwritable coverage path. The complete suite then passed with those existing local-test permissions and coverage output under `/private/tmp`; no tests were skipped to obtain the passing result.

Reproduce from the worktree with the existing development Python and this checkout's source selected explicitly:

```sh
PYTHONPATH="$PWD/src" /path/to/development/python -B -m pytest \
  tests/test_orient_hook.py tests/test_orient_cli.py tests/test_orient_block.py \
  tests/test_orient_resolve.py tests/test_recall_trigger.py \
  --no-cov -p no:cacheprovider

PYTHONPATH="$PWD/src" COVERAGE_FILE=/private/tmp/oni-plan-one.coverage \
  /path/to/development/python -B -m pytest \
  --junitxml=/private/tmp/oni-plan-one-full-final.xml --tb=short -p no:cacheprovider
```

The full suite needs local socket/process/native-test permissions. Temporary raw reports were saved as `/private/tmp/oni-plan-one-full.xml` (restricted run), `/private/tmp/oni-plan-one-full-unrestricted.xml` (first passing run), and `/private/tmp/oni-plan-one-full-final.xml` (final passing run). These scratch files are not permanent artifacts; this report preserves the results and commands.

## Native delivery: exact limits

The existing global Onigiri definitions already include `SessionStart` matching `startup|clear|compact` and `UserPromptSubmit`. No settings, trust records, credentials, installed CLI/app or active chat were changed. The new code has not been installed or activated on this machine.

A disposable Codex app-server check stopped before initialization. Its first attempt could not write the default runtime SQLite state. Redirecting runtime state/logs then exposed installed 0.134.0's inability to parse the existing `ultra` reasoning value, followed by `Operation not permitted`. The model stub was never started: zero model requests and zero model-token cost. Claude's native compaction lifecycle was not exercised. These failures establish no native timing result.

Current [Codex hook documentation](https://learn.chatgpt.com/docs/hooks#sessionstart) describes compact context before continuation. The inspected installed release appears weaker: [history replacement queues the compact event](https://github.com/openai/codex/blob/rust-v0.134.0/codex-rs/core/src/session/mod.rs#L2609), while [the turn implementation](https://github.com/openai/codex/blob/rust-v0.134.0/codex-rs/core/src/session/turn.rs) dispatches pending startup hooks before its sampling loop and returns to that loop after mid-turn compaction. This is a **source-supported inference**, not an observed host result: mid-turn compact recovery may wait until the next turn on 0.134.0. Its [PostCompact handler](https://github.com/openai/codex/blob/rust-v0.134.0/codex-rs/core/src/hook_runtime.rs#L403) does not provide a demonstrated additional-context workaround. [Claude documents the compact SessionStart route](https://code.claude.com/docs/en/hooks#sessionstart).

Onigiri's guarantee begins when the host delivers the compact event. A later native acceptance run should use a disposable repository/store, an ephemeral thread and a local model stub. Record event/request ordering without request bodies; change a fixture title between initial sampling and compaction; check whether immediate continuation sees it; then compare the next turn. Manual/pre-turn compaction is a separate control. Resolve the client/config mismatch through the normal supported path and preserve native hook trust review. Account for unrelated global usage hooks before running outside a sandbox.

## Tracking and next gate

Tanner approved the scoped active-story exception with **“Allow this scoped exception”**. It applies only to ONI-94. The implementation task can be completed; Tanner's ONI-176 review remains open and the story is not declared approved.

The registered ONI repository points to main, where the orientation test files do not exist. The CLI cannot attach a test target from this checkout without changing the shared repository mapping. Completion evidence is therefore this worktree's recorded full-suite result, with an explicit audited `--force --reason` completion rather than a fabricated green result or a false `--not-applicable` claim. The registered-main test status remains `none`.

This change does not establish that Onigiri beats Beads or that Plan 1 has product-market fit. The next Plan 1 evidence gate remains real frozen resume/handoff fixtures and the prospective 30-run pilot plus 15-run configured-Beads comparison. Automatic context correctness is a prerequisite, not a substitute for those outcome measurements.
