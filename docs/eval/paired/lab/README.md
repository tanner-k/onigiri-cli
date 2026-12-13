# Evaluate one handoff in Promptfoo and LangSmith

The [paired pilot](../README.md) asks whether Onigiri helps an agent deliver changes. This exercise teaches how to test the measurement system first. It runs real evaluation software on **invented answers, review labels and token counts**. No model, project database, API key or hosted LangSmith workspace is required.

## First run

From the repository root on macOS or Linux, use Node 22.22.2, npm 10, uv and Python 3.13. Install dependencies once in this directory. The lockfiles are separate from the Onigiri application.

```sh
cd docs/eval/paired/lab
npm ci --ignore-scripts --no-audit --no-fund
uv sync --locked --python 3.13 --no-build
npm test
npm run demo
```

With dependencies already installed, use `npm run demo`. Open `results/comparison.html` and expand **Change → Onigiri**. The JSON beside it contains the same twelve records. Results are private local artifacts, ignored by Git and replaced on a successful rerun. To keep a run, use `npm run demo -- --out results/experiment-02`.

**Expected result** — Promptfoo and the LangSmith Python SDK agree on all twelve cases. Four of the first six pass. Five of the second six pass. The red checks are intentional. A missing result, an unexpected provider, an execution error or a grading disagreement stops the exercise.

## Pilot replays are private

The replays of the 2026-12-12 exploratory runs (`rehearsal.py`, `rehearsal.cjs` and their worksheets) moved to the private evaluation archive with the pilot data. Those runs are exploratory and declare no winner. This lab keeps only the synthetic cases.

## Read the synthetic evidence

1. **Change.** The original build succeeds, but a saved coordinate changes from 7.5 to 8. The updated example retains 7.5. A green build alone cannot verify migration safety.
2. **Resume.** Compare a follow-up claim with whether the earlier session actually checked reload. An accurate statement that verification is missing can pass.
3. **Plan.** The Markdown example recommends cutting without a verified layout. This failure remains after the migration fix. Improving one measure does not resolve every risk.

Trace one row from [examples.json](examples.json) to [the provider](replay.cjs) and [the assertions](promptfooconfig.yaml). The `after` fixture overrides two records and reuses four. Every phase is a different question. The numeric usage fields illustrate interpretation only.

| Layer | Responsibility |
|---|---|
| Promptfoo | Run both handoff providers against the same three prompts, serially, with the result cache disabled. Grade the build, compatibility, evidence, feasibility and review labels where applicable. |
| [Validation](records.py) | Check the two full grids, version, known answers, component scores and absence of provider usage against the fixture. Discard free-form logs and configuration. |
| [LangSmith](bridge.py) | Run four local experiments, one per workflow and version, against three shared example IDs. The replay target returns the captured answer. Python evaluators use the same underlying evidence to calculate the scores again, without another inference. |
| [Report](report.py) | Compare the before and after judgments for each workflow. Expand a row for sample tokens, pass flags, run IDs and its shared example ID. |

The local SDK uses [`upload_runs=False`](https://reference.langchain.com/python/langsmith/evaluation/_runner/evaluate). The pinned SDK labels that switch beta. The demo disables ambient tracing, drops inherited credentials and blocks outbound socket connections in the local Python and Node replay processes. Dependencies still need registry access when first installed. The report contains local replay run IDs. It does not contain traces from a real coding agent.

## A five-minute exercise

Predict the effect of changing `after.resume.oni.claimedVerified` to `false` in a practice copy of [examples.json](examples.json). Keep the earlier check and both graders fixed. Run the comparison into a second folder. The revised resume answer now disagrees with the saved evidence. Verify which check changed and why the new version drops back to 4/6. Restore the fixture before running the tests.

For a mock client review, explain why the 9,000-token failed change cannot be treated as cheaper delivery than the 12,000-token working control. An incremental repair costing 3,000 further tokens would erase the apparent savings. A fresh example and a paid retry have different accounting. Record repair attempts and human time in the live study.

## What comes next

- **ONI-232** covers the private LangSmith workspace. Confirm the account, region and permitted synthetic fields before hosted uploads. Keep credentials out of the repository. The local demo cannot publish anything.
- **ONI-147 and ONI-148** cover actual CLI usage, isolation and the scoring decision. Before a real call, confirm the model ID, billing mode and budget for each provider.
- **ONI-248 and ONI-249** add [project ideas from mixed materials](../ideas/README.md). Try that interactive exercise next. The ONI-238 rehearsal (private pilot archive) used real CLI captures and replayed the grading evidence locally. The shorter [HMU-14 case](../HMU-14.md) remains available. Keep the storage implementation fixed while varying the handoff. Preserve first-pass failures and count all work to an accepted change.
- **ONI-242** covers the consulting case study. Show what changed, what stayed broken and which conclusions the evidence supports. Avoid presenting the synthetic scores as a product benchmark.

Further reading includes [Promptfoo providers](https://www.promptfoo.dev/docs/providers/custom-api/), [JavaScript assertions](https://www.promptfoo.dev/docs/configuration/expected-outputs/javascript/), [JSON output](https://www.promptfoo.dev/docs/configuration/outputs/) and [LangSmith experiment comparison](https://docs.langchain.com/langsmith/compare-experiment-results).
