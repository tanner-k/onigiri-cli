"""Measuring recall: the labeled questions it is scored against, and the runs.

A question file is TOML with one ``[[question]]`` table per question. Only the
developer writes questions; this module defines the format and reads it.

A run answers each question the way an agent would, by running ``oni ... --json``
commands against a throwaway copy of a frozen snapshot store: baseline ``A``
(search, then ``next`` and ``context``), baseline ``D`` (the whole project tree
and its notes) and ``recall``. Each answer is scored on the candidate metrics and
the scores are written up as a Markdown report that lists every miss. Questions
worth asking can be suggested from what agents logged when they ran ``oni recall``.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import sqlite3
import statistics
import tempfile
import tomllib
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from onigiri import cli, db, docs, items, keys, memory, query, recall

METHODS = ("A", "D", "recall")
#: Row kinds a recall answer is worth following with ``recall --expand``.
EXPAND_KINDS = ("epic", "story", "note")
#: Most ``--expand`` calls one recall answer may spend.
EXPAND_LIMIT = 5
REQUIRED_TEXT_KEYS = ("id", "project", "text")
OPTIONAL_KEYS = ("latest", "decision")
KNOWN_KEYS = frozenset((*REQUIRED_TEXT_KEYS, "expect", *OPTIONAL_KEYS))
#: How many leading rows count for hit@5 and are listed as ``top``.
HIT_RANK = 5
#: Memory states a decision-currency answer must not contain.
WITHDRAWN = ("superseded", "rejected")
#: Where ``oni eval run`` writes its report by default, relative to the working directory.
REPORT_DIR = Path("docs/reports")


@dataclass(frozen=True, slots=True)
class Question:
    """One labeled question.

    ``expect`` holds item keys or note slugs; any one of them counts as the
    relevant epic, story or note. ``latest`` is the key of the latest relevant
    work and ``decision`` the slug of the current decision, when they matter.
    """

    id: str
    project: str
    text: str
    expect: tuple[str, ...]
    latest: str | None = None
    decision: str | None = None


def _problem(table: dict[str, object]) -> str | None:
    """What is wrong with one question table, or None if it is well formed."""
    unknown = sorted(set(table) - KNOWN_KEYS)
    if unknown:
        return f"unknown key {unknown[0]!r}"
    for key in REQUIRED_TEXT_KEYS:
        value = table.get(key)
        if not isinstance(value, str) or not value.strip():
            return f"{key} must be a non-blank string"
    expect = table.get("expect")
    if not (
        isinstance(expect, list)
        and expect
        and all(isinstance(entry, str) for entry in expect)
    ):
        return "expect must be a non-empty list of strings"
    for key in OPTIONAL_KEYS:
        if key in table and not isinstance(table[key], str):
            return f"{key} must be a string"
    return None


def load_questions(path: Path) -> list[Question]:
    """Read the ``[[question]]`` tables from a TOML file.

    Args:
        path: The question file.

    Returns:
        The questions, in file order.

    Raises:
        ValueError: the file cannot be read, is not valid UTF-8 TOML, has no
            ``[[question]]`` table, or a question is malformed or repeats an
            ``id``. A file problem names the path; a question problem starts
            with its id.
    """
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    except OSError as exc:
        raise ValueError(f"{path}: {exc.strerror or exc}") from exc

    tables = raw.get("question")
    if (
        not isinstance(tables, list)
        or not tables
        or not all(isinstance(table, dict) for table in tables)
    ):
        raise ValueError(f"{path}: no [[question]] tables")

    questions: list[Question] = []
    seen: set[str] = set()
    for table in tables:
        ident = table["id"] if isinstance(table.get("id"), str) else "?"
        problem = _problem(table)
        if problem is None and ident in seen:
            problem = "duplicate id"
        if problem is not None:
            raise ValueError(f"question {ident!r}: {problem}")
        seen.add(ident)
        questions.append(
            Question(
                id=table["id"],
                project=table["project"],
                text=table["text"],
                expect=tuple(table["expect"]),
                latest=table.get("latest"),
                decision=table.get("decision"),
            )
        )
    return questions


@dataclass(frozen=True, slots=True)
class Row:
    """One record a method returned. ``kind`` is the item kind, ``"note"`` or ``"goal"``."""

    ident: str
    kind: str


@dataclass(frozen=True, slots=True)
class Answer:
    """What one method returned for one question.

    ``commands`` is every argv run, in order; ``rows`` the returned records,
    de-duplicated and in the order the agent met them; ``chars`` the summed
    length of every command's stdout, duplicates included. ``expansions`` is
    for recall only: the ``--expand`` calls run before an expected ident
    appeared, ``0`` when none was needed, ``None`` when it never appeared (and
    for baselines A and D).
    """

    method: str
    question: str
    commands: tuple[tuple[str, ...], ...]
    rows: tuple[Row, ...]
    chars: int
    expansions: int | None


@contextmanager
def snapshot_home(snapshot: Path) -> Iterator[Path]:
    """Point ``ONIGIRI_HOME`` at a throwaway copy of ``snapshot``.

    The copy is made with ``db.backup`` (the snapshot is opened read-only) and
    deleted on exit, so nothing a run writes, such as the recall log, reaches
    the snapshot.

    Args:
        snapshot: A store file made with ``oni backup``.

    Yields:
        The temporary home; the copy is its ``onigiri.db``.

    Raises:
        ValueError: ``snapshot`` does not exist or cannot be copied.
    """
    if not snapshot.is_file():
        raise ValueError(f"snapshot does not exist: {snapshot}")
    previous = os.environ.get("ONIGIRI_HOME")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        db.backup(snapshot, home / "onigiri.db")
        os.environ["ONIGIRI_HOME"] = tmp
        try:
            yield home
        finally:
            if previous is None:
                os.environ.pop("ONIGIRI_HOME", None)
            else:
                os.environ["ONIGIRI_HOME"] = previous


def run_cli(argv: list[str]) -> tuple[int, str]:
    """Run ``oni`` in-process; return its exit code and stdout. stderr is dropped."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = cli.main(argv)
    return code, out.getvalue()


