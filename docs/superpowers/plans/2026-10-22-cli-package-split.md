# CLI package split Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the 1,481-line `src/onigiri/cli.py` into an `onigiri/cli/` package with one module per command family, each owning its subparsers, handlers and output helpers. This is a pure refactor with no behavior change.

**Architecture:**
- `cli/__init__.py` keeps `main`, `run`, the global `--json`/`--actor` handling and the store routing (read-only commands, store-free commands).
- `cli/common.py` holds the helpers several families share.
- Each family module has a `register(sub, common)` that adds its subparsers. Each subparser sets `set_defaults(func=<handler>)`, argparse's own routing, which replaces the 31-case `match` in `_dispatch`.
- Families move out one task at a time behind a temporary seam: `main` calls `args.func` when a subparser set one, and otherwise falls back to `_dispatch`. The last task deletes `_dispatch` and the seam.

**Tech Stack:** Python ≥ 3.12, argparse, pytest (`--cov-fail-under=80`), `uv`.

**Spec:** No feature spec; this is a refactor. The developer chose "Option 1: by command family" in chat (2026-10-22). The target layout is below.

## Global Constraints

- **Work only in** `/Users/tannerkunz/coding/onigiri/.claude/worktrees/project-next-steps-caaa8b`, branch `feat/recall-eval-harness`. Never edit `/Users/tannerkunz/coding/onigiri`.
- **Store isolation (hard rule).**
  - Tests are isolated from the real store (`~/.local/share/onigiri/onigiri.db`) only by `tests/conftest.py`. Never run pytest with `-c`, `--noconftest`, or on files outside `tests/`.
  - Never run `oni`, `uv run oni`, or a store-opening script unless the same command sets `ONIGIRI_HOME=$(mktemp -d)`.
  - If the real store may have been touched, stop and report it.
- **No behavior change.**
  - Every existing test passes unchanged. The one exception is test files whose import of a moved private helper needs its path updated. Prefer keeping the old name importable instead.
  - Each subcommand's own `--help` output stays byte-identical to the baseline at `/private/tmp/claude-501/-Users-tannerkunz-coding-onigiri--claude-worktrees-project-next-steps-caaa8b/5604d7d2-fa2a-4710-9ad6-51122b6579d8/scratchpad/cli-help-before.txt`. The baseline was captured with `ONIGIRI_HOME=$(mktemp -d) uv run oni <cmd> --help`.
  - Exit codes and JSON output are unchanged.
