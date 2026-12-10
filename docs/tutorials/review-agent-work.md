# Review work from an agent

**Status:** Draft; browser steps checked on 2026-11-28 against checkout `5dcb167`, pending first-time-reader validation. Time estimate not yet measured with a new reader.

An agent has drafted an invitation for your community workshop. You want to know what changed, what still needs checking, and what to ask for next.

Allow about ten minutes. Use the demo from the [QuickStart](../quickstart.md). You can do this walkthrough before or after [Find your next step](find-your-next-step.md).

## 1. Open the agent's task

Open [the demo](http://127.0.0.1:8876/), select **Community workshop (DOCS)**, and click **Board**, then **Group by epic**.

Open **DOCS-4**, **Draft invitation**, in the `working` column. Refresh if an agent has made changes since you opened the page.

Read the task description and **Context**. Scroll down to **History** and look for `agent:demo` in the **Actor** column. This is a fictional example of an agent's recorded activity.

**Check:** You can name the task the agent worked on and distinguish its recorded changes from a human's changes.

## 2. Read the handoff

Click **Notes** in the navigation, then **Invitation handoff**. The note is connected to the invitation task and has the `review-needed` label.

Read the draft in the editor. It says the workshop is **Thursday at 18:00 in Library meeting room A**, and that the venue is unconfirmed. All of these details are fictional practice data.

**Check:** You can identify the unresolved detail: the room has not been confirmed. The draft is ready to discuss, but the invitation is not ready to send.

## 3. Leave specific feedback

Add this paragraph at the end of the note without removing the draft:

> Review feedback: Please confirm that Library meeting room A is available for Thursday at 18:00 before this invitation is sent. Keep the invitation marked as a draft until the venue is confirmed.

Click **Save**. Wait for **Saved.**, then refresh the page and check that your feedback remains.

Saving this note records your feedback. It does not automatically notify or start an agent. Ask your helper for the **Practice store** directory printed during setup. Replace the bracketed text below with that directory before copying this request into your agent conversation:

> Use the practice store at [paste the printed Practice store directory here]. Set ONIGIRI_HOME to that exact directory for every demo command; if the directory is missing, stop without using the default store. Read the Invitation handoff note and DOCS-4. Summarize the unresolved venue detail and my review feedback. Keep the invitation as a draft; do not contact the venue or send the invitation. Tell me what a person needs to confirm next.

The request explicitly keeps this exercise inside the fictional demo. The setup terminal's practice-store setting is not inherited by a later agent session.

## 4. Separate progress from completion

Return to **DOCS-4** through **Board** and read **Context** again. The task has activity, but the demo does not include evidence that the invitation is complete. Its `working` status is consistent with that.

Onigiri can require completion evidence before a task moves to `done`. For work with no automated test, a helper can record a reason explaining the manual verification. That record describes what someone checked; you still need to review whether it meets the story's intended result.

Do not mark **Review: approve the invitation** complete during this exercise. No venue has been confirmed and no actual approval has been given.

**Check:** You can explain what changed, what remains uncertain, and the next confirmation needed. Your feedback survives a page refresh.

## If your screen differs

- **The note is missing:** clear filters, select DOCS again, and open **Notes**. If it is still absent, ask your helper to check the demo setup.
- **Saved. does not appear:** keep a copy of your feedback before refreshing. Check that the demo server is still running, then follow [Troubleshooting](../how-to/troubleshooting.md).
- **The draft has already been edited:** a previous walkthrough may have changed it. You can use the existing text or prepare a fresh demo.
- **You need to edit a task's description:** ask your helper or agent. The current task detail page displays descriptions but does not edit them.

For more on status and evidence, read [Concepts](../explanation/concepts.md).
