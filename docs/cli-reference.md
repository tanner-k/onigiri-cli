# Onigiri CLI reference

The full command reference. For an overview, see the [README](../README.md).

## Install

    uv sync

For the Mac desktop app, local DMG builds, and the bundled CLI, see
[Onigiri for Mac](desktop.md). The CLI and `oni serve` remain available
independently and share the same SQLite store with the desktop app.

For automatic project context at the start of local Claude Code and Codex
sessions, see [session hooks](session-hooks.md).

## Use

    oni add --kind project --title "My project" --slug PROJ
    oni add --kind epic  --title "v1.0" --parent PROJ
    oni add --kind story --title "Login" --parent PROJ-1
    oni add --kind task  --title "Write the test" --parent PROJ-2
    oni tree PROJ
    oni next --json
    oni context PROJ-3 --json

Data lives in `~/.local/share/onigiri/onigiri.db`. Override with `ONIGIRI_HOME`.

`--json` output is compact (one line). List commands (`ls`, `tree`,
`show --children`, `brief`, `digest`, `context` ancestors) return summaries:
`key`, `kind`, `status`, `title`, `revision`, `path`, `due`, `test_status`,
`claim_owner`, and `next`, the body's last `Next:` line. Read a full body with
`oni show KEY`.

## Hierarchy

project → epic (a release) → story (a feature) → task (a unit of work), plus
notes, goals, and links between any of them.

## Status

Core (schema + CLI), the test gate, the routines, and the web UI with charts.

## Routines

    oni brief                  # what is due, moving, and red
    oni digest                 # what closed today, and what needs a look
    oni export --ics           # write the calendar file
    oni serve-ics              # serve it on 127.0.0.1 for Calendar.app
    oni export --md            # markdown projection of the whole store; owns
                                # its destination and prunes .md files there —
                                # see docs/routines.md before pointing it at an
                                # existing directory
    oni install-agents         # launchd plists for all of the above

Both `brief` and `digest` are read-only by default; add `--publish` to save a
note, then `--push` to notify. See
[docs/routines.md](routines.md) for the ntfy topic, the calendar
subscription, and why Google Calendar is not the supported path.

## The test gate

A task is done when its test is green.

    oni repo add ~/code/auth                       # register a repo
    oni add --kind task --title "Log in" \
            --parent PROJ-2 \
            --repo ~/code/auth \
            --test tests/test_auth.py::test_login  # dry-run checks the target exists
    oni show PROJ-4 --json                         # read its current revision
    oni test PROJ-4 --expected-revision 2          # runs it; exit 0 green, 1 red
    oni set PROJ-4 --status done --expected-revision 3
    oni sync-ci PROJ                               # or learn the result from CI

`--expected-revision` must be the revision `oni show`/`oni context` just
returned; a stale number is rejected as a conflict, not silently applied. If
the item is claimed (see below), `set` and `test` also need that claim's
`--session` and `--claim-token`.

`oni test` records a verdict, not just an exit code: exit 0/1 map to
green/red, while a usage or configuration error (bad target, missing
`.onigiri.toml`, timeout) is neither and is reported separately — see
[docs/testing.md](testing.md) for the report-derived rules. `set
--status done` then requires completion evidence matching that verdict; a
task cannot go done on a red or missing check.

Overriding is possible and recorded:

    oni set PROJ-4 --status done --expected-revision 3 --force --reason "flaky runner, verified by hand"

`--force --reason` remains the only documented way past the gate, and it is
always recorded on the event, never silent.

The command comes from the repo's git-tracked `.onigiri.toml`; the target comes
from the database. See [docs/testing.md](testing.md) for the contract a
managed repo has to satisfy.

### Claim, resume, and hand off

Concurrent agents coordinate with a lease, not a status flag:

    oni claim PROJ-4 --session agent-a --expected-revision 3            # returns claim_token
    oni set PROJ-4 --status working --expected-revision 4 \
            --session agent-a --claim-token <token>                     # mutate while claimed
    oni renew PROJ-4 --session agent-a --claim-token <token> \
            --expected-revision 5                                       # extend before it expires
    oni release PROJ-4 --session agent-a --claim-token <token> \
            --expected-revision 6                                       # done for now
    oni set PROJ-4 --append "<line>" --release --expected-revision 6 \
            --session agent-a --claim-token <token>                     # or add a line and release in one

