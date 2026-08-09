# Onigiri

Local-first planning and tracking, driven by a human and an LLM agent over one
SQLite store.

## For agents

Use the CLI, not file reads. Every command takes `--json`.

    oni next --json                       highest-priority actionable item
    oni show AUTH-3 --children --json
    oni tree AUTH
    oni ls --test red --json              everything with a failing test
    oni add --kind task --parent AUTH-3 --title "..." --actor agent:claude
    oni set AUTH-4 --status working --actor agent:claude
    oni search "session expiry" --json
    oni brief --json                      what is due, moving, red, unfiled
    oni digest --json                     what closed today, what needs a look
    oni capture memo.wav --json           voice memo → unfiled rows
    oni doctor --json                     what is installed, what is missing
    oni --json label AUTH-3 +bug -wip     attach/remove; global flags go before `label`
    oni serve [--port N]                  the web UI, http://127.0.0.1:8766/, loopback only

Always pass `--actor agent:<name>` on mutations. Attribution is telemetry, and
`oni` records who changed what.

## Hierarchy

project → epic (a release) → story (a feature) → task (a unit of work).
A task may have no parent, which means unfiled — see `oni triage`.

## Invariants

- SQLite is the only source of truth. Everything else is a rebuildable artifact.
- Keys are immutable and never reused. A move changes `path`, never `key`.
- Every mutation writes an `event` row in the same transaction.
