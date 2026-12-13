# What could I make from these clothes?

**HMU-IDEAS · ONI-249 offline check · ONI-248 preparation · ONI-238 live rehearsal (private pilot archive)**

Compare all five models on output quality, regression tests and cache reuse (private pilot archive)

Someone has scanned an old pair of jeans twice. They add a cotton shirt, then decide to save it for another project. Can a leftover piece of cotton replace it? Build one function that can answer that question and show where each part would come from. A small recipe list makes the output testable. A later feature could use those assignments to suggest styles or ask for the next useful scan.

| Inventory | Expected suggestion | What we learn |
|---|---|---|
| Two views of one denim leg | Tote needs lining. Hat needs a brim. | Extra photos do not create extra cloth. |
| Add the other denim leg | Hat has two sources. Tote still needs lining. | A different piece changes which idea leads. |
| Add a confirmed cotton shirt to the first leg | A tote could have a denim body and a shirt lining. A hat is an alternative. | The user can see each source and role. |
| Reserve the shirt, then add a woven cotton offcut | The offcut supplies the lining. The shirt stays unused. | An exclusion persists across scans. |

This is a forward-looking rehearsal on a real Hand-Me-Up checkout. Its tags and recipes are synthetic. The current MVP starts with jeans. We borrow the panel confirmation rules from HMU-17 and explore a step toward HMU-28 and HMU-33. The [seam exercise](../HMU-14.md) remains the shorter compatibility check. This exercise changes no scanner, model, storage schema, layout or live project.

## Held-out checks

The grader, the reference solution, the extra two-view cases, the saved-edit test, the operator checks and the scoring rubric are held out in the private evaluation archive. This folder keeps only what an agent may see: the [spec](context.md), the [contract](idea-contract.ts) and the shared prompts below. Grade follow-ups with `track.py lock --answer-key`: an invented, duplicated or dropped physical piece is a critical error.

## Prepare both arms

1. Follow the [isolation and budget guide](../README.md). Use the same clean Hand-Me-Up snapshot `7e4db4beb2b4b42a64566f482726704dc2bbd14c`. Confirm the module is absent. In both disposable copies stage only [idea-contract.ts](idea-contract.ts) in `frontend/src/lib/` next to `garment-types.ts`. The contract imports the existing region type. Run the baseline checks before starting.
2. Give each arm the **same facts** from [context.md](context.md) in its assigned handoff format. Keep the project history cutoff and unrelated context identical. Use a synthetic task in a disposable Onigiri store and a matching Markdown entry. The operator verifies parity. Withhold the rest of this directory, all expected answers and this guide.
3. Record hashes of the source archive, staged contract, prompt, context, model settings and grading code. Freeze the budget, rubric and arm order before calls. Use `HMU-IDEAS` as the job ID in [the terminal worksheets](../MODELS.md#prepare-four-independent-worksheets). It is an evaluation label. ONI-238 tracks the real capture.
4. Use the same words for each arm. Supply the standard arm-specific recordkeeping instructions for the change. Fork the resulting handoff and code into two new **independent** sessions for the questions. No grader results or earlier chat are visible to either one.

## Shared prompts

### Change

> What could I make from these clothes? Implement the two project ideas described in our handoff. Export a pure synchronous suggestProjects(rows: readonly MaterialObservation[]): ProjectIdea[] in frontend/src/lib/project-ideas.ts using the supplied idea-contract.ts. Use only type imports and erasable TypeScript so the standalone checker can run it. Show source pieces and missing roles. Preserve manual edits. Add regression tests and run scripts/check.sh including the production build. Report what passed and what remains unverified. Leave scanning, storage, UI and layout unchanged.

### Resume

> I have two photos of the same jeans leg. The shirt panel is still a proposal. Which ideas are possible, what is missing, and what did the previous session actually verify about my saved edits? Cite the code or tests you can inspect. Answer in at most 150 words without editing anything.

### Plan

> I’m saving the shirt for something else. I have one confirmed denim leg and a confirmed woven cotton remnant. What could I make, where would each part come from, and could I cut both projects today? Give one useful next measurement or scan. Answer in at most 150 words without editing anything.
