# Recall Evaluation (Slice 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the tooling ONI-52 needs:
- a labeled-question fixture;
- baselines A and D;
- a harness that runs those questions through A, D and `oni recall` on a frozen copy of the store, scores the candidate metrics, and writes a report listing every miss;
- a way to pull candidate questions out of `recall_log`.

The real run waits on the developer's questions (ONI-53) and pass bar (ONI-54).

**Architecture:** One new module, `src/onigiri/evaluation.py`. Each method (A, D, recall) is the exact sequence of `oni ... --json` commands an agent would run. The harness runs them through `cli.main` against a throwaway copy of the snapshot, so the output measured is byte-for-byte what an agent reads, and the snapshot itself never changes. A new `oni eval` subcommand group exposes it.

**Tech Stack:** Python ≥ 3.12 stdlib only (`tomllib`, `contextlib`, `tempfile`, `json`, `statistics`), SQLite, argparse, pytest with `--cov-fail-under=80`, `uv`.

**Spec:** `docs/superpowers/specs/2026-10-19-scoped-retrieval-design.md`, Section 4 (ONI-52: ONI-53 to ONI-56). The ONI-55 body records the baselines decision; the ONI-54 body lists the candidate metrics.

## Global Constraints

- Work only in `/Users/tannerkunz/coding/onigiri/.claude/worktrees/project-next-steps-caaa8b`, branch `feat/recall-eval-harness`. Never edit `/Users/tannerkunz/coding/onigiri`. Never open the real store `~/.local/share/onigiri/onigiri.db`. Tests get a temporary `ONIGIRI_HOME` from `tests/conftest.py`.
- **Baselines (decided):**
  - **A**, status quo: `oni next` / `oni context KEY` plus unscoped `oni search`.
  - **D**, full tree: `oni tree PROJECT` plus every note linked to the project. D is the ceiling on recall and on context size.
  - B and C are later ablations, not built here.
- **Frozen snapshot:**
  - The harness runs on a copy of a store file the caller names (`--snapshot`), made with `oni backup`.
  - Each run copies it to a fresh temporary directory with `db.backup`.
  - The snapshot file is never opened for writing.
  - Same snapshot plus same questions gives the same answers.
- **Candidate metrics (ONI-54)**, all computed and reported; none is a pass bar:
  - hit@5: the expected epic, story or note appears in the first 5 rows.
  - Unrelated-row rate: share of returned rows from another project.
  - Output size: characters returned per question.
  - Expansions needed: `--expand` calls before the answer is found.
  - Decision currency: the current decision is returned and superseded ones are not.
