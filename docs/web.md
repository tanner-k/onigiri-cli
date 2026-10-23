# Web UI

    oni serve                   # http://127.0.0.1:8766/
    oni serve --port 8767       # a different port

`oni serve-ics` (port 8765, `docs/routines.md`) is a separate server — the
calendar feed. Both may run at once; they share the database, not a process.

## The views

| View | Route | What it is |
|---|---|---|
| Summary | `/` | Project rollups, red and due work, and a compact list of active goals. |
| Table | `/table` | Filterable grid over project items only — the primary surface. |
| Board | `/board` | Kanban of project items by status. Drag a card to change status. |
| Hierarchy | `/hierarchy` | Expandable project → epic → story → task tree. |
| Item | `/item/{key}` | One item: body, children, labels, test status, event history. |
| Notes | `/notes`, `/notes/{slug}` | List notes, then edit one in a textarea with a live preview. |
| Goals | `/goals`, `/goals/{slug}` | List and edit outcome goals, with status, measure, target, accountability, cadence, links, and history. |
| Charts | `/charts` | Every configured chart, each running its own SQL over the database. |

Projects are listed as clickable buttons across the top of Summary, Table,
Board, and the other views. Click a project to select it, click more to view
several together, and click a selected project to remove it. With none selected,
all projects are visible. **Clear filters** resets the current view, including
project, search, subtree, and history filters.

**Hide filters** collapses this area to a compact line that still shows the
selected project keys. **Show filters** expands it again. The browser remembers
this preference across views and reloads; hiding the controls keeps selections
active.

The **Hierarchy** view groups every visible item under its actual parent.
Projects start expanded; expand epics and stories to reveal their children, or
use **Expand all** and **Collapse all**. Each row shows its kind, key, title,
and status; item keys link to the existing detail pages. Branch counts include
only visible direct children. Project selections and the seven-day history
filter apply here too, while empty parents stay visible. Individual branches
work without JavaScript. The complete tree is loaded so large projects are
not truncated by the list views' row limits.

Selections stay in the URL (`?project=ONI&project=OTHER`) and follow navigation,
forms, search, and sorting. Tabs can therefore keep independent selections,
and existing single-project bookmarks still work. Project membership follows
the current hierarchy, including work moved from another project. Notes and
goals appear when directly linked to any selected project or one of its items;
unlinked records remain in the unfiltered view. Changing projects clears the
previous `under` subtree. On detail pages, changing filters opens the list (or
Summary for an item). Without JavaScript, use the Apply buttons.

By default, tasks marked **done** or **dropped** more than seven days ago are
hidden from lists, search, summary counts and exceptions, child/goal task lists,
and built-in charts. Tasks closed exactly seven days ago or more recently stay
visible, as does unfinished work of any age. The clock starts at completion
(`done_at`) or the latest dropped status event; a later edit does not make a
closed task reappear. Legacy records without a closure timestamp use
`updated_at`. Projects, epics, and stories are not aged out.

Check **Show older completed and dropped tasks** (`show_closed=1`) to include
history. This setting also follows navigation and filters. Direct task links
and their event history remain accessible. These are display filters: no rows
are deleted, and CLI queries retain their existing full-history behavior.

Built-in charts filter source rows before aggregation. Custom charts, including
overrides of built-in examples, are available when all projects and older
completed tasks are shown, because their arbitrary SQL cannot guarantee these
filters.

The Summary includes the active-goal count and up to five recently updated
active goals, each linking to its detail page. Table and Board are item-only:
notes and goals never appear in either view.

`/goals` accepts an optional `status` query parameter and lists goals most
recently updated first. `/goals/{slug}` edits the goal fields and shows work
connected by an `advances` link plus goal-specific event history. The JSON
editor is `POST /api/goals/{slug}`; unknown slugs return `404` and invalid
payloads return `422`.

`/table` takes `status`, `kind`, `label`, `test`, `under`, `q`, and `sort` as
query parameters. With `q` set, results come from full-text search and the
other filters narrow that; without it, they compose directly onto
`query.list_items`. `under=KEY` scopes to an epic's or story's subtree.
`sort` clicks a column header and re-requests — there is no client-side
table library.

`/board` takes `under=KEY` to scope the board to one epic or story.
**Group by epic** (`group=epic`) gives each epic a collapsible lane with status
columns containing its tasks. Cards link to their parent story; lane headers
show the project, epic, and visible task count. Collapsed lanes are remembered
in this browser. **Flat board** returns to the original mixed-item columns.
Project, history, and subtree filters apply to both modes. Clear filters keeps
the selected layout. Grouped mode includes all matching tasks without a row cap.
Dragging changes status/order within an epic; it never changes parentage or
moves a card to another epic. Empty epics remain visible with an empty state.

## Security model

The standalone `oni serve` mode has no account login. It is a single-user tool
for a trusted machine, with explicit browser-request protections:

- The server binds only to loopback. Host headers must name a loopback host;
  requests using another host receive `421`, protecting against DNS rebinding.