`claim`, `renew`, `release`, `set`, `mv`, and `test` all require
`--expected-revision`; a second claim against an active lease is rejected
until it expires or `--takeover` is used. `set --append` adds its text after a
blank line (not with `--body`). Hand off through the body: keep its one
`State:` and one `Next:` line current, rewritten in place (format in
[CLAUDE.md](../CLAUDE.md#for-agents)). To resume after a restart or handoff,
read the item and its bounded packet instead of guessing:

    oni show PROJ-4                # item line, revision/claim/test line, then the body
    oni context PROJ-4 --json      # task, criteria_and_context, incoming_blockers,
                                    # activity, source_evidence, ancestors, references
    oni show PROJ-4 --json         # full record: current revision and any active claim
    oni history PROJ-4 --json      # complete event history, for conflict recovery

Read `criteria_and_context` and `incoming_blockers` before writing anything —
a fresh session that guessed at missing fields instead of reading the packet
sections produced a wrong first-pass read in practice; see the trial counts in
[docs/reports/2026-09-20-oni-32-acceptance-pilot.md](reports/2026-09-20-oni-32-acceptance-pilot.md).
On a revision conflict, re-read `oni show`/`oni context` for the current
revision and claim state before retrying.

To review and complete: check `oni exceptions <key> --json` and
`oni rollup <key> --json` for outstanding work before closing, and treat a
linked note carrying the `review-needed` label as an unacknowledged handoff
until it is addressed. See [docs/routines.md](routines.md#release-activation-after-developer-review)
for the operator workflow around a candidate branch, and the "Exceptions and
progress" section below for what `exceptions`/`rollup` cover.

## Diagnostics and backup

    oni doctor --json                     # read-only: invocation, store, repos
    oni backup /path/to/new-archive.db --json

`doctor` reports which `oni` executable is running, the store's path and
schema version, and repository status — it never creates or migrates a
store, only reads what is there. `backup` requires a destination that does
not already exist (an existing path is refused, not overwritten); it copies
the store and reports validated counts — keys, links, evidence records, and
events — so a restored copy can be checked before anyone trusts it.

## Goals

    oni goal new --title "Improve reliability"
    oni goal set improve-reliability --status met

Goals are outcomes that project work can advance. View them at `/goals` and
edit an individual outcome at `/goals/{slug}` in the web UI.

## Notes

    oni note new --title "Release decision" --body "Ship it" --kind decision
    oni note ls                         # 20 metadata rows, most recently updated first
    oni note ls --limit 50              # choose 1–200 metadata rows
    oni note show release-decision      # complete body, kind, and timestamps

## Decision memory

    oni memory record --project AUTH --kind decision --title "..." [--applies-to KEY] --excerpt "<their words>" --session <id>
    oni memory propose --project AUTH --kind lesson --title "..." [--applies-to KEY] --source item:AUTH-3 --excerpt "<verbatim>"
    oni memory accept SLUG --expected-revision 1      # proposed -> current
    oni memory reject SLUG --expected-revision 1      # proposed or current -> rejected
    oni memory replace SLUG --expected-revision 2 --title "..." --excerpt "<their words>" --session <id>
    oni memory ls --project AUTH --state pending      # live | pending | proposed | current | rejected | superseded
    oni memory show SLUG                              # statement, evidence, source, rationale
    oni memory import                                 # propose existing decision, constraint, and lesson notes

A memory is metadata over one note: the title is the statement, the body the
rationale, the note kind (`decision`, `constraint`, `lesson`) the type. With
`--applies-to KEY` it applies to that item and its descendants; by default it
applies to the whole project.

Trust rule: `record` only what the developer said or approved in chat, with
their words and the session; anything an agent inferred is a `propose`, which
waits for a human to `accept` it. `accept`, `reject`, and `replace` take
`--expected-revision`, and replacing is atomic. A current memory's note cannot be
edited; `replace` it. Editing a proposed memory's note bumps its revision, so a
reviewer who read the old text must re-read before `accept`.

A memory is *live* while it is current and its source still contains the
excerpt; it goes *pending* when it is proposed, or when that source changes.
`context` shows only live memories. `recall`'s matches include only live memory
notes (a proposed, stale, rejected, or superseded one is not live), and it prints
current/pending counts. The pending count also appears in `exceptions`
(`pending_memories`), `brief`, and the dashboard.

## Recall

    oni recall "session expiry" --project AUTH --json   # find work
    oni recall --project AUTH                            # recent work only
    oni recall "session expiry" --project AUTH --limit 20

`recall` orients you in one project: the epics, stories, and project-linked
notes that match the topic, plus the most recently updated epics and stories
(dropped ones excluded). Tasks are never listed: read a known key with
`oni show KEY`, or browse with `oni tree`. It is bounded:
at most 8 matches (`--limit` 1–50) and 5 recent rows, and at most 6,000
characters of titles and snippets, dropping recent rows before matches. When a
ceiling cuts the answer, `hits_truncated` / `recent_truncated` say so and
`more` (or a `More:` line) holds the command that shows the rest. A
`Memory: N current, M pending` line (JSON: `live_memories` / `pending_memories`)
counts the project's live and pending decision memories.

    oni recall --expand AUTH-3 --json                    # one hop from a hit

`--expand KEY` takes an epic, story, or note and lists what touches it: child
items, plus linked items and notes with their predicate, up to 20 rows and
4,000 characters. It goes one hop only; expand again to go further. It takes no
query and no `--project`.

Each recall and expand call is logged (query, project, returned keys, output
size) to the local `recall_log` table for later evaluation, and never to the
event history.

## Evaluating recall

    oni backup snap.db                                    # freeze the store
    oni eval candidates --project AUTH                    # what was asked of recall
    oni eval run questions.toml --snapshot snap.db        # score A, D, and recall

Questions are a TOML file, one `[[question]]` per question; see
`docs/eval/questions.example.toml` for the keys. Only the developer writes them.
Every `expect`, `latest` and `decision` label must be in the question's project,
and a `decision` must be a current memory. `latest` may be a task: `recall` lists
none, so it reaches one by expansion. An optional `source` says where a label came
from and is shown beside a miss.

`eval candidates` lists the queries logged by `oni recall` calls, from humans and
agents alike, grouped by project and query (whitespace collapsed, case kept),
most asked first, each with what its latest call returned (`--project`,
`--limit` 1–200). It reads the live store and never modifies the store, and a
missing store or empty log prints `No logged recall queries.` Use it to start
from real questions.

`eval run` answers every question three ways on a throwaway copy of the
snapshot, which is never written: A (`search`, then `next` and `context`), D
(the whole `tree` plus the project's notes, the ceiling), and `recall`, which
also runs `oni memory ls` when it reports live memories and then up to 5
`--expand` calls, until an expected record (and the `latest` one, if labeled)
shows. It scores hit@5 (on the rows before any `--expand`), unrelated-row rate,
output size, expansions, and decision currency, then writes
`docs/reports/<date>-recall-eval.md` (`--report` to choose; both paths are
relative to the working directory, and an existing file is refused before the
run starts). The report names the questions file and the snapshot's path and
sha256, explains each method, and lists every miss with its cause (rank found at,
or never returned).

The report grades nothing: the pass bar is ONI-54's, and the outcome is
recorded as a decision memory from the developer's own words, never by the
harness.

## Task context

    oni context AUTH-3 --json           # bounded task, handoff, blockers, and activity

`context` is read-only. It keeps task and note text bounded and includes the
existing `oni show` or `oni note show` command wherever full text is needed.

## Exceptions and progress

    oni exceptions AUTH --json
    oni exceptions AUTH --stale-after-days 14 --limit 50 --json
    oni rollup AUTH --json

`exceptions` is a bounded, read-only follow-up list for one subtree: expired
claims, stale working or waiting activity, unresolved `blocks` links, red
checks, non-passing completion evidence, and handoffs whose directly linked
note has the `review-needed` label. It reports `observed_at` and `stale_before`;
the default stale threshold is seven days. External blockers remain compact
references. `rollup` counts every leaf task in the subtree once, without the
exception-list limit, and reports completion separately from current evidence
states. A blocker is unresolved until its source item is `done`.

## Web UI

    oni serve                  # http://127.0.0.1:8766/ — summary, table, board,
                                # item, notes, charts
    oni label AUTH-3 +bug -wip # attach or remove labels

Link and label record references can be explicit: `item:KEY`, `note:slug`, or
`goal:slug` (goals do not take labels). Bare references remain accepted only
when exactly one record type matches; use typed syntax when slugs overlap.

Server-rendered, no frontend build step, loopback only. The standalone server
checks Host and write-request Origin headers and accepts mutations as JSON.
The desktop app adds its own per-launch session. The board and editors retain
the CLI's revision, claim, and completion checks. See [docs/web.md](web.md).