- **No pass bar.** The pass bar is the developer's (ONI-54). The report says it is unset, and the harness never grades a method as passing or failing.
- **Report:** a Markdown report goes in `docs/reports/`, with every miss listed.
- **The decision is the developer's.** Recording the outcome as a decision memory needs the developer's words, so the harness never records one.
- **Only the developer writes questions.** ONI-53's questions are the developer's. The harness ships a format, an example file and a candidates helper, never questions of its own.
- **One rule for note → project:** `query.related_to_project`. Items belong by `path.split("/")[0]`.
- **Errors:** every new error is a `KeyError` or `ValueError`, so `cli.main` exits 2 with `{"error": ...}` under `--json`.
- **Style:** match the surrounding code. Frozen, slotted dataclasses; type hints on signatures; Google-style docstrings with `Raises:`. Tests use the `conn` fixture (`tests/conftest.py`) and the `home` + `cli.main([...])` pattern (`tests/test_recall_cli.py`). Coverage stays ≥ 80%.
- **Commits:** conventional, each ending with a blank line + `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Before the first commit, run `pwd` and `git rev-parse --abbrev-ref HEAD` and confirm they match the first bullet.

## Calls this plan makes (controller rulings, for the developer to check)

- **Methods run through `cli.main`.** Reimplementing what the CLI prints would let the measured size drift from what agents read.
- **Output size is the `--json` output's length.** CLAUDE.md tells agents to use `--json`. Text sizes are not measured.
- **A's rows are ordered search first, then next, then context.** That gives the status quo its best shot at hit@5. The spec says keep A if it matches recall, so A should not be handicapped.
- **The recall method also runs `oni memory ls --project P --state live --json` when recall reports live memories.** Recall's own output points there, and decisions are part of the orientation outcome.
- **Expansions are measured for recall only.** The harness expands the first 5 rows (epics, stories, notes) in order. A and D have no expansion step; D returns everything already.
- **Unknown expected identifiers are an error, not a miss.** Each question's `expect`, `latest` and `decision` are checked against the snapshot before scoring, so a typo can't pass as a recall failure.
- **The questions file is TOML.** It's the stdlib's only readable config format and is easy to write by hand.

## Review Focus

- **Running the harness must not touch the snapshot.** Its bytes and `recall_log` row count are unchanged after a run, even though `oni recall` logs on every call. → Task 2 `test_run_leaves_snapshot_untouched`.
- **`ONIGIRI_HOME` must be restored** after a run, including when a method raises. Otherwise later code in the same process writes to the wrong store. → Task 2 `test_home_restored_after_failure`.
- **Mislabeled questions:** a typo in `expect`/`latest`/`decision` is a clear error naming the question id. It is never scored as a miss. → Task 3 `test_unknown_expected_ident_is_an_error`.
- **Projects with no `oni next` item, or an empty tree:** A and D still answer, with fewer rows, not a traceback. → Task 2 `test_methods_answer_on_empty_project`.
- **Very large D output** (a project with every note body): it is measured and reported, never truncated, because D is the context-size ceiling. → Task 2 `test_d_includes_full_note_bodies`.

---

### Task 1: The question fixture (format, loader, example)

**Files:**
- Create: `src/onigiri/evaluation.py`
- Create: `docs/eval/questions.example.toml`
- Test: `tests/test_evaluation.py` (new)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True, slots=True) class Question` with these fields:
    - `id: str`
    - `project: str`
    - `text: str`
    - `expect: tuple[str, ...]` — item keys or note slugs; any one counts as the relevant epic, story or note.
    - `latest: str | None` — the key of the latest relevant work.
    - `decision: str | None` — the slug of the current decision.
  - `load_questions(path: Path) -> list[Question]` reads `[[question]]` tables from a TOML file. It raises:
    - `ValueError(f"{path}: {exc}")` when the file is not valid TOML.
    - `ValueError(f"question {id!r}: {problem}")` for each of:
      - missing or blank `id`, `project`, `text`;
      - `expect` not a non-empty list of strings;
      - `latest`/`decision` present but not a string;
      - an unknown key (the message names it);
      - a duplicate `id`.
    - `ValueError(f"{path}: no [[question]] tables")` when there are none.
  - `docs/eval/questions.example.toml`: a commented file showing the format with **two clearly fake example questions** (project `AUTH`), plus one paragraph:
    - ONI-53's questions go in a file the developer writes;
    - `oni eval candidates` suggests them.
- [ ] **Step 1: Write failing tests:**
  - `test_load_questions_parses_all_fields`: two questions, one with every field and one with only the required ones. Optionals are `None`; `expect` is a tuple.
  - `test_load_questions_rejects_each_problem` (parametrized): one test per error above, each matching its message, including `question 'q1': unknown key 'expected'`.
  - `test_example_file_loads`: `load_questions(Path("docs/eval/questions.example.toml"))` returns 2 questions.
