"""Measuring recall: the labeled questions it is scored against, and the runs.

A question file is TOML with one ``[[question]]`` table per question. Only the
developer writes questions; this module defines the format and reads it.

A run answers each question the way an agent would, by running ``oni ... --json``
commands against a throwaway copy of a frozen snapshot store: baseline ``A``
(search, then ``next`` and ``context``), baseline ``D`` (the whole project tree
and its notes) and ``recall``. Each answer is scored on the candidate metrics and
the scores are written up as a Markdown report that lists every miss. Questions
worth asking can be suggested from the calls logged by ``oni recall``, whether a
human or an agent made them.
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import tomllib
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from onigiri import cli, config, db, docs, items, keys, memory, query

# The report lives in its own module; callers keep importing it from here.
from onigiri.evaluation_report import render_report, report_path, write_report  # noqa: F401

METHODS = ("A", "D", "recall")
#: Row kinds a recall answer is worth following with ``recall --expand``.
EXPAND_KINDS = ("epic", "story", "note")
#: Most ``--expand`` calls one recall answer may spend.
EXPAND_LIMIT = 5
REQUIRED_TEXT_KEYS = ("id", "project", "text")
OPTIONAL_KEYS = ("latest", "decision", "source")
KNOWN_KEYS = frozenset((*REQUIRED_TEXT_KEYS, "expect", *OPTIONAL_KEYS))
#: How many leading rows count for hit@5 and are listed as ``top``.
HIT_RANK = 5
#: Memory states a decision-currency answer must not contain.
WITHDRAWN = ("superseded", "rejected")


@dataclass(frozen=True, slots=True)
class Question:
    """One labeled question.

    ``expect`` holds item keys or note slugs; any one of them counts as the
    relevant epic, story or note. ``latest`` is the key of the latest relevant
    work (an item of any kind, a task included) and ``decision`` the slug of the
    current decision, when they matter. ``source`` says where the labels came
    from; it is shown beside a miss and never scored.
    """

    id: str
    project: str
    text: str
    expect: tuple[str, ...]
    latest: str | None = None
    decision: str | None = None
    source: str | None = None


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
                source=table.get("source"),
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
    for recall only: the ``--expand`` calls run up to and including the one
    that first surfaced an expected ident, ``0`` when none was needed, ``None``
    when it never appeared (and for baselines A and D). ``first_pass`` is how
    many leading ``rows`` the method returned before any ``--expand`` call.
    """

    method: str
    question: str
    commands: tuple[tuple[str, ...], ...]
    rows: tuple[Row, ...]
    chars: int
    expansions: int | None
    first_pass: int


def _require_file(snapshot: Path) -> None:
    if not snapshot.is_file():
        raise ValueError(f"snapshot does not exist: {snapshot}")


def _sha256(snapshot: Path) -> str:
    """The hex SHA-256 of the snapshot file, so a report names exactly what it measured."""
    _require_file(snapshot)
    try:
        with snapshot.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError as exc:
        raise ValueError(f"{snapshot}: {exc.strerror or exc}") from exc


@contextmanager
def snapshot_home(snapshot: Path) -> Iterator[Path]:
    """Point ``ONIGIRI_HOME`` at a throwaway copy of ``snapshot``.

    The copy is made with ``db.backup`` (the snapshot is opened read-only) and
    deleted on exit, so nothing a run writes, such as the recall log, reaches
    the snapshot. Copying a WAL-mode snapshot may leave empty ``-wal``/``-shm``
    files beside it; the main file is never changed.

    Args:
        snapshot: A store file made with ``oni backup``.

    Yields:
        The temporary home; the copy is its ``onigiri.db``.

    Raises:
        ValueError: ``snapshot`` does not exist or cannot be copied.
    """
    _require_file(snapshot)
    previous = os.environ.get("ONIGIRI_HOME")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        try:
            db.backup(snapshot, home / "onigiri.db")
        except ValueError as exc:
            raise ValueError(f"snapshot {snapshot}: {exc}") from exc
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
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        code = cli.main(argv)
    return code, out.getvalue()


