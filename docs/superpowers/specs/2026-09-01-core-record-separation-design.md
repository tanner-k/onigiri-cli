# Core Record Separation and Goals UI Design

**Status:** Approved in conversation on 2026-09-01.

## Purpose

Onigiri will track exactly three user-facing record families:

1. project work in the fixed `project -> epic -> story -> task` hierarchy;
2. standalone notes; and
3. goals that project work can advance.

The core will no longer contain an inbox or triage state. Voice parsing and
classification belong to the separate `onigiri-voice` project, which must
produce a valid parented task, a note, or a goal before writing to Onigiri.

## Core boundaries

`item`, `note`, and `goal` are the only top-level record families exposed in
the product UI. `repo`, `link`, `label`, and `event` remain supporting data:
they provide execution context, relationships, taxonomy, and history, but do
not become peer navigation destinations.

The `item` hierarchy remains unchanged in shape:

```text
project -> epic -> story -> task
```

Every task must have a story parent. Parentless tasks are no longer valid.
Notes and goals remain flat and standalone; neither has a triage state.

## Data model

### Item

Remove the trigger clauses that permit `kind='task'` with `parent_id IS NULL`.
The database trigger remains the final authority, and service and CLI errors
should explain that a task requires a story parent before SQLite rejects the
write.

### Note

Remove `triaged_at`. A note is complete as a note when it is created. Loose
ideas belong here rather than in an inbox-shaped task.

### Goal

Remove `triaged_at` and add two nullable text columns:

- `accountability`: who or what provides accountability and how;
- `checkin_cadence`: the intended schedule, such as `weekly`.

These are real stored fields, not class-only placeholders. They are added to
the frozen `Goal` row dataclass, goal creation and update services, CLI JSON,
and the web edit model. Dated check-in records are deliberately deferred; when
implemented, they will be a separate history table keyed to a goal rather than
an array or serialized value on the goal row.

Whitespace-only accountability and cadence values normalize to `NULL`. The web
form clears either field by submitting an empty value, and `oni goal set` uses
the same rule, so nullable fields can be removed after they are first set.

### Event identity

Goal history needs a distinct event address. The current `event.note_slug`
column also stores goal slugs, even though note and goal slugs are unique only
within their own tables. Add nullable `goal_slug` and require exactly one of
`item_key`, `note_slug`, or `goal_slug` with a database `CHECK` and in
`events.record`. New goal events use `goal_slug`; new note events continue using
`note_slug`.

This is supporting identity data, not a fourth user-facing record type. It is
necessary so `/goals/{slug}` can show correct history when a note and goal have
the same slug.

## Migration

Introduce one versioned, transactional migration from the legacy schema to the
new core schema. `PRAGMA user_version` records completion so the destructive
step cannot repeat.

The migration will:

1. append a `deleted` event for each parentless task with actor
   `agent:onigiri-migration`;
2. delete every parentless task, including the current `INBOX-*` test records;
3. remove `triaged_at` from `note` and `goal`;
4. add `goal.accountability` and `goal.checkin_cadence`;
5. rebuild `event` with `goal_slug` and the one-address `CHECK`;
6. recreate the item hierarchy triggers without the parentless-task exception;
7. set the new schema version and commit all steps together.

Existing notes, goals, linked project work, labels, repos, and event history are
preserved. Legacy event migration follows an exact rule: when a slug exists only
as a goal, move every matching event to `goal_slug`; when it exists as both a
note and goal, move `created/new='goal'` and goal-only fields (`measure`,
`target`, `status`, `accountability`, `checkin_cadence`) while leaving ambiguous
`title` and `body` events on `note_slug`. The migration must not guess. All
future events are unambiguous.

Keys from deleted inbox tasks remain retired because their event rows survive;
immutable keys are never reused.

## CLI and service changes

- Remove `oni triage` and `query.unfiled`.
- Remove `triaged_at`, `TRIAGE_TABLES`, and `docs.mark_triaged`.
- Require `--parent` when `oni add --kind task` is used.
- Extend `oni goal new` with `--accountability` and `--checkin-cadence`.
- Add `oni goal set SLUG` for title, body, measure, target, status,
  accountability, and check-in cadence updates.
