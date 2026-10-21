# Onigiri

Local-first planning and tracking, driven by a human and an LLM agent over one
SQLite store.

## For agents

Use the CLI, not file reads. Every command takes `--json`.

    oni recall "<topic>" --project KEY --json   start here: related epics, stories, notes + recent work
    oni next --json                       highest-priority actionable item
    oni show AUTH-3 --children --json
    oni tree AUTH
    oni ls --test red --json              everything with a failing test
    oni add --kind task --parent AUTH-3 --title "..." --actor agent:claude
    oni set AUTH-4 --status working --expected-revision 3 --actor agent:claude
    oni search "session expiry" --json
    oni brief --json                      what is due, moving, and red
    oni digest --json                     what closed today, what needs a look
    oni --json label AUTH-3 +bug -wip     attach/remove; global flags go before `label`
    oni serve [--port N]                  the web UI, http://127.0.0.1:8766/, loopback only
    oni memory record --project ONI --kind decision --title "..." [--applies-to KEY] --excerpt "<developer's words>" --session <chat-session-id> --actor agent:claude
    oni memory propose --project ONI --kind lesson --title "..." [--applies-to KEY] --source item:ONI-3 --excerpt "<verbatim>" --actor agent:claude

A memory applies to the `--applies-to` item and its descendants (default: the
whole project). `--session` on `record`/`replace` is the chat session id, the
conversation the developer spoke in; it is not a claim session.

Record only what the developer decided or approved in chat, quoting them;
anything inferred is a proposal. `accept`/`reject`/`replace` need `--expected-revision`.
Run `accept`/`reject` only when the developer says so in chat, never on your own
say-so, and never accept a proposal you made yourself. Anything the developer
approved in chat is recorded with `record`, their words as `--excerpt`.

Always pass `--actor agent:<name>` on mutations. Attribution is telemetry, and
`oni` records who changed what.

`set`, `mv`, `test`, `claim`, `renew`, and `release` all require
`--expected-revision <current>` (read it from `oni show`/`oni context` first;
a stale value is rejected as a conflict). A claimed item's mutations also need
`--session <id>` and `--claim-token <token>` from the `oni claim` response —
without them a claimed item refuses with "current unexpired claim credentials
are required". See [README.md](README.md#the-test-gate) and
[docs/routines.md](docs/routines.md) for the full resume/claim/handoff cycle.

## Hierarchy

project → epic (a release) → story (a feature) → task (a unit of work).
Project work always follows this four-level hierarchy. Loose content is a note.

## Invariants

- SQLite is the only source of truth. Everything else is a rebuildable artifact.
- Keys are immutable and never reused. A move changes `path`, never `key`.
- Every mutation writes an `event` row in the same transaction.
