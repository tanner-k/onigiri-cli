# Agent workflow reliability implementation plan

**2026-09-19 · Planning only. Implementation has not started.**

**Goal:** Make Onigiri reliable for agents resuming across sessions and for a developer supervising their work; use this release backlog to verify the improvements.

**Architecture:** Extend the existing CLI, SQLite transactions/events and web dashboard. Reuse notes, links, test execution and repository resolution. Keep SQLite authoritative and this document a rebuildable projection.

**Stack:** Existing Python/SQLite application and its current web templates/test suite; no new dependency is planned.

**Constraints**

- Project → release epic → feature story → independently verifiable task.
- Every record mutation uses `--actor agent:<name>` and keeps its event in the same transaction.
- Keys remain immutable; all new work stays in backlog until execution is explicitly authorized.
- Use temporary copies for races, rejected transitions and restore tests; preserve live data and historical completion evidence.
- Candidate source/test locations are recorded on each task and must be checked when implementation starts; this plan is based on the behavioral review, not a source audit.

## Dashboard scope

Project `ONI` → epic `ONI-11` — **Agent workflow reliability release**. Label: `agent-workflow-release`.

| Story | Outcome | Tasks |
|---|---|---|
| ONI-12 | Reliable JSON and read-only summaries | ONI-20, ONI-21 |
| ONI-13 | Compact context and complete note retrieval | ONI-22, ONI-23 |
| ONI-14 | Atomic ownership and safe concurrent updates | ONI-24, ONI-25 |
| ONI-15 | Completion evidence tied to delivered work | ONI-26, ONI-27 |
| ONI-16 | Developer exceptions in the existing dashboard | ONI-28, ONI-29 |
| ONI-17 | Installation diagnostics and recoverable backups | ONI-30, ONI-31 |
| ONI-18 | Validate the release using its own backlog | ONI-19, ONI-32, ONI-33 |

## Work and prerequisites

Each dashboard task contains its deliverable, concrete acceptance checks, use of this backlog, suggested model and candidate file paths. `blocks` links mirror the prerequisites below.

| Task | Deliverable | After | Model |
|---|---|---|---|
| ONI-19 | Record the current resume and oversight baseline | Authorization | Luna |
| ONI-20 | Normalize CLI JSON output and error contracts | ONI-19 | Terra |
| ONI-21 | Separate summary reading from explicit publishing | ONI-20 | Terra |
| ONI-22 | Add full note read and bounded note listing | ONI-20 | Terra |
| ONI-23 | Return a bounded task context and handoff packet | ONI-22 | Terra |
| ONI-24 | Add atomic claims with lease renewal and recovery | ONI-20, ONI-23 | Terra; Astra review |
| ONI-25 | Reject stale revisions across CLI and web writes | ONI-24 | Terra; Astra review |
| ONI-26 | Record structured check results and revision identity | ONI-23, ONI-25 | Terra |
| ONI-27 | Gate new completion on relevant evidence or a reason | ONI-26 | Terra |
| ONI-28 | Add scoped exception queries and progress rollups | ONI-25, ONI-27 | Terra |
| ONI-29 | Show ownership and evidence in the existing dashboard | ONI-28 | Terra |
| ONI-30 | Report CLI, database and repository diagnostics | ONI-20 | Terra |
| ONI-31 | Create consistent SQLite backups and verify isolated restore | ONI-30, ONI-25, ONI-27 | Terra; Astra review |
| ONI-32 | Run a two-session and two-agent acceptance pilot | ONI-21, ONI-29, ONI-31 | Terra; Astra review |
| ONI-33 | Publish the concise operator workflow and release evidence | ONI-32 | Luna |

## Execution sequence — only after authorization

- [ ] **Baseline:** measure this backlog's current resume process, retrieval size, evidence coverage and manual ownership procedure.
- [ ] **Read reliability:** normalize JSON/errors, separate summary reads from publishing, then add full notes and a bounded context packet. Update scheduled callers for explicit publishing.
- [ ] **Safe writes:** atomic claims/expiry, revision checks on CLI/web paths, then evidence provenance and completion gates. Astra reviews concurrency and migration choices; Terra implements/tests.
- [ ] **Oversight and recovery:** add scoped exceptions to the existing dashboard; diagnose installation/store identity and verify full SQLite backups in temporary destinations.
- [ ] **Pilot and handoff:** run two fresh sessions and two competing agents on a disposable copy; compare with baseline, document actual results and request developer review.

**Per-task process:** failing acceptance check → smallest implementation → focused tests → recorded evidence and handoff → review. Run the full existing suite at each integration milestone; the September 6 result of 628 passing tests is historical, not a new validation run.

## Use the backlog to test the product

| Improvement | Use these records to verify it |
|---|---|
| JSON / summaries | Read this release through every relevant command; prove previews do not change notes/events/timestamps. |
| Context / notes | A fresh session identifies objective, criteria, blockers, revision and next step from one bounded packet; retrieve the review/plan notes in full. |
| Claims / revisions | Two workers race on a copied task; exactly one wins. Expiry and reclaim never let a stale worker overwrite newer work. |
| Evidence / oversight | Each newly completed release task has relevant revision-linked evidence or explicit non-applicability; dashboard counts match CLI and flag real exceptions. |
| Recovery | Restore a consistent full-store backup to a new temporary location; check integrity plus keys, links, evidence and events. |

**Release acceptance:** zero duplicate active claims; rejected stale writes; 100% evidence/reason coverage for new pilot completions; reproducible restore; two-session resumption from bounded context. Report commands, output bytes and elapsed resume time before/after without claiming unmeasured savings.

**Start later:**

```sh
oni show ONI-11 --children --json
oni ls --under ONI-11 --kind task --json
oni next --under ONI-11 --kind task --json
```

Until atomic claims pass acceptance, a `working` status is not ownership. Coordinate manually. Future workers should use the subagent-driven-development or executing-plans skill when implementation is authorized.

---
Canonical source: Onigiri note `agent-workflow-reliability-implementation-plan-2026-09-19`; task records and dependency links in SQLite.
