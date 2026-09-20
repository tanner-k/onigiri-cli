# ONI-32 acceptance pilot

This pilot used only `.sdd-agent-workflow/preview-store-d_r4_3hr`; the live
schema-1 store and the existing port-18767 preview were not used.

## Results

Two of three fresh-model first-pass reads correctly extracted the objective,
criteria, blockers, and next step from one `oni context ONI-32 --json` packet.
A succeeded at 9,131 bytes/68 ms and C at 10,188 bytes/95 ms. B read a 10,188
byte packet in 138 ms but initially called present fields absent; its prompted
correction used the same capture, so the result remains **2/3**, not 2/2.

A claimed `ONI-32` from revision 1 to 2. B then observed revision 2 and its
claim was rejected while A's claim was active (48-byte stdout, 75 ms). These
were sequential fresh-worker attempts. The reproducible synchronized
two-process race is [oni32_process_claim_race.py](../../tests/fixtures/oni32_process_claim_race.py):

```sh
.venv/bin/python tests/fixtures/oni32_process_claim_race.py /private/tmp/oni32-race.db
```

It produced one winner and one stale-revision rejection, with both child
processes exiting zero. A separate `PILOT-3` fixture preserved two red check
runs, then recorded a clean local JUnit pass at revision 5→6 and completed
normally at 6→7. Its rollup was 1 total, 1 done, 1 verified; scoped exceptions
were empty. A linked handoff and an attributed `oni-32-pilot-results` evidence
note are present in the preview copy.

`oni backup` created a fresh restored home and validated 182 keys, 109 links,
1 evidence record, and 985 events; `oni doctor` reported the restored store as
readable schema 3.

The historical baseline's active-task manual path is 3 reads / 44,828 bytes,
with no elapsed-time measurement. The current single known-key packets above
are different capture states, so they are reported separately and do not show
a controlled time saving.

Focused regression checks: `88 passed in 3.53s` for claims, revision guards,
completion gates, CLI test recording, and diagnostics. Full suite:
`738 passed in 12.37s` at 92.47% coverage.
