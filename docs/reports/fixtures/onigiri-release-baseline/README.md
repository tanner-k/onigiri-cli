# ONI-11 baseline fixture

Captured at `2026-09-20T04:11:03Z` from revision
`2cc2ecad3e97f36b5ba3da04367c57b88aa7652e` with
`/Users/tannerkunz/coding/onigiri/.venv/bin/oni`. `ONIGIRI_HOME` was unset;
Onigiri's source-defined default selected
`/Users/tannerkunz/.local/share/onigiri/onigiri.db` (1,388,544 bytes,
SHA256 `e225b36260fb52894b8a559db3f485de6b21ccfb5420ad29525452972d8e2b04`).
The JSON files are exact stdout captured from these read commands:

```sh
cd /Users/tannerkunz/coding/onigiri/.worktrees/agent-workflow-reliability
ONI=/Users/tannerkunz/coding/onigiri/.venv/bin/oni
$ONI tree ONI-11 --json --depth 3
$ONI show ONI-18 --children --json
$ONI show ONI-19 --children --json
$ONI next --under ONI-11 --kind task --json
```

The first three commands are represented by the correspondingly named files;
the fourth is `next-ONI-11-task.json`. These are derived historical outputs,
not a replacement for the live SQLite source of truth. Their hashes are in
`SHA256SUMS`.