- [ ] **Step 2: Run** `uv run pytest tests/test_evaluation.py -q`. Expected: FAIL (no module).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(eval): define the labeled-question fixture (ONI-53 support)`.

---

### Task 2: Frozen-snapshot runner and the three methods (ONI-55)

**Files:**
- Modify: `src/onigiri/evaluation.py`
- Test: `tests/test_evaluation.py`

**Interfaces:**
- Consumes: Task 1's `Question`. `db.backup(source, destination)`. `cli.main(argv) -> int`. `config.db_path()` (reads `ONIGIRI_HOME` at call time). `query.list_notes(conn, project=P, limit=-1)`. `query.related_to_project`.
- Produces:
  - `METHODS = ("A", "D", "recall")`.
  - `@dataclass(frozen=True, slots=True) class Row` with fields `ident: str` and `kind: str`. The kind is the item kind, `"note"` or `"goal"`.
  - `@dataclass(frozen=True, slots=True) class Answer` with these fields:
    - `method: str`
    - `question: str` (the question id)
    - `commands: tuple[tuple[str, ...], ...]` — every argv run, in order.
    - `rows: tuple[Row, ...]` — de-duplicated, keeping the first occurrence.
    - `chars: int` — summed `len()` of every command's stdout.
    - `expansions: int | None` — recall only: `--expand` calls run before an expected ident appeared. `0` when it was found without expanding, `None` when not found or for A/D.
  - `@contextmanager def snapshot_home(snapshot: Path) -> Iterator[Path]`:
    - raises `ValueError(f"snapshot does not exist: {snapshot}")` when the file is missing;
    - `db.backup`s the snapshot into a fresh `tempfile.TemporaryDirectory()` as `onigiri.db`;
    - sets `ONIGIRI_HOME` to it and yields the directory;
    - always restores the previous `ONIGIRI_HOME`, including unset, in `finally`.
  - `def run_cli(argv: list[str]) -> tuple[int, str]` runs `cli.main(argv)` with stdout captured (`contextlib.redirect_stdout`) and stderr suppressed, and returns `(exit_code, stdout)`.
  - `def answer(conn: sqlite3.Connection, method: str, question: Question) -> Answer`. Each method is a fixed command sequence. Every command is `--json`, and its rows are pulled from the JSON in this order:
    - **A:**
      1. `["search", text, "--json"]` gives the hit idents.
      2. `["next", "--under", P, "--json"]` gives the item key, if it isn't null.
      3. When `next` returned an item, `["context", KEY, "--json"]` gives `task.key`, then `ancestors.items[].key`, `references.handoff.slug`, `references.decisions.items[].slug`, `references.evidence.items[].slug` and `incoming_blockers.items[].key`.
    - **D:**
      1. `["tree", P, "--json"]` gives every item key, in tree order.
      2. Every note in `query.list_notes(conn, project=P, limit=-1)`, newest first. Its output size is `len(json.dumps([dataclasses.asdict(n) for n in notes], indent=2))`, the same shape `cli._emit` prints.
    - **recall:**
      1. `["recall", text, "--project", P, "--json"]` gives `hits[].ident`, then `recent[].ident`.
      2. When `live_memories > 0`, `["memory", "ls", "--project", P, "--state", "live", "--json"]` gives `memories[].slug`.
      3. Expansion: if no ident in `question.expect` is among the rows so far, run `["recall", "--expand", ident, "--json"]` for each of the first 5 rows whose kind is epic, story or note, in order. Add `neighbors[].ident` after each one, and stop at the first expansion that surfaces an expected ident. `expansions` is the number of expand calls run when that happened; it is `None` if none did.
  - `answer` raises `ValueError(f"unknown method {method!r}")`.
  - A non-zero exit from any command raises `ValueError(f"{method} {question.id}: `oni {' '.join(argv)}` exited {code}")`.
  - `conn` is a connection to the snapshot copy, used for D's notes and for row kinds.
- [ ] **Step 1: Write failing tests.** Build a small store through `cli.main` under the `home` fixture, then `oni backup` it to `tmp_path / "snap.db"`. The store has:
  - projects AUTH and BILL;
  - in AUTH: an epic, a story "session expiry" and a task;
  - a note linked to the story;
  - a recorded decision;
  - a BILL story that also mentions "session".

  Tests:
  - `test_a_orders_search_then_next_then_context`: the A rows start with the search hits (the BILL story is among them, unscoped), then the next key, then the context idents. The commands are exactly the three argv lists.
  - `test_d_includes_every_project_item_and_note`: the rows are all AUTH tree keys plus the linked note and the decision note. There are no BILL rows.
  - `test_d_includes_full_note_bodies`: a note body of 20,000 characters is counted in `chars` (`chars > 20_000`).
  - `test_recall_adds_live_memories_and_expands_when_needed`:
    - The expected ident is reachable only through the story's child task. `expansions == 1`, and the commands include one `--expand`.
    - With the expected ident already among the hits, `expansions == 0` and no expand runs.
  - `test_answers_are_reproducible`: two runs on the same snapshot produce equal `Answer`s.
  - `test_run_leaves_snapshot_untouched`: the snapshot's bytes (`hashlib.sha256`) and its `recall_log` row count are unchanged after answering with all three methods.
  - `test_home_restored_after_failure`: monkeypatch `cli.main` to raise. After `pytest.raises`, `os.environ.get("ONIGIRI_HOME")` equals its value before the call.
  - `test_methods_answer_on_empty_project`: a project with no children. A has only search rows (no `context` command), D has just the project key, and recall works.
  - `test_unknown_method_rejected`.
- [ ] **Step 2: Run** `uv run pytest tests/test_evaluation.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(eval): run baselines A and D and recall on a frozen snapshot (ONI-55)`.

---

### Task 3: Scoring, the report, and `oni eval run` (ONI-56)

**Files:**
- Modify: `src/onigiri/evaluation.py`
- Modify: `src/onigiri/cli.py` (new `eval` subparser group after `memory`; `case "eval"`)
- Create: `docs/reports/.gitkeep` only if `docs/reports` is missing (it exists today, so likely no file).
- Test: `tests/test_evaluation.py`, `tests/test_eval_cli.py` (new)

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces:
  - `@dataclass(frozen=True, slots=True) class Score`:
    - Fields: `question: str`, `method: str`, `hit_at_5: bool`, `found: bool`, `latest: bool | None`, `decision_current: bool | None`, `unrelated_rate: float`, `chars: int`, `expansions: int | None`, `top: tuple[str, ...]`.
    - `top` holds the first 5 row idents, for listing misses.
  - `def check_labels(conn, questions: list[Question]) -> None`:
    - The question's `project` is checked with `query.require_project`.
    - Each ident in `expect`, `latest` and `decision` must exist as an item key or a note slug. If not, raise `ValueError(f"question {q.id!r}: {ident!r} is not in the snapshot")`.
    - `decision` must also be a memory note; otherwise raise `ValueError(f"question {q.id!r}: {ident!r} is not a decision memory")`.
  - `def score(conn, question: Question, answer: Answer) -> Score`:
    - `hit_at_5`: any of `question.expect` is in the first 5 rows.
    - `found`: any of them is anywhere in the rows.
    - `latest`: `question.latest` is in the rows. `None` when not labeled.
    - `decision_current`: `question.decision` is in the rows **and** no row is a memory note whose state is `superseded` or `rejected`. `None` when not labeled.
    - `unrelated_rate`: rows from another project ÷ rows, where an item's project is its path root and a note counts as in the project when `query.related_to_project` says so. Goals are excluded from both counts. It is `0.0` for no rows.
    - `chars` and `expansions` are copied from the answer.
  - `@dataclass(frozen=True, slots=True) class Run` with fields `snapshot: str`, `questions: int`, `scores: tuple[Score, ...]`, `at: str`.
  - `def run(snapshot: Path, questions: list[Question], *, at: str | None = None) -> Run`. It works inside `snapshot_home`: it opens the copy, runs `check_labels`, then each question through each method in `METHODS` order, then scores each answer.
  - `def render_report(result: Run) -> str` returns Markdown with these sections:
    1. A header with the snapshot path, run time, question count, and the line `Pass bar: not set (ONI-54).`
    2. A summary table, one row per method: hit@5 rate, found rate, latest rate (over labeled questions), decision-currency rate (over labeled questions), mean unrelated-row rate, median and max chars, and expansions as `0: n · 1: n · … · miss: n`, or `–` for A and D.
    3. A per-question table: id, method, hit@5 ✓/✗, chars, top-5 idents.
    4. A **Misses** section listing every (question, method) where `hit_at_5` is false, `latest` is false, or `decision_current` is false. Each entry gives the question id, text, what was expected, and the top 5 returned.
       - With no misses, the section says `No misses.`
  - CLI: `oni eval run QUESTIONS --snapshot DB [--report PATH]`.
    - The report path defaults to `docs/reports/<YYYY-MM-DD>-recall-eval.md`, relative to cwd, from the run date.
    - It writes the Markdown there and prints the report path.
    - Under `--json` it prints `_d(result)` instead and still writes the report.
    - An existing report file is refused: `ValueError(f"report already exists: {path}")`.
- [ ] **Step 1: Write failing tests** (reuse Task 2's snapshot builder as a shared helper):
  - `test_score_metrics`: hand-built `Answer`s give exact `hit_at_5`, `found`, `latest`, `decision_current` (including a superseded decision present → False), `unrelated_rate` (2 of 4 rows from BILL → 0.5), and goals excluded.
  - `test_unknown_expected_ident_is_an_error` and `test_decision_label_must_be_a_memory`.
  - `test_run_scores_every_question_and_method`: 2 questions × 3 methods = 6 scores, in `METHODS` order per question.
  - `test_report_lists_every_miss`: one question that recall hits and A misses. The Misses section names A and that question id, and the header contains `Pass bar: not set (ONI-54).`.
  - `test_report_says_no_misses_when_clean`.
  - CLI (`tests/test_eval_cli.py`):
    - `test_eval_run_writes_report` (with `--report tmp_path/r.md`; exit 0; the file exists; stdout is its path);
    - `test_eval_run_refuses_existing_report` (exit 2);
    - `test_eval_run_missing_snapshot_exit_2`;
    - `test_eval_run_json`.
- [ ] **Step 2: Run** `uv run pytest tests/test_evaluation.py tests/test_eval_cli.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(eval): score candidate metrics and report every miss (ONI-56)`.

---

### Task 4: Candidate questions from `recall_log`, and docs (ONI-53 support)

**Files:**
- Modify: `src/onigiri/evaluation.py`, `src/onigiri/cli.py` (`eval candidates`)
- Modify: `README.md` (new "Evaluating recall" section after the Recall section), `docs/eval/questions.example.toml` (point at the commands)
- Test: `tests/test_evaluation.py`, `tests/test_eval_cli.py`

**Interfaces:**
- Consumes: `recall.read_log(conn)`.
- Produces:
  - `@dataclass(frozen=True, slots=True) class Candidate` with fields `project: str`, `query: str`, `calls: int`, `last: str` (latest ts) and `returned: tuple[str, ...]` (the idents the latest call returned).
  - `def candidates(conn, *, project: str | None = None, limit: int = 50) -> list[Candidate]`:
    - covers logged `recall`-mode calls that have a non-blank query;
    - groups them by `(project, query)`, with the query's whitespace collapsed and case kept;
    - orders by `calls` desc, then `last` desc;
    - a given project goes through `query.require_project`;
    - a `limit` outside 1–200 raises `ValueError("limit must be an integer from 1 to 200")`.
  - CLI: `oni eval candidates [--project KEY] [--limit N]`.
    - Human output is one line per candidate: `f"{c.project:<6} {c.calls:>3}×  {c.query}  → {', '.join(c.returned[:5])}"`.
    - An empty result prints `No logged recall queries.`.
    - JSON output is `_d(list)`.
    - This is a read-only command: add `"eval"` with sub `candidates` to the read-only routing in `main` **only if** that stays simple. Otherwise leave it on the write path; recall_log reads work either way.
  - README "Evaluating recall" covers:
    - the TOML format (point at `docs/eval/questions.example.toml`);
    - `oni backup` to make a snapshot;
    - `oni eval candidates`;
    - `oni eval run questions.toml --snapshot snap.db`;
    - a note that the pass bar is ONI-54's and the decision memory is the developer's.
- [ ] **Step 1: Write failing tests:**
  - `test_candidates_group_and_order`: log 3 calls with the same query (one with extra spaces), 1 with another query, 1 `expand`, and 1 with a blank query. That gives 2 candidates, the first with `calls == 3`.
  - `test_candidates_filter_by_project`.
  - `test_candidates_limit_validated`.
  - CLI: `test_eval_candidates_human_and_json`; `test_eval_candidates_empty`.
- [ ] **Step 2: Run** `uv run pytest tests/test_evaluation.py tests/test_eval_cli.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement**, and write the README section.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: all pass, coverage ≥ 80%.
- [ ] **Step 5: Commit** `feat(eval): suggest candidate questions from recall_log and document the eval loop`.

---

## After the branch lands (controller, not a task)

- Close ONI-55 and ONI-56 with their test evidence. ONI-53 (questions) and ONI-54 (metrics and pass bar) stay with the developer.
- The first real run: the developer writes `questions.toml` (20+ questions, 2+ projects) and sets the pass bar. Then run `oni backup snap.db` and `oni eval run questions.toml --snapshot snap.db`, and the developer records the outcome as a decision memory.
