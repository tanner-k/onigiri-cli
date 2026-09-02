# Data model

Seven frozen dataclasses in [models.py](../src/onigiri/models.py), one per table in
[schema.sql](../src/onigiri/schema.sql). Each is a literal row image: field names
match column names exactly, and `from_row` reads `cls.__slots__` to build one, so
adding a column means adding a field in the same order.

Nothing here mutates. All timestamps are UTC `YYYY-MM-DDTHH:MM:SS` strings
(`keys.now()`) — SQLite has no date type and lexical sort equals chronological
sort, so comparisons stay plain string comparisons.

## Shape

```
Repo ──< Item ──< Item          repo_id (nullable FK), parent_id (self FK, CASCADE)
         │
Note     │   Goal               standalone, slug-addressed
  └──────┴────┘
       Link                     (src_type, src_id) → (dst_type, dst_id), polymorphic
       Event                    append-only log, addressed by item.key / note.slug

Label ──< item_label >── Item   real FKs, CASCADE both ways
      ──< note_label >── Note
```

Only `item` is hierarchical. Notes and goals are flat. `link` is the only way any
two records of *different* types relate.

Two ways to relate records, and they are not interchangeable. `link` is a typed
edge between two *records*; `label` is set membership shared across many. A goal
takes links but never labels.

---

## Repo

A git checkout that Onigiri may run tests in. Registered with `oni repo add`.

| Field | Type | Meaning |
|---|---|---|
| `id` | `int` | Rowid. Referenced by `Item.repo_id`. |
| `identity` | `str` | **Unique.** The `origin` remote URL, or the absolute path when the repo has no remote. The remote is preferred because it survives the directory being moved or re-cloned; the path is the honest fallback. |
| `path` | `str` | Absolute filesystem path. Refreshed on re-add when a repo moves — `identity` is the stable key, `path` is the current location. |
| `added_at` | `str` | Registration timestamp. |

The per-repo test commands (`test`, `collect`, `lint`, `timeout`) are **not**
here — they live in the repo's own git-tracked `.onigiri.toml`, so they are
reviewed like code and never writable by an agent through the database.

**Relates to:** `Item.repo_id` (nullable, no cascade). An item with no repo can
still hold a `test_target`, but only its syntax was checked — containment needs a
repo root.

---

## Item

The unit of work. All four levels of the hierarchy live in this one table,
separated by `kind`.

| Field | Type | Meaning |
|---|---|---|
| `id` | `int` | Rowid. Internal; not stable-facing. |
| `key` | `str` | **Unique, immutable, never reused.** The public handle: `AUTH`, `AUTH-3`. Projects get the bare slug; everything else gets `<PROJECT>-<n>`. `n` is one past the highest ever issued *including retired keys in the event log* — reissuing would silently reattach old history to a new item. |
| `kind` | `str` | `project` \| `epic` \| `story` \| `task`. Enforced by CHECK plus a hierarchy trigger (below). |
| `parent_id` | `int \| None` | Self-FK, `ON DELETE CASCADE`. NULL only for a project; every other item has the parent required by the hierarchy. |
| `path` | `str` | Materialized `/`-joined key chain from the root: `AUTH/AUTH-2/AUTH-3`. Denormalized — a move rewrites the whole subtree. Subtree queries are `path LIKE ? \|\| '/%'`; depth is the `/` count. |
| `repo_id` | `int \| None` | The repo whose `.onigiri.toml` supplies the test command. Usually attached at the project; targets are written on tasks. |
| `title` | `str` | One line. Indexed in `item_fts`. |
| `body` | `str` | Free text, defaults `''`, never NULL. Indexed in `item_fts`. |
| `type` | `str \| None` | Free-form label (`bug`, `chore`, `spike`). No constraint, no behavior — purely descriptive. Contrast `kind`, which is closed and structural. |
| `status` | `str` | `backlog` \| `working` \| `waiting` \| `done` \| `dropped`. `backlog` and `working` are *actionable*; a `waiting` ancestor makes the whole subtree unactionable in `oni next`. |
| `test_target` | `str \| None` | A test node id, e.g. `tests/test_auth.py::test_login`. **Agent-writable, therefore untrusted.** Validated on every write: character allowlist, no `..` segment, and must resolve inside the repo when one is attached. Passed to the runner as a single standalone argv token, never concatenated. |
| `test_status` | `str` | `none` \| `red` \| `green`. Only `record_test_result` should set this in practice — it is an observation, not an opinion. |
| `test_ran_at` | `str \| None` | When the last run happened. NULL means never run — distinct from `test_status='none'`, which can also mean "no target". |
| `priority` | `int` | Higher wins. Primary sort key in `oni ls` and `oni next`. |
| `position` | `float` | Manual ordering among siblings. A float so an item can be dropped between two neighbours without renumbering. Tie-breaker, well below `priority` and `due`. |
| `due` | `str \| None` | Date or timestamp. Second sort key in `oni next`, nulls last. Feeds the ICS feed and the brief. |
| `created_at` | `str` | Set once at insert. |
| `updated_at` | `str` | Rewritten on every field change, every move, and every test run. |
| `done_at` | `str \| None` | Stamped on the **first** transition into `done` (so reruns are idempotent) and cleared when moving off `done`. Cycle time is `done_at - created_at`. |

