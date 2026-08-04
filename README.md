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

Core (schema + CLI). Test gate, routines, voice capture, web UI, and charts are
separate plans.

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
