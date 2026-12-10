# Videos

These planned videos will show a useful result in Onigiri, then link to a walkthrough people can follow at their own pace.

**Production status:** Planning and scripting. No videos have been recorded or published. The screen actions below are checked against the source; timing and narration still need a rehearsal against the running demo.

## First three videos

| Video | Audience question | Visible proof | Target length | Next step |
| --- | --- | --- | --- | --- |
| [Find your next useful step](find-your-next-step.md) | “Where do I start?” | A task connects to a clear outcome, moves to `working`, and gains a history entry. | 90 seconds | [Find your next step](../tutorials/find-your-next-step.md) |
| See what changed while your agent worked | “What did the agent actually do?” | An item shows `agent:demo` activity; its handoff names an unresolved venue detail; a human saves feedback. | 2–3 minutes | [Review work from an agent](../tutorials/review-agent-work.md) |
| Know what still needs checking | “Does done mean someone checked it?” | A task has missing evidence and cannot move to `done`; the presenter explains the check needed and leaves it open. | 2 minutes | [Concepts](../explanation/concepts.md) |

The first video has a full draft storyboard and narration. The other two have briefs below. These are production plans, not watch links.

## Brief: see what changed while your agent worked

**Promise:** A person can inspect an agent's update and give concrete feedback without reading code.

**Opening:** “The invitation has a draft. Before you send it, find out what is still uncertain.”

**Sequence:** Open DOCS-4 from the grouped Board; show its task description, Context, and History; point out `agent:demo`; open **Notes → Invitation handoff**; read the unconfirmed venue detail; append the feedback from the review walkthrough; save and reload. End with a copyable agent request and explain that saving a note does not start or notify an agent.

**Proof to capture:** The agent actor in History and the saved feedback after reload. Do not depict `agent:demo` as a live agent run; it is seeded fictional history.

**Before recording:** Expand this brief into a timed storyboard, rehearse the note-editing sequence, and review the narration with one intended reader.

## Brief: know what still needs checking

**Promise:** A person can distinguish a status update from evidence that work is complete.

**Opening:** “A card can look nearly finished while one important detail is still missing.”

**Sequence:** Read the intended result on DOCS-2; open **Confirm venue** and show missing evidence; try its move to `done` on the Board; show that the task remains open after the reload. Explain that the next step is to confirm and record the venue, not to repeat the drag. Introduce the difference between an automated check and a recorded explanation of manual verification, with a link to the written reference.

**Proof to capture:** The stored status remains open. The current interface reloads after a refused move, so the error message may be too brief to read; use narration to explain the visible result. Do not fabricate a persistent error dialog or a successful check.

**Before recording:** Expand this brief into a timed storyboard and rehearse the refusal on a fresh demo. Keep this demonstration separate from the first video's recording take.

## Production workflow

1. **Prepare:** Follow [Prepare the documentation demo](../how-to/prepare-demo.md). Use only fictional data and the isolated demo at port 8876. Record the source revision and demo setup revision in the video's production record.
2. **Rehearse:** Follow the linked written walkthrough. Check every label against the current UI. Record timing estimates from a real rehearsal and revise the script where actions take longer.
3. **Capture:** Record one browser window, with unrelated tabs and notifications out of frame. Make text readable at the final viewing size; enlarge the browser text if needed. Pause after each action so viewers can locate the result.
4. **Edit:** Lead with the viewer's problem and show the visible result. Remove long waits without implying the product performs actions it does not perform. Identify demo data and simulated agent history.
5. **Make accessible:** Supply a corrected transcript and timed captions. Narrate the control's name and the result; do not rely on color, sound, or pointer position alone. Avoid flashing transitions and background music that competes with speech.
6. **Validate:** Have a person unfamiliar with Onigiri watch and attempt the linked walkthrough. Note where they hesitate, revise, and repeat the affected steps. Check captions for accurate wording and timing and test playback with sound off.
7. **Publish when ready:** Add the actual watch URL, recording date, checked product revision, transcript, and captions to the video page. Select hosting when a recording is ready; until then keep the page marked as unrecorded. Use a normal link or click-to-load player with no autoplay.

## Files and asset conventions

Use the video's page slug consistently across its files. For the first video, that slug is `find-your-next-step`.

| Asset | Location or convention |
| --- | --- |
| Brief, storyboard, production record | `docs/videos/find-your-next-step.md` |
| Screenshot or thumbnail, when captured | `docs/assets/images/videos/find-your-next-step-01.png`; add descriptive alt text where used |
| Final transcript, when recording exists | `docs/videos/transcripts/find-your-next-step.md` |
| Corrected timed captions, when recording exists | `docs/assets/videos/find-your-next-step.en.vtt` |
| Raw captures and editable project | Keep outside the repository; record their storage location in the production record |
| Final video | Host the reviewed export and add its real URL to the page; keep large video binaries outside Git |

These paths are naming conventions for future assets. Do not add empty caption files or pretend an unwritten transcript is a finished accessibility asset. The first storyboard includes draft narration that can become a transcript after it is reconciled with the recording.

## Review and maintenance

The content author owns script accuracy; a product reviewer checks the screen actions; an intended reader checks comprehension; the editor owns readable video, captions, and transcript. One person may fill several roles, but first-time-reader feedback must come from someone who has not written the walkthrough.

Recheck affected videos when navigation, UI labels, installation, or completion behavior changes. Keep the written walkthrough current first, then update or clearly mark a recording that shows an older interface. Do not claim time savings or reduced errors without measurements supporting that claim.