@dataclass
class _Trace:
    """The commands one answer has run and the characters they printed."""

    method: str
    question: str
    commands: list[tuple[str, ...]] = field(default_factory=list)
    chars: int = 0

    def add_chars(self, count: int) -> None:
        """Count output that did not come from a command, such as a library read."""
        self.chars += count

    def run(self, argv: list[str], *, ok: tuple[int, ...] = (0,)) -> Any:
        """Run one ``oni`` command and return its parsed JSON.

        Raises:
            ValueError: the exit code is not in ``ok``; the message ends with
                the command's own error.
        """
        code, out = run_cli(argv)
        self.commands.append(tuple(argv))
        self.chars += len(out)
        if code not in ok:
            reason = _failure(out)
            raise ValueError(
                f"{self.method} {self.question}: `oni {' '.join(argv)}` exited {code}"
                + (f": {reason}" if reason else "")
            )
        return json.loads(out)


def _failure(out: str) -> str:
    """The ``error`` of a ``{"error": ...}`` stdout, else its last line."""
    try:
        parsed = json.loads(out)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict) and "error" in parsed:
        return str(parsed["error"])
    lines = out.strip().splitlines()
    return lines[-1] if lines else ""


def _row(conn: sqlite3.Connection, ident: str, kind: str) -> Row:
    """A row for ``ident``; the kind ``"item"`` (a search hit, or a blocker) is looked up."""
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
    rows.append(Row(item["key"], item["kind"]))
    packet = trace.run(["context", item["key"], "--json"])
    refs = packet["references"]
    chain = [packet["task"], *packet["ancestors"]["items"]]
    slugs = [
        *([refs["handoff"]["slug"]] if refs["handoff"] else []),
        *(i["slug"] for i in refs["decisions"]["items"]),
        *(i["slug"] for i in refs["evidence"]["items"]),
    ]
    return [
        *rows,
        *(Row(i["key"], i["kind"]) for i in chain),
        *(Row(s, "note") for s in slugs),
        # A blocker carries no kind in the context packet.
        *(_row(conn, i["key"], "item") for i in packet["incoming_blockers"]["items"]),
    ]


def _method_d(conn: sqlite3.Connection, trace: _Trace, q: Question) -> list[Row]:
    """Ceiling: the whole project tree and every note linked to the project.

    Only the tree is a CLI command; the notes are read through the library, so
    ``commands`` omits them and their output size is added to ``chars``.
    """
    rows = [Row(i["key"], i["kind"]) for i in trace.run(["tree", q.project, "--json"])]
    notes = query.list_notes(conn, project=q.project, limit=-1)
    trace.add_chars(len(json.dumps([dataclasses.asdict(n) for n in notes], indent=2)))
    return [*rows, *(Row(n.slug, "note") for n in notes)]


def _method_recall(
    conn: sqlite3.Connection, trace: _Trace, q: Question
) -> tuple[list[Row], int | None, int]:
    """``oni recall``, the live memories, and ``--expand`` until the labels show.

    Expansion follows the first ``EXPAND_LIMIT`` epic, story or note rows and
    stops once an ``expect`` ident and, when labeled, the ``latest`` ident are
    among the rows. Returns the rows, the expansions used to reach an ``expect``
    ident, and how many rows came before any expansion.
    """
    result = trace.run(["recall", q.text, "--project", q.project, "--json"])
    rows = [Row(r["ident"], r["kind"]) for r in (*result["hits"], *result["recent"])]
    if result["live_memories"] > 0:
        listing = trace.run(["memory", "ls", "--project", q.project, "--state", "live", "--json"])
        rows += [Row(m["slug"], "note") for m in listing["memories"]]
    first_pass = len(dict.fromkeys(rows))

    def has(*idents: str) -> bool:
        return any(r.ident in idents for r in rows)

    expansions = 0 if has(*q.expect) else None
    targets = [r for r in dict.fromkeys(rows) if r.kind in EXPAND_KINDS][:EXPAND_LIMIT]
    for count, target in enumerate(targets, start=1):
        if expansions is not None and (q.latest is None or has(q.latest)):
            break
        expansion = trace.run(["recall", "--expand", target.ident, "--json"])
        rows += [Row(n["ident"], n["kind"]) for n in expansion["neighbors"]]
        if expansions is None and has(*q.expect):
            expansions = count
    return rows, expansions, first_pass


