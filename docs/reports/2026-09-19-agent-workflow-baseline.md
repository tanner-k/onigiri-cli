# Agent-workflow release baseline

Measured 2026-09-19 from revision `2cc2ecad3e97f36b5ba3da04367c57b88aa7652e`
in worktree `/Users/tannerkunz/coding/onigiri/.worktrees/agent-workflow-reliability`.
The measurement used `/Users/tannerkunz/coding/onigiri/.venv/bin/oni` and made
no live mutations.

## Release subtree

The release root is `ONI-11`, “Agent workflow reliability release”. Its
`tree --depth 3` contains 23 nodes: one epic, seven stories, and 15 tasks
(`ONI-19` through `ONI-33`). Current live statuses are `ONI-11` epic
`working`, `ONI-18` story `working`, `ONI-19` task `working`, and the other
release tasks `backlog`. The parent story has `ONI-19`, `ONI-32`, and `ONI-33`.
`ONI-19` has no children. `oni next --json` returns unrelated `LANG-1`, so
resume must be release-scoped manually.

## Reproducible measurement

```sh
cd /Users/tannerkunz/coding/onigiri/.worktrees/agent-workflow-reliability
ONI=/Users/tannerkunz/coding/onigiri/.venv/bin/oni
$ONI tree ONI-11 --json --depth 3 > /private/tmp/oni19-tree.json
$ONI show ONI-18 --children --json > /private/tmp/oni19-story.json
$ONI show ONI-19 --children --json > /private/tmp/oni19-task.json
$ONI next --json > /private/tmp/oni19-next.json
wc -c /private/tmp/oni19-tree.json /private/tmp/oni19-story.json \
  /private/tmp/oni19-task.json /private/tmp/oni19-next.json
jq '[.[] | select(.path | startswith("ONI/ONI-11"))] | length' /private/tmp/oni19-tree.json
jq '[.[] | select(.depth == 1)] | length' /private/tmp/oni19-tree.json
jq '[.[] | select(.depth == 2)] | length' /private/tmp/oni19-tree.json
```

Two complete runs produced byte-identical JSON. Observed output: tree 35,902
bytes; story show 6,920; task show 2,006; next 1,200; node/story/task counts
23 / 7 / 15. Supporting reads were `docs/testing.md` 6,158 bytes/143 lines,
`docs/routines.md` 7,730/158, and `AGENTS.md` 1,406/34.

## Manual resume procedure

1. Start in the worktree and set `ONI` to the explicit path above.
2. Run `tree ONI-11 --json --depth 3`; use this release tree rather than the
   global `next` result.
3. Run `show ONI-19 --children --json` and `show ONI-18 --children --json`.
4. Continue from the active task body/status; substitute another key in
   `show KEY --children --json` when resuming another release task.
5. Keep live mutations with the orchestrator. Any later mutation must carry
   `--actor agent:<name>`; use temporary stores for destructive/concurrency
   checks.

## Missing evidence and ownership

There is no atomic claim/lease, bounded context or full-note retrieval,
structured check/evidence gate, scoped exception dashboard,
diagnostics/backup workflow, or two-session pilot evidence yet. Coordination
is manual; the parent orchestrator owns live planning writes. This measurement
changed no status, note, event, or production data. Historical review text
remains in item bodies and was read through `oni` output.

`oni brief --json` is unsafe to treat as a read in this baseline: it attempted
to publish a note and failed against the read-only store with
`sqlite3.OperationalError: attempt to write a readonly database`. It was not
used for the counts.
