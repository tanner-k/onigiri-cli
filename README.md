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

Data lives in `~/.local/share/onigiri/onigiri.db`. Override with `ONIGIRI_HOME`.

## Hierarchy

project → epic (a release) → story (a feature) → task (a unit of work), plus
notes, goals, and links between any of them.

## Status

Core (schema + CLI), the test gate, the routines, voice capture, and the web
UI with charts.

## Routines

    oni brief                  # what is due, moving, red, and unfiled
    oni digest                 # what closed today, and what needs a look
    oni export --ics           # write the calendar file
    oni serve-ics              # serve it on 127.0.0.1 for Calendar.app
    oni export --md            # markdown projection of the whole store; owns
                                # its destination and prunes .md files there —
                                # see docs/routines.md before pointing it at an
                                # existing directory
    oni install-agents         # launchd plists for all of the above

Both `brief` and `digest` are persisted as notes before anything is pushed, so a
notification service is never the system of record. See
[docs/routines.md](docs/routines.md) for the ntfy topic, the calendar
subscription, and why Google Calendar is not the supported path.

## The test gate

A task is done when its test is green.

    oni repo add ~/code/auth                       # register a repo
    oni add --kind task --title "Log in" \
            --repo ~/code/auth \
            --test tests/test_auth.py::test_login  # dry-run checks the target exists
    oni test AUTH-1                                # runs it; exit 0 green, 1 red
    oni set AUTH-1 --status done                   # refused until it is green
    oni sync-ci AUTH                               # or learn the result from CI

Overriding is possible and recorded:

    oni set AUTH-1 --status done --force --reason "flaky runner, verified by hand"

The command comes from the repo's git-tracked `.onigiri.toml`; the target comes
from the database. See [docs/testing.md](docs/testing.md) for the contract a
managed repo has to satisfy.

## Voice

    oni capture memo.wav       # transcribe and file as unfiled rows
    oni capture                # record from the mic first
    oni doctor                 # what is installed, what is missing

Backends are config command strings, so swapping one is an edit, not a code
change. See [docs/voice.md](docs/voice.md).

## Web UI

    oni serve                  # http://127.0.0.1:8766/ — summary, table, board,
                                # item, notes, charts
    oni label AUTH-3 +bug -wip # attach or remove labels

Server-rendered, no build step, loopback only. There is no login — the
security model is the loopback bind plus a `Host` header check, not an
account — and the board refuses to drag a task to Done while its test is
red, same as the CLI. See [docs/web.md](docs/web.md).