### Hierarchy rule

Enforced by triggers on insert and on update of `parent_id`/`kind` — not by
application code, so no writer can route around it:

| kind | valid parent |
|---|---|
| `project` | none (must be NULL) |
| `epic` | a `project` |
| `story` | an `epic` |
| `task` | a `story` |

Every project-work item is filed in the hierarchy when it is created.

### The done gate

`update_item` is the single funnel for status changes. A `task` cannot become
`done` unless `test_status == 'green'` — checked against the value *before* the
call, so a green submitted in the same request as `done` does not count as
evidence. Overriding needs `--force` **and** a non-empty `--reason`, which is
recorded as a `done_forced` event and surfaces in the digest. `project`, `epic`,
and `story` are ungated.

### Relates to

- `parent_id` → `Item.id`, cascading on delete.
- `repo_id` → `Repo.id`.
- `Event.item_key` → `Item.key` (by key, not id — the log outlives the row).
- `Link` rows with `src_type`/`dst_type` of `'item'` reference `Item.id`.
- Mirrored into the `item_fts` FTS5 index (title, body) by trigger.

---

## Note

A document: an idea, a spec, a decision, a captured log. Not work, so no status
and no test.

| Field | Type | Meaning |
|---|---|---|
| `id` | `int` | Rowid. Referenced by `Link` when `type` is `'note'`. |
| `slug` | `str` | **Unique.** ASCII slug of the title, suffixed `-2`, `-3`, … on collision. The public handle, as `key` is for items. |
| `title` | `str` | One line. FTS-indexed. |
| `body` | `str` | Free text, defaults `''`. FTS-indexed. |
| `kind` | `str \| None` | Free-form: `idea`, `spec`, `decision`, `reference`, `log`. Unconstrained by design — notes are a scratch surface. |
| `created_at` / `updated_at` | `str` | As on `Item`. |

`oni brief` and `oni digest` write a note *before* they push a notification, so a
dead ntfy server costs an alert and never a record.

---

## Goal

An outcome that work advances — deliberately not an item, because a goal is not
scheduled, positioned, or tested.

| Field | Type | Meaning |
|---|---|---|
| `id` | `int` | Rowid. Referenced by `Link` when `type` is `'goal'`. |
| `slug` | `str` | **Unique**, same allocation as `Note.slug`. |
| `title` | `str` | The outcome, stated as an outcome. |
| `body` | `str` | Free text, defaults `''`. |
| `measure` | `str \| None` | *How* progress is judged: "p95 latency", "weekly active repos". Prose, not a computed metric — nothing reads it. |
| `target` | `str \| None` | The value that counts as met: "< 200ms". Unrelated to `Item.test_target`; they share a word, nothing else. |
| `status` | `str` | `active` \| `met` \| `missed` \| `abandoned`. A separate vocabulary from item status on purpose — a goal is never "working". |
| `accountability` | `str \| None` | Who or what provides accountability and how. Whitespace-only values normalize to NULL. |
| `checkin_cadence` | `str \| None` | Intended check-in schedule, such as `weekly`. Whitespace-only values normalize to NULL. |
| `created_at` / `updated_at` | `str` | As on `Item`. |

**Relates to:** items, via a `Link` with predicate `advances`. That is the whole
mechanism connecting work to outcomes — there is no `goal_id` on `Item`.

Goals are not FTS-indexed; only `item` and `note` are.

---

## Link

One typed edge between any two of item / note / goal. Everything cross-type goes
through here.

| Field | Type | Meaning |
|---|---|---|
| `id` | `int` | Rowid. |
| `src_type` | `str` | `item` \| `note` \| `goal`. Names the table `src_id` points into. |
| `src_id` | `int` | Rowid in that table. **Not a real FK** — SQLite cannot do polymorphic references — so `AFTER DELETE` triggers on all three tables garbage-collect dangling edges. |
| `dst_type` | `str` | Same vocabulary. |
| `dst_id` | `int` | Same caveat. |
| `predicate` | `str` | Closed vocabulary (below). |
| `created_at` | `str` | Timestamp. |