- Keep `oni search` scoped to items and notes for now. Goals have their own
  status-filtered page; cross-type search is not required by this change.
- Remove the frozen core voice modules (`capture.py`, `segment.py`, and
  `transcribe.py`), `oni capture`, voice configuration, and their core tests and
  documentation. Point users to the separate `onigiri-voice` project.
- Remove unfiled output from briefs and digests.

All mutations continue to accept and record an actor. Existing commands retain
their JSON output contract.

## Web information architecture

The primary navigation becomes:

```text
Summary | Table | Board | Notes | Goals | Charts
```

### Summary

Remove the Unfiled section and all unfiled queries. Keep project rollups, red
tests, due work, and in-progress work.

Add a compact Active Goals section containing:

- the total active-goal count;
- up to five active goals, most recently updated first; and
- a `View all goals` link.

Each listed goal links to its goal detail route.

### Table and Board

These remain item-only views over the complete project hierarchy. They show
projects, epics, stories, and tasks, and never notes or goals. Existing filters,
sorting, board moves, and the done gate remain unchanged.

### Notes

Notes retain `/notes` and `/notes/{slug}`. They remain independent from goals
and project work. Removing triage does not remove note kinds, labels, editing,
full-text search, or typed links.

### Goals

Add `/goals` and `/goals/{slug}`.

`/goals` lists goals most recently updated first and accepts an optional
`status` filter. Each row shows title, status, measure, target, accountability,
and check-in cadence when present.

`/goals/{slug}` shows and edits:

- title and body;
- status;
- measure and target;
- accountability and check-in cadence;
- project work connected by an `advances` link; and
- goal-specific event history.

The JSON edit endpoint uses a Pydantic model with `extra='forbid'` and a closed
goal-status vocabulary. Unknown goal slugs return 404. Invalid payloads return
422 with field-specific validation details.

## Data flow

Human and agent writes enter through the CLI or the local JSON API, call the
existing service modules, and write the row plus its event in one transaction.
Views read through query/service functions; route handlers do not add raw SQL.

The separate voice project performs transcription, parsing, corroboration, and
parent resolution before calling core services. Core never stores a partially
classified capture.

## Accessibility and responsive behavior

The new Goals navigation and forms follow the existing server-rendered HTML and
CSS architecture; no frontend framework or dependency is added. Inputs receive
visible labels rather than placeholder-only labels. Links use theme colors that
meet WCAG AA contrast in dark mode. Goals lists and forms must fit at 375px
without horizontal page scrolling, and keyboard focus remains visible.

The previously observed default-blue links and narrow board overflow are real
UI defects, but only the shared link color needed by the new Goals surfaces is
in scope here. A broader responsive board redesign is a separate change.

## Error handling

- Creating a task without a story parent fails before mutation with a clear
  message.
- Unknown item, note, and goal detail routes return 404 rather than 500.
- A note and goal may share a slug; typed label/link/event resolution prevents
  collisions from crossing record families.
- A migration failure rolls back the entire migration and leaves the previous
  database untouched.
- Goal edit validation rejects unknown fields and invalid statuses.

## Verification

Implementation follows test-first development. Automated coverage must prove:

- legacy migration deletes parentless tasks once and preserves other records;
- deleted task keys stay retired and deletion events are present;
- `triaged_at` is absent and the new goal/event fields exist;
- database and service layers reject parentless tasks;
- triage and core capture commands are absent;
- goal create/set round-trip accountability and cadence through JSON;
- Summary has no Unfiled section and shows at most five active goals;
- Table and Board contain items only;
- Notes and Goals have separate list/detail routes;
- goal editing validates input and records goal-addressed events;
- colliding note/goal slugs do not mix labels or history;
- the full test suite remains green.

The web smoke test covers Summary, Table, Board, Notes, Goals, Charts, global
navigation, dark-mode link contrast, and a 375px Goals viewport.

## Deferred work

Dated accountability check-ins, reminders, streaks, progress charts, and
notification scheduling are not implemented now. When needed, they belong in
Onigiri core beside goals and should use an append-only check-in table keyed to
`goal.id`. No extension/plugin framework is introduced.
