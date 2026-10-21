# Agent-workflow release baseline

Historical snapshot captured at `2026-09-20T04:11:03Z` from revision
`2cc2ecad3e97f36b5ba3da04367c57b88aa7652e` in worktree
`/Users/tannerkunz/coding/onigiri/.worktrees/agent-workflow-reliability`. The
CLI was `/Users/tannerkunz/coding/onigiri/.venv/bin/oni`. `ONIGIRI_HOME` was
unset, so source-defined resolution selected
`/Users/tannerkunz/.local/share/onigiri/onigiri.db`; the source database was
1,388,544 bytes with SHA256
`e225b36260fb52894b8a559db3f485de6b21ccfb5420ad29525452972d8e2b04` at
capture. The checked-in CLI stdout fixtures under
`docs/reports/fixtures/onigiri-release-baseline/` are the reproducible
historical state; future live measurements must be labeled separately.

## Release subtree

The release root is `ONI-11`, “Agent workflow reliability release”. Its
`tree --depth 3` contains 23 nodes: one epic, seven stories, and 15 tasks
(`ONI-19` through `ONI-33`). At capture, `ONI-11` was `working`, `ONI-18` was
`working`, `ONI-19` was `working`, and the other release tasks were `backlog`.
The parent story has `ONI-19`, `ONI-32`, and `ONI-33`; `ONI-19` has no children.
Global `oni next --json` selected unrelated `LANG-1`, so the fixture and resume
procedure use the release-scoped form.

## Reproducible measurement

The exact captured stdout and hashes are listed in the fixture README. Recompute
all historical byte counts and counts without a live store as follows:

```sh
cd /Users/tannerkunz/coding/onigiri/.worktrees/agent-workflow-reliability
FIX=docs/reports/fixtures/onigiri-release-baseline
wc -c "$FIX"/*.json
jq '[.[] | select(.path | startswith("ONI/ONI-11"))] | length' "$FIX/tree-ONI-11-depth-3.json"
jq '[.[] | select(.depth == 1)] | length' "$FIX/tree-ONI-11-depth-3.json"
jq '[.[] | select(.depth == 2)] | length' "$FIX/tree-ONI-11-depth-3.json"
jq -r '.key, .path' "$FIX/next-ONI-11-task.json"
sha256sum "$FIX"/*.json
```

The fixture results are 35,902/6,920/2,006/1,934 bytes and 23/7/15
node/story/task counts. They contain only records under `ONI-11`; the scoped
next result is `ONI-19`. To make a new live measurement, run the four CLI
commands named in the fixture README into a fresh temporary directory, record
the resolved store and database hash, and label that output with its own
capture time; do not overwrite or reinterpret this historical snapshot.

## Manual resume procedure

1. Start in the worktree and set `ONI` to the explicit path above.
2. Run `tree ONI-11 --json --depth 3`; use this release tree rather than the
   global `next` result.
3. Run `show ONI-19 --children --json` and `show ONI-18 --children --json`.
4. If exactly one release task is `working`, resume that unique leaf task. If
   multiple release tasks are `working`, stop for an orchestrator ownership
   decision. If none are `working`, use `next --under ONI-11 --kind task --json`
   and resume its result (until claim/lease is implemented).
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