def _require_snapshot_copy(conn: sqlite3.Connection) -> None:
    """Refuse a connection that is not the copy ``ONIGIRI_HOME`` names.

    ``oni`` commands run in-process against ``ONIGIRI_HOME`` and log into it, so
    a mismatch would write to whatever store that names.
    """
    main = next(row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main")
    if not main or Path(main).resolve() != (config.home() / "onigiri.db").resolve():
        raise ValueError("answer() must run inside snapshot_home on the snapshot copy")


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
        ValueError: ``method`` is unknown, ``conn`` is not the copy
            ``ONIGIRI_HOME`` names, or a command exits non-zero (except ``next``
            with nothing actionable).
    """
    _require_snapshot_copy(conn)
    if method not in METHODS:
        raise ValueError(f"unknown method {method!r}")
    trace = _Trace(method, question.id)
    expansions: int | None = None
    first_pass: int | None = None
    if method == "A":
        rows = _method_a(conn, trace, question)
    elif method == "D":
        rows = _method_d(conn, trace, question)
    else:
        rows, expansions, first_pass = _method_recall(conn, trace, question)
    unique = tuple(dict.fromkeys(rows))
    return Answer(
        method=method,
        question=question.id,
        commands=tuple(trace.commands),
        rows=unique,
        chars=trace.chars,
        expansions=expansions,
        first_pass=len(unique) if first_pass is None else first_pass,
    )


@dataclass(frozen=True, slots=True)
class Score:
    """One answer scored on the candidate metrics (none of them is a pass bar).

    ``rank`` is the 1-based position of the first expected ident among the rows
    the method returned before any ``--expand`` call (None if it was not among
    them) and ``hit_at_5`` whether that is within the first 5. ``found`` is
    whether an expected ident is anywhere in the rows, expansions included.
    ``latest`` and ``decision_current`` are None when the question has no such
    label. ``decision_returned`` is whether the labeled decision is among the
    rows at all. ``unrelated_rate`` is the share of rows from another project.
    ``top`` is the first 5 first-pass row idents, for listing misses, and
    ``withdrawn`` the superseded or rejected memories of the project among the
    rows (only looked for when the question labels a decision).
    """

    question: str
    method: str
    hit_at_5: bool
    found: bool
    rank: int | None
    latest: bool | None
    decision_current: bool | None
    decision_returned: bool | None
    unrelated_rate: float
    chars: int
    expansions: int | None
    top: tuple[str, ...]
    withdrawn: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Run:
    """Every score from one run, with the questions and inputs behind them.

    ``labels`` are the questions, ``questions_file`` the file they came from and
    ``snapshot_sha256`` the digest of the snapshot file, taken before it was copied.
    """

    snapshot: str
    questions: int
    scores: tuple[Score, ...]
    at: str
    labels: tuple[Question, ...]
    questions_file: str
    snapshot_sha256: str


def _withdrawn(conn: sqlite3.Connection, row: Row, project: str) -> bool:
    """Whether ``row`` is a superseded or rejected memory note of ``project``."""
    if row.kind != "note":
        return False
    found = memory.get(conn, row.ident)
    return found is not None and found.state in WITHDRAWN and _in_project(conn, row, project)


def _in_project(conn: sqlite3.Connection, row: Row, project: str) -> bool:
    """An item belongs by its path root, a note by ``query.related_to_project``."""
    if row.kind == "note":
        note = docs.get_note(conn, row.ident)
        return note is not None and query.related_to_project(conn, "note", note.id, project)
    item = items.get_item(conn, row.ident)
    return item is not None and item.path.split("/")[0] == project


def check_labels(conn: sqlite3.Connection, questions: list[Question]) -> None:
    """Check that every project and label a question names can be reached.

    Args:
        conn: A connection to the snapshot copy.
        questions: The questions to check.

    Raises:
        KeyError: a question's project does not exist.
        ValueError: a project is not a project, an ``expect``, ``latest`` or
            ``decision`` ident is neither an item key nor a note slug or is not
            in the question's project, or a ``decision`` is not a current memory.
    """
    for q in questions:
        query.require_project(conn, q.project)
        named = (*q.expect, *(i for i in (q.latest, q.decision) if i is not None))
        for ident in named:
            item = items.get_item(conn, ident)
            if item is None and docs.get_note(conn, ident) is None:
                raise ValueError(f"question {q.id!r}: {ident!r} is not in the snapshot")
            row = Row(ident, "note" if item is None else item.kind)
            if not _in_project(conn, row, q.project):
                raise ValueError(f"question {q.id!r}: {ident!r} is not in project {q.project}")
        if q.decision is not None:
            found = memory.get(conn, q.decision)
            if found is None:
                raise ValueError(f"question {q.id!r}: {q.decision!r} is not a decision memory")
            if found.state != "current":
                raise ValueError(f"question {q.id!r}: {q.decision!r} is not a current decision")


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
        The score. ``hit_at_5`` and ``rank`` look only at the rows before any
        ``--expand`` call. ``decision_current`` needs the labeled decision among
        the rows and no superseded or rejected memory of the question's project.
    """
    idents = [row.ident for row in answer.rows]
    expected = set(question.expect)
    first_pass = idents[: answer.first_pass]
    rank = next((n for n, ident in enumerate(first_pass, start=1) if ident in expected), None)
    withdrawn: tuple[str, ...] = ()
    returned = decision = None
    if question.decision is not None:
        withdrawn = tuple(
            row.ident for row in answer.rows if _withdrawn(conn, row, question.project)
        )
        returned = question.decision in idents
        decision = returned and not withdrawn
    return Score(
        question=question.id,
        method=answer.method,
        hit_at_5=rank is not None and rank <= HIT_RANK,
        found=any(ident in expected for ident in idents),
        rank=rank,
        latest=None if question.latest is None else question.latest in idents,
        decision_current=decision,
        decision_returned=returned,
        unrelated_rate=_unrelated_rate(conn, answer.rows, question.project),
        chars=answer.chars,
        expansions=answer.expansions,
        top=tuple(first_pass[:HIT_RANK]),
        withdrawn=withdrawn,
    )


def _open_copy(path: Path, snapshot: Path) -> sqlite3.Connection:
    """Open the copy and bring it to the current schema, as ``oni`` would on first use."""
    conn: sqlite3.Connection | None = None
    try:
        conn = db.connect(path)
        db.init_schema(conn)
    except (RuntimeError, sqlite3.Error) as exc:
        if conn is not None:
            conn.close()
        raise ValueError(f"snapshot {snapshot}: {exc}") from exc
    return conn


def run(
    snapshot: Path, questions: list[Question], *, questions_file: str = "", at: str | None = None
) -> Run:
    """Answer and score every question with every method on a copy of ``snapshot``.

    Args:
        snapshot: A store file made with ``oni backup``; it is never written.
        questions: The labeled questions.
        questions_file: The file they were read from, recorded for the report.
        at: The run time, ``YYYY-MM-DDTHH:MM:SS``; default now.

    Returns:
        The scores, question by question, each in ``METHODS`` order.

    Raises:
        KeyError: a question's project does not exist.
        ValueError: ``snapshot`` does not exist or cannot be opened as a current
            store, a label is not in it, or a command a method runs fails.
    """
    digest = _sha256(snapshot)
    with snapshot_home(snapshot) as home:
        conn = _open_copy(home / "onigiri.db", snapshot)
        try:
            check_labels(conn, questions)
            scores = tuple(
                score(conn, q, answer(conn, method, q)) for q in questions for method in METHODS
            )
        finally:
            conn.close()
    return Run(
        snapshot=str(snapshot.resolve()),
        questions=len(questions),
        scores=scores,
        at=keys.now() if at is None else at,
        labels=tuple(questions),
        questions_file=questions_file,
        snapshot_sha256=digest,
    )


#: Most candidate questions ``candidates`` may be asked for.
CANDIDATE_LIMIT = 200


@dataclass(frozen=True, slots=True)
class Candidate:
    """A query from the calls ``oni recall`` logged, as a starting point for a question.

    Humans and agents both make those calls. ``calls`` is how many logged calls
    asked it, ``last`` the time of the latest one and ``returned`` the idents
    that latest call returned.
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
    sql = (
        "SELECT project, query, ts, returned FROM recall_log"
        " WHERE mode = 'recall' AND project IS NOT NULL"
        " AND query IS NOT NULL AND trim(query) != ''"
    )
    if project is not None:
        sql += " AND project = ?"
    calls: Counter[tuple[str, str]] = Counter()
    latest: dict[tuple[str, str], tuple[str, str]] = {}
    for row in conn.execute(sql + " ORDER BY id DESC", () if project is None else (project,)):
        text = " ".join(row["query"].split())  # SQL trims spaces only, not tabs or newlines
        if not text:
            continue
        group = (row["project"], text)
        calls[group] += 1
        latest.setdefault(group, (row["ts"], row["returned"]))  # newest first: the latest call
    found = [
        Candidate(p, text, calls[(p, text)], ts, tuple(json.loads(returned)))
        for (p, text), (ts, returned) in latest.items()
    ]
    return sorted(found, key=lambda c: (c.calls, c.last), reverse=True)[:limit]