- Every mutation must declare JSON (`application/json` or an `application/*+json`
  type). Other content types receive `415` before a route runs.
- A supplied Origin must match the server's own origin, including its port.
  Cross-origin and `null` origins receive `403`. No permissive CORS is enabled.
- Standalone machine clients may omit Origin when sending JSON. This preserves
  local scripts; missing Origin is not authentication. Other local processes
  can still use the standalone server.

The desktop app adds a per-launch session to every route and asset. Its native
window exchanges a one-use bootstrap nonce for an HttpOnly, SameSite=Strict
cookie, then redirects to a clean URL. Desktop writes also require Origin.
The private server does not log request URLs and cannot be used as the ordinary
browser server. Start `oni serve` separately for browser or script access.

Desktop document navigation stays inside its private origin; clicked HTTPS
links open in the system browser. A desktop-only Content Security Policy also
blocks other-origin image, stylesheet, font, and fetch requests, including from
the sandboxed note preview. Local assets, inline preview styles, data images,
and Vega chart evaluation remain allowed. Standalone `oni serve` does not apply
this desktop resource policy.

Each request checks store schema compatibility. If another installation changes
the schema while a server is running, requests receive `503` and an explanation
instead of using incompatible SQL. Restart with a compatible Onigiri version.

## Create and edit work

**New item** opens the shared project/epic/story/task editor. **Add child** on an
item preselects the valid next kind and parent. **Edit item** changes title, body,
status, priority, and due date. The JSON endpoints are `POST /api/items` and
`POST /api/items/{key}`; unknown fields are rejected. Updates require the current
revision and retain claim and completion checks from the CLI. Error responses
leave the form draft intact. Creation is disabled while a submission is in
flight, and an uncertain response is never retried automatically.

## The board cannot force a task to Done

Dragging a task with a red or missing test into the Done column does not
work. The server refuses the move with `409` — the same `DoneGateError` `oni
set --status done` refuses on — and the card animates back to where it
started, with the reason in a toast.

There is deliberately no override in the browser. An override is meant to be
a rare, deliberate, recorded act — not a drag gesture you might make by
habit. To force it:

    oni set AUTH-3 --status done --force --reason "flaky runner, verified by hand"

That records the override as an event, with the reason attached, same as
every other write. The digest surfaces forced overrides so they stay visible.

## Labels

    oni label AUTH-3 +bug -wip        # attach bug, remove wip
    oni --json label AUTH-3 +bug      # --json before the subcommand

Global flags (`--json`, `--actor`) must come **before** `label` on the
command line. Everything after `label` is read as a `+name` or `-name`
change, so `oni label AUTH-3 --json` is rejected with an error naming the
fix, not silently ignored.

A label is created on first attach — there is no separate `oni label create`.
Names are lowercased and whitespace-collapsed, so `Bug` and `bug` are the
same label. Filter by label anywhere `oni ls`, `/table`, or `/notes` takes a
`--label`/`label=` parameter.

## Writing a chart

A chart is a TOML file in `~/.config/onigiri/charts/`. Onigiri ships three
examples inside the package (cycle time by actor, throughput per week, time
in red); a file in your own directory with the same name replaces the
shipped one, a new name adds one alongside it.

```toml
# ~/.config/onigiri/charts/red_by_project.toml
title = "Time in red, by project"
mark  = "bar"
sql   = """
SELECT SUBSTR(path, 1, INSTR(path || '/', '/') - 1) AS project,
       COUNT(*) AS red_count
FROM   item
WHERE  test_status = 'red'
GROUP  BY project
"""

[encoding.x]
field = "project"
type  = "nominal"

[encoding.y]
field = "red_count"
type  = "quantitative"
```

`[encoding.*]` is close to a pass-through onto Vega-Lite's own spec — what
you write under `[encoding.x]` lands as `encoding.x` in the rendered spec —
so anything Vega-Lite's `encoding` object can express (including a
`transform` block for reshaping) is already available with no code change.
`mark` must be one of the marks Onigiri allows (`bar`, `line`, `point`,
`circle`, `square`, `tick`, `area`, `boxplot`, `rule`, `arc` — see
`charts.MARKS`), and every field named in `encoding` must be a column your
`sql` actually returns; both are checked before the chart renders, with an
error naming the file.

**The SQL runs on a read-only connection**, which is not, by itself, the
whole guard. `mode=ro` stops `INSERT`/`UPDATE`/`DELETE` — SQLite raises
`OperationalError: attempt to write a readonly database` — but it does not
stop `ATTACH DATABASE '/path' AS x`, which opens a second, ordinarily
writable file, or `PRAGMA writable_schema=ON`. Because of that, the
connection also gets a `sqlite3` authorizer that allows only `SELECT`,
column reads, and function calls, and denies every other action outright —
an allowlist, so a SQLite action nobody here has heard of fails closed
instead of being quietly admitted.

A chart's `sql` is user-authored — it lives in a file you can edit — and it
is trusted to that extent, and no further: it runs against your real
database, so keep it to `SELECT`.
