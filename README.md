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