`UNIQUE (src_type, src_id, dst_type, dst_id, predicate)` — re-linking the same
triple is a no-op, so link creation is idempotent.

| Predicate | Reading |
|---|---|
| `advances` | src moves dst toward being met. The item→goal edge. |
| `blocks` | src must finish before dst can. |
| `relates_to` | Untyped association. The catch-all. |
| `documents` | src explains dst. Usually note→item. |
| `supersedes` | src replaces dst. |
| `duplicates` | src and dst are the same thing. |

The list is closed on purpose: an agent that can invent predicates will, and then
`relates_to`, `related-to` and `refs` all mean one thing while no query finds all
three. Widening it is a migration, not a runtime decision.

Direction is stored but `links_for` reads edges in **both** directions — the
graph is navigable either way, only the wording is directional.

---

## Label

Your taxonomy — flat, user-defined, and shared. Flat on purpose: the
project→epic→story→task ladder already provides structure, and a second tree in
the labels would be two organizing systems competing for one job.

| Field | Type | Meaning |
|---|---|---|
| `id` | `int` | Rowid. Referenced by both join tables. |
| `name` | `str` | **Unique.** Normalized on write: whitespace collapsed, lowercased. `"Deep  Work"` and `"deep work"` are one label, not two. |
| `color` | `str \| None` | Display hint for the web UI. No format is enforced. |

### Attachment

Two join tables, both with real FKs and `ON DELETE CASCADE` in both directions —
so deleting an item drops its attachments, and deleting a label drops it
everywhere it was used.

| Table | Columns | Primary key |
|---|---|---|
| `item_label` | `item_id`, `label_id` | Both, so re-attaching is a no-op |
| `note_label` | `note_id`, `label_id` | Both |

**Only items and notes take labels.** A goal is an outcome reached through
`link`, not a thing you tag — `labels.attach` refuses a goal slug explicitly.

Watch the resolution hazard: slugs are unique only *within* a table, so a note
and a goal can share one. `links.resolve` checks goals before notes, so passing a
bare identifier can return the goal and refuse a perfectly labellable note. Pass
`type_` when you already know it.

An attach or detach writes one event with `field="label"` and `new="+name"` or
`"-name"` — not a field diff, because a label is set membership rather than a
value that changed. Re-attaching writes nothing; nothing changed.

---

## Event

Append-only telemetry. One row per field that actually changed, written in the
same transaction as the change itself, so a row and its event land together or
not at all. Never updated, never deleted.

| Field | Type | Meaning |
|---|---|---|
| `id` | `int` | Rowid. Also the tie-breaker within one timestamp — events in a single transaction share a `ts`. |
| `ts` | `str` | When. Indexed alone and with `item_key`. |
| `item_key` | `str \| None` | The item's **key**, not id. Deliberate: the log survives the row's deletion, and this is what makes key reuse dangerous. |
| `note_slug` | `str \| None` | The note's slug. |
| `goal_slug` | `str \| None` | The goal's slug, kept separate so goal history remains unambiguous when slugs overlap. |
| `field` | `str` | What changed. Either a column name (`status`, `title`, `test_status`, …) or a pseudo-field (below). |
| `old` | `str \| None` | Prior value, stringified. NULL on creation and on pseudo-fields with no prior state. |
| `new` | `str \| None` | New value, stringified. |
| `actor` | `str` | `human` or `agent:<name>`. Pure telemetry — nothing authorizes on it — but it is how human-vs-agent throughput is derived. Always pass `--actor agent:<name>` on agent mutations. |

Exactly one of `item_key` / `note_slug` / `goal_slug` is required. The database
CHECK and `record()` reject rows with zero or multiple addresses.

### Pseudo-fields

Names that are not columns, each carrying something a column could not:

| `field` | `old` | `new` |
|---|---|---|
| `created` | — | the `kind` (or note kind / `goal`) |
| `moved` | old `path` | new `path` |
| `label` | — | `+name` on attach, `-name` on detach |
| `done_forced` | the `test_status` at override | the operator's reason |
| `test_reason` | — | why a verdict did not come from the exit code |
| `test_timeout` | — | `killed after Ns` |

A `test_status` event is written on **every** run, even when the status did not
change — a run is an observation, and time-in-red is derived by counting them.
That is the general rule here: never update a tracking column, append an event
and derive. Cycle time, throughput, time-in-red and attribution all come out of
this table.

---

## Derived tables

`item_fts` and `note_fts` are FTS5 external-content indexes over
`(title, body)`, kept in sync by insert/update/delete triggers. They hold no
truth of their own and are rebuildable — as is every markdown export, ICS feed,
and brief. SQLite is the only source of truth.
