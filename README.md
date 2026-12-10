# Onigiri

**A local-first planning tool that a developer and their AI coding agents can
safely work in at the same time.** One SQLite file, one CLI (`oni`) with JSON on
every command, and a web UI for the human side.

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

## Why it exists

Coding agents such as Claude Code and Codex are good at doing a task and bad at
remembering where the project stands. Each new session starts cold, rereads
files to guess what's next, and nothing stops two agents from grabbing the same
task or an agent from marking work "done" that was never verified.

Onigiri is the shared, durable state that fixes that:

- **Agents get context, not file dumps.** `oni context` and `oni recall` return
  bounded JSON packets (objective, criteria, blockers, recent activity, relevant
  decisions) with hard size ceilings, so a fresh session can orient in one call.
- **Concurrent writers can't clobber each other.** Every write carries the
  revision it read; a stale revision is rejected. Agents take time-limited
  claims with a token, so two agents can't work the same task.
- **"Done" means the test passed.** A task can't be closed until its linked
  test is green, unless someone forces it with a written reason, which is
  recorded.
- **Everything is auditable.** Every change writes an event row, with who made
  it (`--actor agent:claude`), in the same transaction.

Onigiri's own backlog (the `ONI-*` keys throughout `docs/`) is tracked in
Onigiri, and its releases were checked by running fresh agent sessions against
it. See [the acceptance pilot](docs/reports/2026-09-20-oni-32-acceptance-pilot.md).

## See it work

Two agents reach for the same task; the second is turned away, and a write
based on a stale read is rejected.

![Two agents claim the same task](docs/media/claims.gif)

A fresh agent session gets the task, its acceptance criteria and the relevant
decision in one call, and can't close the task until its test passes.

![The test gate refuses to close a red task](docs/media/test-gate.gif)

Recall and the morning brief answer "where does this project stand?"

![Recall and the brief](docs/media/recall-and-brief.gif)

These clips run against a made-up demo project. Build it yourself with
[examples/demo](examples/demo/README.md):

```sh
ONIGIRI_HOME=/tmp/oni-demo examples/demo/seed.sh
ONIGIRI_HOME=/tmp/oni-demo uv run oni serve      # browse it at http://127.0.0.1:8766/
```

<details>
<summary>The same session as text</summary>

```console
$ oni add --kind project --title "Auth service" --slug AUTH
$ oni add --kind epic  --title "v1.0" --parent AUTH
$ oni add --kind story --title "Log in" --parent AUTH-1
$ oni add --kind task  --title "Write the login test" --parent AUTH-2 --actor agent:claude

$ oni tree AUTH
AUTH         project  backlog  Auth service
  AUTH-1       epic     backlog  v1.0
    AUTH-2       story    backlog  Log in
      AUTH-3       task     backlog  Write the login test

# Agent A claims the task and gets a token
$ oni claim AUTH-3 --session agent-a --expected-revision 1 --json
{ "item": { "key": "AUTH-3", "revision": 2, "claim_session": "agent-a", ... },
  "claim_token": "oni_..." }

# Agent B is turned away
$ oni claim AUTH-3 --session agent-b --expected-revision 2 --json
{"error": "AUTH-3 already has an active claim"}

# Agent A's write based on an old read is rejected, not silently applied
$ oni set AUTH-3 --status working --expected-revision 1 --session agent-a --claim-token oni_...
error: stale expected_revision 1; AUTH-3 is at revision 2

# And nothing closes without evidence
$ oni set AUTH-3 --status done --expected-revision 2 --session agent-a --claim-token oni_...
error: AUTH-3 lacks matching completion evidence (no structured check evidence);
run `oni test AUTH-3` or record --not-applicable with a reason, or override with
--force --reason '...'
```

</details>

## The web UI

`oni serve` gives the human side a calm view of the same store. **Today** shows
what's in motion and what needs a look:

![Today page](docs/media/web-today.png)

The board, and a task whose linked test is red, so it can't be closed yet:

