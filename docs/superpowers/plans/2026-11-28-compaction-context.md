# Compaction Context Implementation Plan

> **For agentic workers:** Execute this bounded change inline with test-first verification and one independent reviewer. Tanner requested minimal qualified subagents; the same supporting agent audits and reviews rather than spawning an implementer for each step.

**Goal:** Recover fresh bounded project/topic context when compaction events arrive, and permit one new topic lookup afterward.

**Architecture:** Extend the existing private session marker mechanism to retain a bounded prior retrieval query and scope. Reuse the current project resolver, recall path and native hook events; read current data at recovery time.

**Tech Stack:** Python, standard-library filesystem primitives, SQLite FTS5, pytest, existing Claude/Codex hook JSON.

## Global constraints

- Follow the [design](../specs/2026-11-28-compaction-context-design.md).
- Keep startup at 2,000 characters, prompt retrieval at eight matches/6,000 characters, and combined compaction output at 6,000 characters.
- No new dependencies, transcript capture, inference of approval, automatic task changes, new schema migration or every-prompt search.
- Keep the registered main checkout and other worktrees untouched. Work from isolated `dev` baseline `418d984`.
- Keep the live store's revision/claim discipline; current work is ONI-96 and review is ONI-176.

## Implementation and verification checklist

- [x] Inspect installed versus main/dev code and host hook contracts.
- [x] Create an isolated worktree; run existing orientation baseline: 124 passed.
- [x] Record authorization and scoped WIP exception; claim ONI-96.
- [x] Add regression coverage in `tests/test_orient_hook.py` for both hosts, repeated prompt/compact cycles, clear/reset, fresh changed records, scope isolation and cache bounds. Assert a compact event contains the new record text rather than the old rendered result, and the next eligible prompt returns once. Run these first and verify failures arise from the missing recovery behavior.
- [x] Extend `src/onigiri/orient.py` with bounded private query state and safe reset/claim coordination. `prompt_recall` accepts an internal character budget and recovery label so the combined packet fits its ceiling. `handle_hook` selects recovery only on compact events and resets without replay on clear.
- [x] Add/extend boundary tests for missing/legacy/malformed state, symlinks, concurrent prompt delivery and reset/claim races. Preserve existing quiet failure behavior and host-specific namespaces.
- [x] Verify the CLI JSON envelope and telemetry path in `tests/test_orient_cli.py`; add a test showing a failed telemetry write does not discard compaction context. Reuse existing telemetry values unless a distinct value is necessary and compatible without migration.
- [x] Update `docs/session-hooks.md` with lifecycle, cached-data bounds, privacy and Codex 0.134 event-delivery limits. Templates change only if verified host contracts require them.
- [x] Run the focused orientation/recall tests, then the full project checks justified by the shared hook changes. Use disposable fixture stores; preserve all failures and actual source identity in the acceptance report.
- [x] Ask the existing supporting agent to review actual diff and tests; fix substantive findings and repeat relevant checks.
- [x] Perform a bounded native-host check if feasible without changing the user's active session or bypassing hook trust. Record exact client versions and distinguish adapter behavior from event delivery.
- [x] Save the acceptance report and reviewed changes; update Onigiri accurately. Do not call Tanner's review complete or invent green test evidence for the registered main checkout.

Completed: [acceptance report](../../reports/2026-11-28-compaction-context-acceptance.md). Final full suite: 1,508 passed, 93.32% coverage. Independent review cleared the revised implementation after a no-hit continuation regression was fixed. The bounded native probe could not initialize; native timing remains unverified. ONI-96 is done with an explicit worktree-evidence override and its claim released; ONI-176 remains open.

Focused command (use the existing development Python with this worktree's `src` on `PYTHONPATH`):

```sh
python -B -m pytest tests/test_orient_hook.py tests/test_orient_cli.py tests/test_orient_block.py tests/test_orient_resolve.py tests/test_recall_trigger.py --no-cov -p no:cacheprovider
```

The initial five-job/30-run pilot and proposed 15-run configured-Beads extension remain separate experiments. Hook regression tests do not replace their real work fixtures or prove commercial value.
