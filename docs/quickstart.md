# QuickStart: see a project clearly

**Status:** Draft; browser steps checked on 2026-11-28 against checkout `5dcb167`. A first-time reader still needs to try these steps before publication. Time estimates are not yet measured with a new reader.

In about five minutes, you will find a project's intended result, see the work behind it, and open one task to understand its current state. You do not need to write code.

Onigiri keeps a plan and its progress in one place on your computer. You can inspect that work in a browser while an agent updates it through commands.

## Before you begin

Use the fictional **Community workshop** demo. Ask the person or agent helping you to follow [Prepare the documentation demo](how-to/prepare-demo.md), then open [the demo](http://127.0.0.1:8876/) on the same computer. The demo server must stay running while you use it.

You can copy this request to your helper:

> Prepare the isolated Community workshop documentation demo using docs/how-to/prepare-demo.md. Start it on port 8876 and tell me when I can open it. Keep it separate from my real projects.

The current version needs command-line setup. Once the demo is open, the steps below use the browser.

## 1. Focus on one project

On the **Today** page, open **Your view** in the sidebar, then select **Community workshop**, whose short key is **DOCS**. If another project is selected, click it to deselect it. If the controls are hidden, click **Show filters** first.

**You should see:** DOCS selected in the filter area. Other projects should no longer appear in the view. These selections follow you as you move between pages.

Today separates **Continue**, **Needs your attention**, and **Waiting on something**.
The demo's invitation appears under Continue; its handoff appears under attention.
Open an attention title to see the item or note behind it. “Working” is a recorded
status, not an indication that an agent is currently running. **Project health &
counts** expands the detailed rollups.

## 2. See how the work fits together

Click **Projects** in the navigation, then **Expand all**. You can also expand each row individually.

The demo has four levels:

| Onigiri calls it | In this demo | What it tells you |
| --- | --- | --- |
| Project | Community workshop | The whole effort |
| Epic | First workshop | A larger part of that effort |
| Story | Guests can find the time and place | A result someone can review |
| Task | Confirm venue | One step toward the result |

**You should see:** three tasks under the story, including **Draft invitation** and **Review: approve the invitation**.

## 3. Read the intended result

Click **Guests can find the time and place** (DOCS-2). Read the text beginning **Done when:**. It explains what needs to be true before this result is complete.

Under **Children**, click **Draft invitation** (DOCS-4). Read its description and the **Context** and **History** sections.

**You should see:** the task is `working`. Its history includes changes attributed to `agent:demo`, a fictional agent used for this example. An agent's update is something you can inspect; it is not automatically your approval.

## 4. Find the same work on the board

Click **Board**, then **Group by epic**. Find the **First workshop** lane.

**You should see:** **Draft invitation** in `working`, with the other two tasks in `backlog`. Each card includes a link to its parent story. You have reached the first useful result: you can see both the intended outcome and the work still open beneath it.

## Keep going

- [Find your next step](tutorials/find-your-next-step.md): choose a task and record that you have started.
- [Review work from an agent](tutorials/review-agent-work.md): inspect an update and leave useful feedback.
- [Understand the terms](explanation/concepts.md): a short explanation of projects, stories, status, and evidence.

If the page does not open or the demo looks different, use [Troubleshooting](how-to/troubleshooting.md). Refresh the page after an agent changes the plan; it does not update automatically.
