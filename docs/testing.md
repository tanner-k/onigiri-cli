# Making a repo Onigiri-manageable

Onigiri runs one test and records whether it passed. To do that it needs two
things from your repo, and it takes nothing else.

## 1. `.onigiri.toml` at the repo root

Git-tracked, code-reviewed, and the **only** source of the command Onigiri
executes. Nothing an agent writes to the database can change it.

```toml
[project]
key = "AUTH"          # stable identifier; makes a clone self-describing

[commands]
test    = "uv run pytest --junitxml={report} {target}"
collect = "uv run pytest --collect-only -q {target}"
lint    = "uv run ruff check"

[limits]
timeout = 300         # seconds; default 300
```

There are two substitution slots and they are **not** equals.

`{target}` comes out of the database, where an agent can write it, so it is
substituted as a **standalone argument** and never re-split. `pytest {target}`
is valid; `pytest -k{target}` is rejected, because Onigiri swaps an argv element
rather than interpolating a string.

`{report}` is a temp path Onigiri generates for itself, one run at a time. It
never comes from the database, so it *may* sit inside a larger argument —
`--junitxml={report}` is the normal spelling.

`[commands].test` **must** contain `{report}`, and a config without it is
rejected when it is read. `oni test` reads its verdict from the target's own
`<testcase>` in that report; see §2. If `[commands].test` is missing entirely,
`oni test` refuses rather than guessing a command.

`collect` is optional but strongly recommended: `oni add --test ...` runs it as
a dry-run so a mistyped node id fails while you are looking at it, instead of
three days later at the Done gate. It needs no `{report}` — it runs no test.

## 2. Exit 0 is not proof a test passed

Three of the five supported runners exit 0 when the target matches nothing:

```
$ go test -run 'TestDoesNotExistZZZ' ./...
ok   probe/t  0.359s [no tests to run]        exit 0
$ npx jest -t 'matches nothing'
Tests: 2 skipped, 2 total                     exit 0
$ cargo test doesnotexistzzz -- --list
0 tests, 0 benchmarks                         exit 0
```

A stale or mistyped `test_target` would therefore mark a task **green having
executed nothing** — defeating the Done gate silently, which is worse than
having no gate. `go test -run` and `jest -t` take a *pattern*, not an
identifier, so they also over-match.

So the verdict comes from the report, not the process:

| in the report                       | verdict                                |
|-------------------------------------|----------------------------------------|
| the target's testcase, passing      | `green`                                |
| the target's testcase, failed/errored | `red`                                |
| the target absent, or skipped       | `red` — "matched no executed test"     |
| no report file written at all       | `red` — "wrote no JUnit report"        |
| the process timed out               | `red` — killed, recorded as a timeout  |

Reading *our* testcase fixes both directions at once: extra tests matched by an
over-broad pattern are ignored, and a failing sibling cannot turn us red through
the exit code. The exit code is still recorded on the event, for diagnostics.

When a verdict does not follow the exit code, the reason is printed and stored
as a `test_reason` event — otherwise "red on exit 0" is unreadable three days
later.

This report-derived evidence, not the bare process exit code, is what `set
--status done` checks against and what `oni exceptions` flags as stale when a
task's source changes without a fresh run — an exit 0 alone never satisfies
the Done gate on its own.

## 3. One command per stack

| stack  | `test`                                                       | `collect`                             |
|--------|--------------------------------------------------------------|---------------------------------------|
| pytest | `uv run pytest --junitxml={report} {target}`                  | `pytest --collect-only -q {target}`   |
| vitest | `vitest run --reporter=junit --outputFile={report} {target}`  | `vitest list {target}`                |
| go     | `gotestsum --junitfile={report} -- -run {target} ./...`       | `go test -run {target} -list . ./...` |

`vitest run {target}` filters by **file path**, not by test name, so its
positional argument cannot select a single test. Reading the target's own
testcase out of the report makes that survivable — the file's other tests run
and their results are ignored — but the target must still name a test the file
actually contains.

Runners whose JUnit path is set by an environment variable or a profile rather
than a flag — jest with `jest-junit`, `cargo nextest` — take a wrapper script:

```toml
test = "./scripts/onigiri-test.sh {report} {target}"
```

The script is in the repo, git-tracked and reviewed like the rest of the config,
which is the same trust boundary a bare command has.

## 4. What a `test_target` may contain

Targets are stored in the database and are writable by agents, so they are
validated before they are ever persisted:

- letters, digits, and `_ . / : - [ ] space` only — every shell metacharacter
  is rejected;
- no `..` path segment;
- the file portion (everything before the first `::`) must resolve inside the
  repo, symlinks followed.

`tests/test_auth.py::test_login` is fine. `tests/test_auth.py::test_login[case-1]`
is fine. `tests/test_auth.py::test_login; rm -rf /` is rejected at write time,
and would be one inert argv element even if it were not.

## 5. Upload a JUnit XML artifact from CI

`oni sync-ci REPO` downloads the latest run's artifact named `junit` and maps
per-test node ids onto individual tasks. Without it, CI can only tell you that
a whole project is red. A claimed or concurrently edited task is skipped and
reported under `rejected` (JSON: `{"updated": [...], "rejected": [{"key", "error"}]}`);
the other tasks still land, and the command exits 1 if anything was rejected.

```yaml
- run: uv run pytest --junitxml=junit.xml
- uses: actions/upload-artifact@v4
  if: always()
  with:
    name: junit
    path: junit.xml
```

vitest and jest both have JUnit reporters that emit the same shape.

## 6. What Onigiri will never do to your repo

Onigiri reads `.onigiri.toml` and runs your test command. It writes **nothing**
into the repo — no status file, no checklist, no ids. Task status lives in one
place, the database. A status that exists in two places is a status that
disagrees with itself, and a dispatcher that loops forever on finished work.

Repo to planner is a name. Planner to repo is nothing.
