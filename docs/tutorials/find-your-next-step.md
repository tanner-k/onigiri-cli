# Find your next step

**Status:** Draft; browser steps checked on 2026-11-28 against checkout `5dcb167`, pending first-time-reader validation. Time estimate not yet measured with a new reader.

You are helping organize a community workshop. Someone has started the invitation, but the venue still needs confirmation. In this walkthrough you will find that task, understand why it matters, and record that you have started it.

Allow about ten minutes. Complete the [QuickStart](../quickstart.md) first and keep the [Community workshop demo](http://127.0.0.1:8876/) open.

## 1. Start with the result

Open **Your view** and select **Community workshop (DOCS)**. Click **Projects** and expand **First workshop**, then **Guests can find the time and place**.

Click the story's key, **DOCS-2**, and read its **Done when:** text. The invitation needs a confirmed time and venue, and a person's review. A draft alone does not satisfy that result.

**Check:** You can explain in one sentence what guests should be able to learn from the finished invitation.

## 2. Find the open steps

Click **Table**. In its filter fields, enter:

| Field | Enter |
| --- | --- |
| Kind | `task` |
| Status | `backlog` |
| Within | `DOCS-2` |

Click **Filter**.

**You should see:** **Confirm venue** and **Review: approve the invitation**. **Draft invitation** is already `working`, so it is outside this selection.

Click **Confirm venue** (DOCS-3) and read its description. This is the step you will start. In real work, you would contact the venue; here, you will only practice recording progress.

## 3. Record that you have started

Click **Board**, then **Group by epic**. In the **First workshop** lane, find **Confirm venue**. Drag that task card from `backlog` to `working`.

**You should see:** the task in `working`. Refresh the page to check that the move was saved.

`working` means someone has started. It does not mean the venue is confirmed. Leave the task in `working` for this exercise.

If you cannot drag the card, you can finish the reading steps without changing it. Ask your helper to record the start for you; the current board has no separate keyboard control for changing a task's status.

## 4. Check what changed

Click **Confirm venue** (DOCS-3) to open the task and scroll to **History**. Find the status change from `backlog` to `working`.

**You should see:** `human` in the **Actor** column for your browser change. The history helps you distinguish an update you made from one made by an agent.

You have now connected one next step to the result it serves and recorded its progress. The demo venue remains unconfirmed.

## If your screen differs

- **The task is missing:** use **Clear filters**, select DOCS again, then repeat the navigation. Clear filters also clears the selected project.
- **The task is already working:** a previous demo run may have moved it. Read its History or prepare a fresh demo.
- **The card moves back:** refresh and inspect its current state. Another actor may have changed or claimed it. Ask your helper to inspect the task before retrying.
- **Done refuses the move:** this demo task has no completion evidence. Starting it is the goal of this exercise; do not mark it complete.

See [Troubleshooting](../how-to/troubleshooting.md) for setup issues and [Concepts](../explanation/concepts.md) for the status meanings. Continue with [Review work from an agent](review-agent-work.md).
