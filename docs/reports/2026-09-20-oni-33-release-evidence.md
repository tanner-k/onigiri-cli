# ONI-33 release evidence

Documentation-only task: no source changes, no schema or store mutation.

## What changed

- `AGENTS.md`/`CLAUDE.md` (symlinked): the mutating example now carries
  `--expected-revision`, plus a note on `--session`/`--claim-token` for
  claimed items.
- `README.md`: test-gate section now states `--expected-revision` must be
  the just-read revision, a claimed item's `set`/`test` also need
  `--session`/`--claim-token`, and `oni test` verdicts (exit 0/1 =
  green/red) differ from usage/config errors; `--force --reason` stays the
  only override. Added "Claim, resume, and hand off" (`claim`/`renew`/
  `release`, resuming via `context`/`show`/`history`, checking
  `exceptions`/`rollup` and `review-needed` notes before completing) and
  "Diagnostics and backup" (`oni doctor --json`, read-only; `oni backup
  <path> --json`, new-destination-only, reports validated counts). `note
  ls`/`note show` and `--publish`/`--push` were already correct; confirmed,
  not edited.
- `docs/routines.md`: new "Release activation (after developer review)" —
  the tool/store boundary (branch is a review candidate, installed `oni` is
  a separate copy, live schema stays put until approved), a five-step
  activation table, fresh-restore-only rollback, and links to the ONI-32
  pilot and baseline with the pilot's actual first-pass rate.
- `docs/testing.md`: one sentence tying report-derived evidence to the Done
  gate and the stale-source check, so exit 0 alone isn't implied sufficient.

## Validation

Ran the documented flows against a fresh, explicitly isolated
`ONIGIRI_HOME` (scratch temp directory, never the live store or default
`oni`):

- `oni add` (project → epic → story → task), `oni claim --session ...
  --expected-revision 1` (returned a `claim_token`), `oni set --status
  working --expected-revision 2 --session ... --claim-token ...` (rejected
  with the documented claim-credentials error when the token was wrong,
  succeeded once corrected).
- `oni context <key> --json` returned exactly the packet keys the brief
  names: `task`, `criteria_and_context`, `incoming_blockers`, `activity`,
  `source_evidence` (plus `ancestors`/`references`).
- `oni doctor --json`: read-only, reported `store.status: "current"`,
  `schema_version: 3`, distinct `invocation.path`/`executable.path`.
- `oni backup <new-path> --json`: succeeded once with counts (`keys: 4,
  links: 0, evidence: 0, events: 8`); a repeat call to the same destination
  failed with `"backup destination already exists"`, confirming
  new-destination-only behavior.

Full transcripts are in `.sdd-agent-workflow/ONI-33-report.md` (not
committed). No pytest rerun: source is unchanged, per the brief's condition.

## Links and honest counts

- ONI-32 pilot evidence: [2026-09-20-oni-32-acceptance-pilot.md](2026-09-20-oni-32-acceptance-pilot.md).
  Its fresh-model first-pass extraction rate was **2 of 3**, not 2/2 — worker
  B initially reported present fields as absent and needed a prompted
  correction before its result counted. That failure is preserved in this
  report and in the pilot doc; it is not erased or averaged away.
- Original baseline: [2026-09-19-agent-workflow-baseline.md](2026-09-19-agent-workflow-baseline.md),
  a historical, unmeasured-time manual-resume snapshot (3 reads / 44,828
  bytes) against the then-live store. The pilot's byte/latency numbers are a
  separate, current, single-run capture on a known key against an isolated
  preview store — the two are reported as different capture states in
  `docs/routines.md`, not as a controlled before/after speed comparison, and
  no speed claim is made beyond what was measured.

## Concerns

- `docs/routines.md`'s new section runs longer than the rest of that file;
  kept as one table plus short prose (tables/bullets, not a walkthrough)
  rather than a new file, per the brief.
- Epic `ONI-11` and note/task state changes are out of scope; this task
  touches only documentation.