@dataclass
class _Trace:
    """The commands one answer has run and the characters they printed."""

    method: str
    question: str
    commands: list[tuple[str, ...]] = field(default_factory=list)
    chars: int = 0

    def run(self, argv: list[str], *, ok: tuple[int, ...] = (0,)) -> Any:
        """Run one ``oni`` command and return its parsed JSON.

        Raises:
            ValueError: the exit code is not in ``ok``.
        """
        code, out = run_cli(argv)
        self.commands.append(tuple(argv))
        self.chars += len(out)
        if code not in ok:
            raise ValueError(
                f"{self.method} {self.question}: `oni {' '.join(argv)}` exited {code}"
            )
        return json.loads(out)


def _row(conn: sqlite3.Connection, ident: str, kind: str) -> Row:
    """A row for ``ident``; the kind ``"item"`` (a key, or a search hit) is looked up."""
    if kind == "item":
        kind = conn.execute("SELECT kind FROM item WHERE key = ?", (ident,)).fetchone()[0]
    return Row(ident, kind)


def _method_a(conn: sqlite3.Connection, trace: _Trace, q: Question) -> list[Row]:
    """Status quo: an unscoped search, then ``next`` and its ``context``."""
    rows = [_row(conn, h["ident"], h["kind"]) for h in trace.run(["search", q.text, "--json"])]
    # `next` exits 1 with `null` when nothing is actionable: no item, not an error.
    item = trace.run(["next", "--under", q.project, "--json"], ok=(0, 1))
    if item is None:
        return rows
    rows.append(_row(conn, item["key"], "item"))
    packet = trace.run(["context", item["key"], "--json"])
    refs = packet["references"]
    keys = [packet["task"]["key"], *(i["key"] for i in packet["ancestors"]["items"])]
    slugs = [
        *([refs["handoff"]["slug"]] if refs["handoff"] else []),
        *(i["slug"] for i in refs["decisions"]["items"]),
        *(i["slug"] for i in refs["evidence"]["items"]),
    ]
    blockers = [i["key"] for i in packet["incoming_blockers"]["items"]]
    return [
        *rows,
        *(_row(conn, k, "item") for k in keys),
        *(Row(s, "note") for s in slugs),
        *(_row(conn, k, "item") for k in blockers),
    ]


def _method_d(conn: sqlite3.Connection, trace: _Trace, q: Question) -> list[Row]:
    """Ceiling: the whole project tree and every note linked to the project.

    Only the tree is a CLI command; the notes are read through the library, so
    ``commands`` omits them and their output size is added to ``chars``.
    """
    rows = [_row(conn, i["key"], "item") for i in trace.run(["tree", q.project, "--json"])]
    notes = query.list_notes(conn, project=q.project, limit=-1)
    trace.chars += len(json.dumps([dataclasses.asdict(n) for n in notes], indent=2))
    return [*rows, *(Row(n.slug, "note") for n in notes)]