- **Public surface stays importable** as `onigiri.cli.<name>`:
  - `main` and `run` (`pyproject.toml`'s entry point `oni = "onigiri.cli:run"` must keep working);
  - `_build_parser` (used by `tests/test_agents.py`);
  - `_d` (used by `tests/test_cli.py`);
  - `main` as a patchable attribute, because `evaluation.run_cli` looks up `cli.main` at call time and a test monkeypatches it.
- **Imports.**
  - Family modules import shared helpers only from `onigiri.cli.common`, never from `onigiri.cli` itself, to avoid a package-init cycle.
  - Core modules are imported absolutely (`from onigiri import items, memory, ...`), so `cli/items.py` and `onigiri/items.py` never clash.
  - `cli/evaluate.py` keeps importing `onigiri.evaluation` lazily inside its handlers, because `evaluation` imports `cli`.
- **Handlers.**
  - A store command's handler is `def _<cmd>(args: argparse.Namespace, conn: sqlite3.Connection) -> int`. It always returns an int, 0 on success, and keeps today's early returns.
  - A store-free command's handler (`doctor`, `backup`, `eval run`, `eval candidates`) is `def _<cmd>(args: argparse.Namespace) -> int`.
- **Routing policy stays in `main`, keyed by command name, exactly as today:** which commands open the store read-only, and which never open it. Handlers don't decide it.
- **Style:** move code as-is. No renames beyond what a move requires, and no "while I'm here" edits. Keep each module's top docstring short. Every file stays under 800 lines; the target is under 300.
- **Commits:** conventional (`refactor(cli): ...`), each ending with a blank line + `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Check `pwd` and the branch before each commit.

## Target layout

```
src/onigiri/cli/
  __init__.py   main, run, _json_requested, _actor_requested, _build_parser (creates p/common/sub, calls each family's register), store routing
  common.py     _ParseError, _Parser, _bounded_int, _kinds, _positive_int, _emit, _emit_error, _d, _line, _day_start, _record_ref
  items.py      add show ls tree next history set claim renew release mv label (+ _check_target, _repo_line if only items/testing use it)
  context.py    context exceptions rollup (+ _context_* and _exception_* projections, _CONTEXT_* limits)
  search.py     search recall (+ _log_recall)
  memory.py     memory record/propose/accept/reject/replace/ls/show/import (+ _memory_line, _memory_text)
  notes.py      note new/show/ls, goal new/set, link, links
  testing.py    test, repo add/ls, sync-ci
  reports.py    brief digest export install-agents serve-ics serve
  admin.py      doctor backup
  evaluate.py   eval run/candidates
```

The helper placement above is a guide. When the code shows a helper used by two families, it goes in `common.py`.

## Calls this plan makes (controller rulings)

- **Help order may change.** The top-level `oni --help` choice list and its subcommand lines may come out grouped by family instead of today's interleaved order. Families register in this order: items, context, search, memory, evaluate, notes, testing, reports, admin. Each subcommand's own `--help` is byte-identical.
- **Routing stays by name in `main`.** The read-only, no-store and full-store policy stays one readable table in `main`, not spread across handlers.
- **A temporary seam:** tasks 1–5 keep both paths. Task 6 deletes `_dispatch` and the seam.

## Review Focus

- **A subcommand loses its `func`:** for example, a sub-subparser like `memory ls` registered without `set_defaults`. Running it would silently fall through or crash. → Each task runs every moved subcommand's `--help` against the baseline. Task 6 adds `test_every_subcommand_has_a_handler`, which walks the parser and asserts every leaf subparser has `func`.
- **Read-only routing regressions:** `context`, `history`, `exceptions` and `rollup`, and `brief`/`digest` without `--publish`, must still open the store read-only. `doctor`, `backup` and `eval` must still never open it. → Existing tests cover this, plus Task 6 `test_store_routing_unchanged`.
- **Import cycles:** importing `onigiri.cli` fresh, and importing `onigiri.evaluation` first, both work. → Task 6 `test_cli_imports_cleanly_in_any_order` (a subprocess per order).

---

### Task 1: Package skeleton, `common.py`, and the routing seam

**Files:**
- Move: `src/onigiri/cli.py` → `src/onigiri/cli/__init__.py` (`git mv`, so history follows)
- Create: `src/onigiri/cli/common.py`
- Test: the existing suite

- [ ] **Step 1:** Run `git mv src/onigiri/cli.py src/onigiri/cli/__init__.py`. Run `uv run pytest -q`. Expected: all pass. This proves the package works as a drop-in, including the `oni` entry point via `uv run oni --help` with a temp `ONIGIRI_HOME`.
- [ ] **Step 2:** Move the shared helpers listed under `common.py` into `cli/common.py`. `__init__.py` imports them back (`from onigiri.cli.common import ...`), so every existing name, including `_d`, is still reachable as `onigiri.cli.<name>`.
- [ ] **Step 3:** Add the seam in `main`. Where it calls `_dispatch(args, conn)`, call `args.func(args, conn)` when `getattr(args, "func", None)` is set, else `_dispatch`. No dedicated test yet: Task 2's moved commands exercise the seam, and Task 6's handler-walk test pins it.
- [ ] **Step 4:** Run `uv run pytest -q` (all pass) and compare a few `--help` outputs to the baseline. Commit with the message `refactor(cli): make cli a package with shared helpers`.

### Task 2: `memory`, `evaluate`, `search` families

**Files:** Create `cli/memory.py`, `cli/evaluate.py`, `cli/search.py`. Modify `cli/__init__.py`, removing their parser blocks from `_build_parser`, their cases from `_dispatch`, and moved helpers.

- [ ] Each module gets a `register(sub, common) -> None`. It adds exactly the moved subparsers, with identical arguments, help text and defaults, and calls `set_defaults(func=...)` on every leaf.
- [ ] Handlers move unchanged, apart from returning an int. `eval run` and `eval candidates` stay store-free: `main` still routes `eval` before opening the store. Point `main`'s eval branch at `args.func(args)`.
- [ ] `_build_parser` calls `memory.register`, `evaluate.register` and `search.register` where the old blocks were. Within-family order is preserved.
- [ ] **Verify:**
  - `uv run pytest -q` passes.
  - Every `memory *`, `eval *`, `search` and `recall` `--help` matches the baseline byte-for-byte. Diff the section, and include the diff output in your report.
- [ ] Commit with the message `refactor(cli): move memory, eval and search commands into their own modules`.

### Task 3: `context` family (`context`, `exceptions`, `rollup` and their JSON projections)

Same pattern as Task 2. The `_context_*` and `_exception_*` projections and the `_CONTEXT_*` limits move with them. Anything `memory.py` also uses (for example `_context_text`) goes to `common.py`. Verify as in Task 2. Commit with the message `refactor(cli): move context, exceptions and rollup into cli/context.py`.

### Task 4: `items` family (`add show ls tree next history set claim renew release mv label`)

Same pattern. `_check_target` moves here, or to `common.py` if `testing` needs it. Verify as in Task 2. Commit with the message `refactor(cli): move item commands into cli/items.py`.

### Task 5: `notes` and `testing` families (`note`, `goal`, `link`, `links`; `test`, `repo`, `sync-ci`)

Same pattern, as two modules. Verify as in Task 2. Commit with the message `refactor(cli): move note and test commands into their own modules`.

### Task 6: `reports` and `admin`, delete `_dispatch`, add guard tests, update docs

- [ ] Move `brief digest export install-agents serve-ics serve` into `cli/reports.py` and `doctor backup` into `cli/admin.py`. `doctor` and `backup` stay store-free in `main`'s routing.
- [ ] Delete `_dispatch` and the seam. `main` calls `args.func(args, conn)` for store commands and `args.func(args)` for store-free ones.
- [ ] Add tests in `tests/test_cli.py`:
  - `test_every_subcommand_has_a_handler`: walk `_build_parser()`'s subparsers recursively. Every leaf parser's defaults include a callable `func`.
  - `test_store_routing_unchanged`: run `cli.main` with a temp `ONIGIRI_HOME` that has no store.
    - `doctor` and `eval candidates` must not create `onigiri.db`.
    - Seed a store, then check that `context`, `exceptions`, `rollup` and `history` open it read-only. The existing read-only tests may already pin this; reuse them and note that.
  - `test_cli_imports_cleanly_in_any_order`: run `subprocess.run([sys.executable, "-c", "import onigiri.cli"])` and `[... "import onigiri.evaluation; import onigiri.cli"]`, each with a temp `ONIGIRI_HOME`. Both exit 0.
- [ ] **Docs:** `rg -n "cli\.py" README.md AGENTS.md CLAUDE.md docs/*.md` (not `docs/superpowers/` history). Update any path that now lives in `src/onigiri/cli/`.
- [ ] **Verify:**
  - `uv run pytest -q` passes.
  - Regenerate the full help snapshot with the same command list as the baseline. Every subcommand's own `--help` is byte-identical. The top-level `oni --help` differs only in subcommand order.
  - `wc -l src/onigiri/cli/*.py`: every file is under 300 lines, or say why one isn't.
- [ ] Commit with the message `refactor(cli): route every command through argparse handlers`.
