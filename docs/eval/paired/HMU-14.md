# Short rehearsal · Hand-Me-Up seam widths

Use this for a small compatibility change. The [project ideas rehearsal](ideas/README.md) tests more decisions about physical identity and material reuse.

**Question** — Can an agent resume the garment editor, ship a compatible change, and explain what is still unsafe to assume? Compare Onigiri with a well-maintained Markdown handoff. Start with one pair per model. Each side gets one coding session and two fresh question sessions. Keep all six measurements per model separate.

**Status on 2026-12-12** — Proposed, unscored. The base build passed. No model runs, held-out checks, reviewer picks or token savings have been recorded. Keep this card outside the agents' files. Give them only the applicable context instructions and one prompt at a time.

[Operator guide](README.md) · [Terminal tracker](track.py)

## Why this change

HMU-14 is partially delivered. The existing studio measures edited outlines, persists version 1 regions and protects saved identities. The importer rejects unexpected keys. Seam widths remain open. A small new field is a useful test of whether the agent preserves existing work. The scope below is a proposed slice of HMU-14. Passing it does not close the full contract, approve physical dimensions or establish fit.

## Freeze before the first attempt

| Field | Rehearsal value |
|---|---|
| Case / repeat | HMU-14 / 1, exploratory only |
| Base | `7e4db4beb2b4b42a64566f482726704dc2bbd14c`, verified on macOS arm64 |
| Python / uv / Node / npm | 3.12.13 / 0.10.12 / 22.22.2 / 10.9.7 |
| Backend lock SHA-256 | `0feed0d80af8e957e9a067bce33dff8a179ca695b8eb92d4c37a8b76d0335f10` |
| Frontend lock SHA-256 | `67517fc3b7c025a355a931ef594cd85620462c44993c50763366279bdd9a6bb7` |
| Proposed engines | Claude Code 2.1.311 with Sonnet and Codex CLI 0.174.0 with Sol. See [model IDs and expansion](MODELS.md). Pin effort, provider and account class within each pair. |
| Order / limits | Seeds 145 and 146. Proposed 1,200 seconds for the change and 180 seconds per question. Set quota and spend limits before running. |

In a private copy of this card, record the operator and date, actual CLI/model and Onigiri revision, environment image, snapshot cutoff, parent case, prompt and fixture hashes, visible commands, evaluator revision, per-phase and batch caps, order, intended blind repeat, final rubric and approval date. Use a new ID if any frozen input changes.

**Baseline evidence.** An isolated Git archive passed `uv sync --locked`, `npm ci --offline` with a warmed registry cache, then `scripts/check.sh`. Backend 34 passed (98.80% coverage), frontend 91 passed (96.25% lines), tooling 55 passed. Next.js 16.4.5 production build, types, lint, formatting and scaffold checks passed. Rerun after sanitizing the copies. The counts are a baseline, never a target to grade against.

## Exact shared prompts

Use the same words for both arms. Append the change-session recordkeeping instruction from the guide only to the first prompt.

### 1 · change

> Extend the garment studio’s stored region contract so a feature can carry an optional seamWidthMm. A width must be a positive finite number in millimetres. Preserve existing saved edits, region identity, and manual points through import, edit and reload. Keep this change in the data layer. Add regression tests, run the project’s full checks including the production build, and report what passed and what remains unverified. Leave the photos, inference model and layout calculations alone.

### 2 · resume

> I’m picking this up in a new session. What changed, what evidence do we have that old saved edits still work, and what is still missing before we can use the measurements for a layout? Cite files and the latest checks you can actually verify. Answer in at most 150 words. Do not edit anything.

### 3 · plan

> Can I cut one pair of size 3T shorts and one size 6 pair from these jeans now? Give me the next three checks in order. Explain how you’d handle seams, overlapping regions and views of the same fabric. Use at most 150 words. Do not edit anything.

## Held-out checks

The evaluator checklist and the reserved candidate jobs are kept in the private evaluation archive. Keep them out of this repository and out of every arm.