def _method_recall(
    conn: sqlite3.Connection, trace: _Trace, q: Question
) -> tuple[list[Row], int | None]:
    """``oni recall``, the live memories, and ``--expand`` until an expected ident shows."""
    result = trace.run(["recall", q.text, "--project", q.project, "--json"])
    rows = [Row(r["ident"], r["kind"]) for r in (*result["hits"], *result["recent"])]
    if result["live_memories"] > 0:
        listing = trace.run(["memory", "ls", "--project", q.project, "--state", "live", "--json"])
        rows += [Row(m["slug"], "note") for m in listing["memories"]]

    expected = set(q.expect)
    if any(r.ident in expected for r in rows):
        return rows, 0
    targets = [r for r in dict.fromkeys(rows) if r.kind in EXPAND_KINDS][:EXPAND_LIMIT]
    for count, target in enumerate(targets, start=1):
        expansion = trace.run(["recall", "--expand", target.ident, "--json"])
        found = [Row(n["ident"], n["kind"]) for n in expansion["neighbors"]]
        rows += found
        if any(r.ident in expected for r in found):
            return rows, count
    return rows, None


def answer(conn: sqlite3.Connection, method: str, question: Question) -> Answer:
    """Answer ``question`` the way an agent using ``method`` would.

    Run it inside ``snapshot_home``: the commands read ``ONIGIRI_HOME`` and
    ``recall`` writes its log there.

    Args:
        conn: A connection to the snapshot copy, used for row kinds and for
            baseline D's notes.
        method: One of ``METHODS``.
        question: The question to answer.

    Returns:
        The commands run, the de-duplicated rows and the output size.

    Raises:
        ValueError: ``method`` is unknown, or a command exits non-zero (except
            ``next`` with nothing actionable).
    """
    if method not in METHODS:
        raise ValueError(f"unknown method {method!r}")
    trace = _Trace(method, question.id)
    expansions: int | None = None
    if method == "A":
        rows = _method_a(conn, trace, question)
    elif method == "D":
        rows = _method_d(conn, trace, question)
    else:
        rows, expansions = _method_recall(conn, trace, question)
    return Answer(
        method=method,
        question=question.id,
        commands=tuple(trace.commands),
        rows=tuple(dict.fromkeys(rows)),
        chars=trace.chars,
        expansions=expansions,
    )


@dataclass(frozen=True, slots=True)
class Score:
    """One answer scored on the candidate metrics (none of them is a pass bar).

    ``hit_at_5`` is whether an expected ident is in the first 5 rows and
    ``found`` whether it is anywhere in them. ``latest`` and ``decision_current``
    are None when the question has no such label. ``unrelated_rate`` is the share
    of rows from another project. ``top`` is the first 5 row idents, for listing
    misses.
    """

    question: str
    method: str
    hit_at_5: bool
    found: bool
    latest: bool | None
    decision_current: bool | None
    unrelated_rate: float
    chars: int
    expansions: int | None
    top: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Run:
    """Every score from one run, with the questions behind them (``labels``)."""

    snapshot: str
    questions: int
    scores: tuple[Score, ...]
    at: str
    labels: tuple[Question, ...]


def check_labels(conn: sqlite3.Connection, questions: list[Question]) -> None:
    """Check that every project and label a question names exists in the snapshot.

    Args:
        conn: A connection to the snapshot copy.
        questions: The questions to check.

    Raises:
        KeyError: a question's project does not exist.
        ValueError: a project is not a project, an ``expect``, ``latest`` or
            ``decision`` ident is neither an item key nor a note slug, or a
            ``decision`` has no memory.
    """
    for q in questions:
        query.require_project(conn, q.project)
        named = (*q.expect, *(i for i in (q.latest, q.decision) if i is not None))
        for ident in named:
            if items.get_item(conn, ident) is None and docs.get_note(conn, ident) is None:
                raise ValueError(f"question {q.id!r}: {ident!r} is not in the snapshot")
        if q.decision is not None and memory.get(conn, q.decision) is None:
            raise ValueError(f"question {q.id!r}: {q.decision!r} is not a decision memory")


def _withdrawn(conn: sqlite3.Connection, row: Row) -> bool:
    """Whether ``row`` is a memory note that was superseded or rejected."""
    if row.kind != "note":
        return False
    found = memory.get(conn, row.ident)
    return found is not None and found.state in WITHDRAWN