![Board](docs/media/web-board.png)

![A task with a failing test](docs/media/web-item.png)

## Install

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/tanner-k/onigiri-cli
cd onigiri-cli
uv sync
uv run oni --help
```

Data lives in `~/.local/share/onigiri/onigiri.db`; set `ONIGIRI_HOME` to move
it. For the Mac app, see [Onigiri for Mac](docs/desktop.md).

## Core concepts

| Concept | What it means |
|---|---|
| **Hierarchy** | project → epic (a release) → story (a feature) → task (a unit of work), plus notes, goals, and typed links between any of them. |
| **Keys** | `AUTH-3` style keys are immutable and never reused. Moving an item changes its path, not its key. |
| **Revisions** | Every item has a revision number. `set`, `mv`, `test`, `claim`, `renew` and `release` require `--expected-revision`. |
| **Claims** | A lease with an expiry and a token. While claimed, an item only accepts changes from the holder. |
| **Test gate** | A task links to a test in a registered repo. `oni test` runs it and records green or red; `done` requires matching evidence. |
| **Decision memory** | Decisions, constraints and lessons, each tied to its source. Agents record only what the developer said, quoting them; anything inferred is a proposal a human must accept. |
| **Routines** | `brief` and `digest` summaries, a calendar feed, and a Markdown export, scheduled with launchd. |

## Built for agents

- **35 commands, all with `--json`**, and stable error messages an agent can act on.
- **Bounded output.** `recall` returns at most 8 matches and 6,000 characters,
  and says when it truncated and which command shows the rest.
- **Session hooks.** Native `SessionStart` and `UserPromptSubmit` hooks for
  Claude Code and Codex load the current project's active work into a new
  session automatically. See [session hooks](docs/session-hooks.md).
- **Safe test execution.** The command `oni test` runs comes only from the
  repo's git-tracked `.onigiri.toml`. The test target an agent writes is passed
  as a single argument, never re-split into a shell string. See
  [docs/testing.md](docs/testing.md).
- **Measured retrieval.** Every `recall` call is logged locally, and
  `oni eval run` scores recall against labeled questions on a frozen snapshot
  (hit@5, unrelated-row rate, output size) and writes a report of every miss.

## Architecture

```
            oni CLI (argparse, --json)      Web UI (FastAPI + Jinja, loopback)     Mac app (pywebview)
                        \                              |                               /
                         +------------- items · links · claims · memory --------------+
                                                       |
                                    SQLite: the only source of truth
                                    every mutation + its event row in one transaction
                                                       |
                  derived, rebuildable: calendar (.ics) · Markdown export · brief/digest
```

- Python 3.12, three runtime dependencies (FastAPI, Uvicorn, Jinja2). HTTP
  calls use the standard library.
- Test results are read from JUnit XML, not just exit codes, so a broken
  config is reported as an error, not a failure.
- `oni doctor` reports the installation and store without changing anything;
  `oni backup` makes a consistent copy and validates its counts.
- CI runs the Python test suite and a web UI JavaScript test on every push and pull request, and checks that `CLAUDE.md` and
  `AGENTS.md` stay identical.

## Status

Version 0.1.0. Working today: the CLI and schema,
the test gate, claims, decision memory and recall, the routines, the web UI
with charts, session hooks, and a local Mac desktop build (Apple Silicon,
not yet signed or notarized). An MCP server is designed but deferred.

## Documentation

- [Learn Onigiri](docs/index.md): QuickStart and beginner walkthroughs ([build the site](docs/maintainers/index.md) with MkDocs)
- [Full CLI reference](docs/cli-reference.md)
- [Agent instructions](CLAUDE.md) (also served as `AGENTS.md`)
- [Data model](docs/models.md) · [Spec](docs/spec.md)
- [Test gate contract](docs/testing.md) · [Routines](docs/routines.md) · [Web UI](docs/web.md)

## License

[MIT](LICENSE) © 2026 Tanner Kunz
