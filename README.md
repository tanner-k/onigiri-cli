# Onigiri

Local-first planning and tracking, built to be driven by a human and an LLM
agent at the same time. MIT.

Pieces of work are gathered, shaped, and held together into something complete.

## Install

    uv sync

## Use

    oni add --kind project --title "My project" --slug PROJ
    oni add --kind epic  --title "v1.0" --parent PROJ
    oni add --kind story --title "Login" --parent PROJ-1
    oni add --kind task  --title "Write the test" --parent PROJ-2
    oni tree PROJ
    oni next --json
    oni context PROJ-3 --json

Data lives in `~/.local/share/onigiri/onigiri.db`. Override with `ONIGIRI_HOME`.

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
[docs/routines.md](docs/routines.md) for the ntfy topic, the calendar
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

Overriding is possible and recorded:

    oni set PROJ-4 --status done --expected-revision 3 --force --reason "flaky runner, verified by hand"

The command comes from the repo's git-tracked `.onigiri.toml`; the target comes
from the database. See [docs/testing.md](docs/testing.md) for the contract a
managed repo has to satisfy.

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

Server-rendered, no build step, loopback only. There is no login — the
security model is the loopback bind plus a `Host` header check, not an
account — and the board refuses to drag a task to Done while its test is
red, same as the CLI. See [docs/web.md](docs/web.md).
