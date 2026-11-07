# Onigiri workspace panes

Status: proposed consolidated design for user review. The choices called out
below are approved; the remaining interaction rules are recommended defaults.
Tracked scope: ONI-141 / ONI-143. Existing implementation: `6fda6b0` on
`codex/embedded-agent-sessions`.

## Decisions from the conversation

- Move the embedded terminal to a toggleable right pane.
- Inspect projects in the right pane; apply the same behavior to epic, story,
  and task details for consistency.
- Use Details and Terminal tabs. The agent continues while Details is visible.
- Edit directly in Details, with an expand option for longer work.
- Carry project colors into tabs and terminals.
- Develop this design before changing the implementation.

The user also suggested left-side filters and drawing on Codex's layout.
The sidebar organization and distinct colors per individual project below
make those ideas concrete for review.

## Layout and visual treatment

| Left sidebar | Center workspace | Right pane |
| --- | --- | --- |
| Search, navigation, projects, filters | Current summary, board, table, hierarchy, or other view | Details / Terminal |

Use the existing light/dark themes, compact rows, subtle separators, neutral
surfaces, and clear selection states. Preserve all current navigation entries.
Group Summary, Board, Table, Hierarchy, and Sessions as work views; Notes, Goals,
and Charts as supporting views. Keep New item as an explicit action.

Move global project and history filters to the sidebar. Preserve multiple
project selection, All projects/Clear filters, and the current seven-day closed
task default. Keep view-specific controls such as table sorting and board
grouping with the center view in this first version.

Give each project row two distinct controls: a labeled checkbox filters the
center workspace; its name opens project Details. Neither action starts an agent.
Search retains the current project filters. Active filters remain visible even
when their section is collapsed.

The sidebar is independently collapsible. A persistent top-right pane button
opens/closes the right pane, exposes its expanded state to assistive technology,
and restores the most recently selected tab. An explicit close button inside
the pane performs the same hide action. Hiding never stops a session.

The right divider supports pointer and keyboard resizing. Remember sidebar
collapse, pane width, open state, and selected tab as local display preferences.
Clamp restored sizes to the current window. When three columns would make the
content unusable, collapse the sidebar; on smaller windows, the right pane
occupies the available content area and closing it reveals the center again.
The terminal does not return to the bottom of the window.

## Selection, navigation, and sessions

Maintain three independent selections: center filters/view, inspected item,
and selected agent session. A project filter does not retarget the agent.
Inspecting an item does not implicitly filter the board.

- Clicking an item link in the board, table, hierarchy, or summary opens Details
  and preserves the center's filters, scroll position, and expanded rows.
- A project name in the sidebar opens that project's Details. If the item is
  outside the center's selected projects, show an Outside current view label.
  Do not clear the item or change filters silently.
- Load Details and generate its child, ancestor, full-page, and session links
  using the inspected item's project scope independently of center filters.
  Opening Project B in a full page therefore explicitly uses B's scope even
  while the center workspace is filtered to Project A.
- Links to children and ancestors update Details. Modified clicks and Open full
  page retain normal links and the existing full-page detail route.
- Represent inspected item selection in the URL so reload and Back/Forward can
  restore it. Pane sizing and other display preferences remain outside the URL.
- Changing a center view retains the selected item and session where available.
  A missing/deleted item shows a clear unavailable state; it never selects a
  different item silently. Existing scoped full-page routes retain their checks.
- Item links must not interfere with board dragging or rejected-move recovery.

The Terminal tab shows the selected session's provider, attachment, and process
status. Selecting a different item only changes Details. Starting a session from
Details uses that explicit attachment and then selects Terminal. Product planning
and Start agent open the existing provider/directory/opening-request form inside
Terminal, scoped to the inspected item. The user confirms Start before a new
process launches; the board stays in place. Existing sessions can be selected
from the Sessions view without spawning copies.

With no inspected item, Details invites the user to select one. With no selected
session, Terminal offers the scoped launch form when an item is selected, or a
link to Sessions otherwise. Missing provider/authentication and launch failures
remain visible, recoverable errors; opening a pane does not automatically retry.

Stop and Resume remain explicit controls. Switching tabs, hiding either panel,
expanding Details, or navigating keeps the owned process alive. Refit the PTY
when the terminal becomes visible or its available size changes. Avoid terminal
polling while hidden and preserve the existing reconnect/output cursor behavior.

## Details, editing, and draft protection

Reuse current item detail content: ancestry, title, kind/status, context and
exceptions, labels, description, children, history, and supported actions.
Long sections can collapse independently. Keep the existing editable fields and
server validation, revision checks, claim restrictions, and completion gates.

