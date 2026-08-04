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
test    = "uv run pytest {target}"
collect = "uv run pytest --collect-only -q {target}"
lint    = "uv run ruff check"

[limits]
timeout = 300         # seconds; default 300
```

`{target}` must appear as a **standalone argument**, not embedded in a larger
one. `pytest {target}` is valid; `pytest --junitxml={target}` is rejected,
because Onigiri substitutes an argv element rather than interpolating a string.

If `[commands].test` is missing, `oni test` refuses. It will not guess.

`collect` is optional but strongly recommended: `oni add --test ...` runs it as
a dry-run so a mistyped node id fails while you are looking at it, instead of
three days later at the Done gate.

## 2. One command per stack

| stack  | `test`                          | `collect`                                 |
|--------|---------------------------------|-------------------------------------------|
| pytest | `pytest {target}`               | `pytest --collect-only -q {target}`       |
| vitest | `vitest run {target}`           | `vitest list {target}`                    |
| jest   | `jest -t {target}`              | `jest --listTests {target}`               |
| cargo  | `cargo test {target}`           | `cargo test --no-run {target}`            |
| go     | `go test -run {target} ./...`   | `go test -run {target} -list . ./...`     |

## 3. What a `test_target` may contain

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

## 4. Upload a JUnit XML artifact from CI

`oni sync-ci REPO` downloads the latest run's artifact named `junit` and maps
per-test node ids onto individual tasks. Without it, CI can only tell you that
a whole project is red.

```yaml
- run: uv run pytest --junitxml=junit.xml
- uses: actions/upload-artifact@v4
  if: always()
  with:
    name: junit
    path: junit.xml
```

vitest and jest both have JUnit reporters that emit the same shape.

## 5. What Onigiri will never do to your repo

Onigiri reads `.onigiri.toml` and runs your test command. It writes **nothing**
into the repo — no status file, no checklist, no ids. Task status lives in one
place, the database. A status that exists in two places is a status that
disagrees with itself, and a dispatcher that loops forever on finished work.

Repo to planner is a name. Planner to repo is nothing.