def _in_project(conn: sqlite3.Connection, row: Row, project: str) -> bool:
    """An item belongs by its path root, a note by ``query.related_to_project``."""
    if row.kind == "note":
        note = docs.get_note(conn, row.ident)
        return note is not None and query.related_to_project(conn, "note", note.id, project)
    item = items.get_item(conn, row.ident)
    return item is not None and item.path.split("/")[0] == project


def _unrelated_rate(conn: sqlite3.Connection, rows: tuple[Row, ...], project: str) -> float:
    """Share of rows from another project; goals count on neither side."""
    counted = [row for row in rows if row.kind != "goal"]
    if not counted:
        return 0.0
    return sum(not _in_project(conn, row, project) for row in counted) / len(counted)


def score(conn: sqlite3.Connection, question: Question, answer: Answer) -> Score:
    """Score one answer on the candidate metrics.

    Args:
        conn: A connection to the snapshot copy.
        question: The labeled question the answer is for.
        answer: What a method returned for it.

    Returns:
        The score. ``decision_current`` needs the labeled decision among the
        rows and no memory note that is superseded or rejected.
    """
    idents = [row.ident for row in answer.rows]
    expected = set(question.expect)
    decision = None
    if question.decision is not None:
        decision = question.decision in idents and not any(
            _withdrawn(conn, row) for row in answer.rows
        )
    return Score(
        question=question.id,
        method=answer.method,
        hit_at_5=any(ident in expected for ident in idents[:HIT_RANK]),
        found=any(ident in expected for ident in idents),
        latest=None if question.latest is None else question.latest in idents,
        decision_current=decision,
        unrelated_rate=_unrelated_rate(conn, answer.rows, question.project),
        chars=answer.chars,
        expansions=answer.expansions,
        top=tuple(idents[:HIT_RANK]),
    )


def run(snapshot: Path, questions: list[Question], *, at: str | None = None) -> Run:
    """Answer and score every question with every method on a copy of ``snapshot``.

    Args:
        snapshot: A store file made with ``oni backup``; it is never written.
        questions: The labeled questions.
        at: The run time, ``YYYY-MM-DDTHH:MM:SS``; default now.

    Returns:
        The scores, question by question, each in ``METHODS`` order.

    Raises:
        KeyError: a question's project does not exist.
        ValueError: ``snapshot`` does not exist, a label is not in it, or a
            command a method runs fails.
    """
    with snapshot_home(snapshot) as home:
        conn = db.connect(home / "onigiri.db")
        try:
            check_labels(conn, questions)
            scores = tuple(
                score(conn, q, answer(conn, method, q)) for q in questions for method in METHODS
            )
        finally:
            conn.close()
    return Run(
        snapshot=str(snapshot),
        questions=len(questions),
        scores=scores,
        at=keys.now() if at is None else at,
        labels=tuple(questions),
    )


def _percent(values: list[float]) -> str:
    """The mean of ``values`` as a whole percent; ``–`` when there are none."""
    return f"{int(100 * sum(values) / len(values) + 0.5)}%" if values else "–"


def _idents(idents: tuple[str, ...]) -> str:
    return ", ".join(f"`{ident}`" for ident in idents) or "–"


def _summary_row(method: str, scores: list[Score]) -> str:
    chars = [s.chars for s in scores]
    cells = [
        method,
        _percent([float(s.hit_at_5) for s in scores]),
        _percent([float(s.found) for s in scores]),
        _percent([float(s.latest) for s in scores if s.latest is not None]),
        _percent([float(s.decision_current) for s in scores if s.decision_current is not None]),
        _percent([s.unrelated_rate for s in scores]),
        str(int(statistics.median(chars) + 0.5)),
        str(max(chars)),
    ]
    if method == "recall":
        spent = Counter(s.expansions for s in scores)
        cells.append(" · ".join(
            [*(f"{n}: {spent[n]}" for n in range(EXPAND_LIMIT + 1)), f"miss: {spent[None]}"]
        ))
    else:
        cells.append("–")
    return "| " + " | ".join(cells) + " |"


def _summary(result: Run) -> list[str]:
    rows = [
        _summary_row(method, [s for s in result.scores if s.method == method])
        for method in METHODS
        if any(s.method == method for s in result.scores)
    ]
    return [
        "## Summary",
        "",
        "| Method | hit@5 | Found | Latest | Decision current | Unrelated (mean) "
        "| Chars (median) | Chars (max) | Expansions |",
        "|---|---|---|---|---|---|---|---|---|",
        *rows,
    ]