Edit switches Details into its form. Save updates the item and affected center
content while preserving view state; Cancel returns to the stored details.
Expand gives Details the center's available space in the same window, retaining
the same form and draft. Collapse returns to the previous split width. The board
state and background agent remain intact throughout.

Maintain one active draft in this version:

| Action | Draft behavior |
| --- | --- |
| Switch Details/Terminal, hide/reopen, resize, expand/collapse | Retain draft without a prompt |
| Select another item, change filters/view, follow a replacing link, Back/Forward | If dirty, offer Save / Discard / Cancel before replacing the editor |
| Save refused or response uncertain | Keep draft and error visible; never retry automatically |
| Background item changes | Keep draft; report revision conflict on save and offer review of latest data |
| Save in progress | Prevent duplicate saves and defer navigation that would replace the editor |

Native window close/hide preserves the draft. Explicit native Quit asks how to
handle an unsaved draft before the existing active-session stop confirmation.
Save must succeed before proceeding. Defer Discard until the final quit is
confirmed: cancelling either step keeps any unsaved draft and the agents alive.
A successful Save remains committed if the later quit confirmation is cancelled.
Refresh or browser-page close uses an unsaved-change warning. Do not promise
recovery after crashes or forced termination; this version does not add
persistent draft storage.

No navigation handler should consume escape sequences or editing shortcuts
intended for the terminal. Focus returns to the opener when a pane is closed;
keyboard users can reach tabs, resize controls, edit actions, and the terminal.

## Project identity colors

Current colors identify hierarchy kind: project blue, epic violet, story amber,
task teal. Keep those meanings on kind badges and existing item surfaces.

Add an automatically assigned project identity accent to workspace controls:
sidebar project marker, Details tab/header, session entries, and Terminal
tab/header. Derive a stable palette assignment from the immutable project key,
so it survives rename, sorting, filtering, and restarting without new user
settings. Colors may repeat; always retain project names/keys.

An epic/story/task session inherits its parent project's accent. If Details
shows one project and Terminal belongs to another, each tab shows its own
project marker/key. Browsing never recolors a running session.

Use a small marker or narrow border, with readable text and neutral backgrounds.
Keep status labels, keyboard focus, and active-tab styling independently legible.
Keep terminal ANSI output, syntax colors, selection, and error colors intact.
Define palette variants for both themes; color is supplementary to labels.

## Implementation boundaries

- Shared layout and sidebar belong in the existing base template/styles.
- Factor reusable item detail/editor content from full-page templates. Reuse the
  current query and save APIs; initialize dynamically loaded forms explicitly.
- A focused pane controller owns item selection, tabs, sizing, focus, and dirty
  navigation. The existing terminal controller retains process transport and
  session lifecycle. Share visibility events rather than duplicating lifecycle.
- Provide a minimal dirty-editor handshake for native Quit and reload. Resolve
  it without blocking WebKit's main thread; reuse the established native quit flow.
- Preserve escaped item content, authenticated desktop session endpoints,
  same-origin mutations, and browser-only restrictions on terminal execution.
- Ordinary `oni serve` gets the sidebar and Details pane; Terminal is available
  only when the authenticated desktop session manager is present.
- Full-page links and no-JavaScript forms remain usable. No frontend framework,
  terminal backend rewrite, custom color settings, or multi-draft system is needed.

## Acceptance examples

1. Filter to two projects; inspect a story on the right without changing the
   board's filters, position, or multi-project selection.
2. Edit its description, switch to Terminal, hide/reopen, and expand/collapse
   Details; the same unsaved text remains.
3. Attempt to inspect another item with a draft. Cancel preserves the draft;
   Save proceeds only after success; Discard leaves stored data untouched.
4. Change the item externally while editing. A rejected save retains the draft
   and explains the revision conflict.
5. Run an agent attached to Project A, then inspect Project B. Details shows B's
   identity; Terminal still shows A's identity and the same live process.
6. Close/reopen the right pane and navigate center views. Reattachment creates
   no duplicate process; terminal sizing follows the visible pane.
7. Cancel Quit with a dirty draft or active session; both remain available.
   Confirmed discard/save followed by Stop and Quit ends owned processes.
8. Verify 1440×900, 900×600, and 600-pixel-wide windows, light/dark themes, keyboard navigation,
   Back/Forward, board drag/drop, URL filters, and browser-only Details behavior.

Review this combined interaction design before producing the implementation
plan or changing application code.