def _per_question(result: Run) -> list[str]:
    rows = [
        f"| {s.question} | {s.method} | {'✓' if s.hit_at_5 else '✗'} | {s.chars} "
        f"| {_idents(s.top)} |"
        for s in result.scores
    ]
    return ["## Questions", "", "| Question | Method | hit@5 | Chars | Top 5 |",
            "|---|---|---|---|---|", *rows]


def _misses(result: Run) -> list[str]:
    asked = {q.id: q for q in result.labels}
    entries: list[str] = []
    for s in result.scores:
        failed = [
            name
            for name, ok in (("hit@5", s.hit_at_5), ("latest", s.latest),
                             ("decision", s.decision_current))
            if ok is False
        ]
        if not failed:
            continue
        q = asked[s.question]
        wanted = [f"any of {_idents(q.expect)}"]
        if q.latest is not None:
            wanted.append(f"latest `{q.latest}`")
        if q.decision is not None:
            wanted.append(f"decision `{q.decision}`")
        entries += [
            f"- **{s.question}** ({s.method}): {' '.join(q.text.split())}",
            f"  - missed: {', '.join(failed)}",
            f"  - expected: {'; '.join(wanted)}",
            f"  - top 5: {_idents(s.top)}",
        ]
    return ["## Misses", "", *(entries or ["No misses."])]


def render_report(result: Run) -> str:
    """The Markdown report: header, summary, every question, and every miss.

    A pure function of ``result``. It never grades a method; the pass bar is the
    developer's (ONI-54).
    """
    header = [
        "# Recall evaluation",
        "",
        f"- Snapshot: `{result.snapshot}`",
        f"- Run at: {result.at}",
        f"- Questions: {result.questions}",
        "",
        "Pass bar: not set (ONI-54).",
    ]
    sections = [header, _summary(result), _per_question(result), _misses(result)]
    return "\n\n".join("\n".join(section) for section in sections) + "\n"


def write_report(result: Run, path: Path | None = None) -> Path:
    """Write the report to ``path``, or ``docs/reports/<run date>-recall-eval.md``.

    Args:
        result: The run to report.
        path: Where to write it; missing parent directories are created.

    Returns:
        The path written.

    Raises:
        ValueError: the file already exists or cannot be written.
    """
    path = path or REPORT_DIR / f"{result.at[:10]}-recall-eval.md"
    if path.exists():
        raise ValueError(f"report already exists: {path}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_report(result), encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"{path}: {exc.strerror or exc}") from exc
    return path


#: Most candidate questions ``candidates`` may be asked for.
CANDIDATE_LIMIT = 200


@dataclass(frozen=True, slots=True)
class Candidate:
    """A recall query agents asked, as a starting point for a labeled question.

    ``calls`` is how many logged calls asked it, ``last`` the time of the latest
    one and ``returned`` the idents that latest call returned.
    """

    project: str
    query: str
    calls: int
    last: str
    returned: tuple[str, ...]


def candidates(
    conn: sqlite3.Connection, *, project: str | None = None, limit: int = 50
) -> list[Candidate]:
    """Recall queries from the log, most asked first, as question candidates.

    Calls group by project and query, with the query's whitespace collapsed and
    its case kept. ``expand`` calls and blank queries are left out.

    Args:
        conn: A connection to the store whose ``recall_log`` to read.
        project: Only this project's queries.
        limit: Most candidates to return, 1 to 200.

    Returns:
        The candidates by ``calls``, then ``last``, both descending. Empty when
        the store has no ``recall_log`` table.

    Raises:
        KeyError: ``project`` does not exist.
        ValueError: ``limit`` is out of range, or ``project`` is not a project.
    """
    if not 1 <= limit <= CANDIDATE_LIMIT:
        raise ValueError(f"limit must be an integer from 1 to {CANDIDATE_LIMIT}")
    if project is not None:
        query.require_project(conn, project)
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'recall_log'"
    ).fetchone() is None:
        return []
    calls: Counter[tuple[str, str]] = Counter()
    latest: dict[tuple[str, str], recall.RecallLogEntry] = {}
    for entry in recall.read_log(conn):  # newest first, so the first sighting is the latest
        text = " ".join((entry.query or "").split())
        if entry.mode != "recall" or entry.project is None or not text:
            continue
        if project is not None and entry.project != project:
            continue
        group = (entry.project, text)
        calls[group] += 1
        latest.setdefault(group, entry)
    found = [
        Candidate(p, text, calls[(p, text)], entry.ts, tuple(entry.returned))
        for (p, text), entry in latest.items()
    ]
    return sorted(found, key=lambda c: (c.calls, c.last), reverse=True)[:limit]
