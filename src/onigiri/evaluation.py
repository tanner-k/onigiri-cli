"""Measuring recall: the labeled questions it is scored against, and the runs.

A question file is TOML with one ``[[question]]`` table per question. Only the
developer writes questions; this module defines the format and reads it.

A run answers each question the way an agent would, by running ``oni ... --json``
commands against a throwaway copy of a frozen snapshot store: baseline ``A``
(search, then ``next`` and ``context``), baseline ``D`` (the whole project tree
and its notes) and ``recall``.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import sqlite3
import tempfile
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from onigiri import cli, db, query

METHODS = ("A", "D", "recall")
#: Row kinds a recall answer is worth following with ``recall --expand``.
EXPAND_KINDS = ("epic", "story", "note")
#: Most ``--expand`` calls one recall answer may spend.
EXPAND_LIMIT = 5
REQUIRED_TEXT_KEYS = ("id", "project", "text")
OPTIONAL_KEYS = ("latest", "decision")
KNOWN_KEYS = frozenset((*REQUIRED_TEXT_KEYS, "expect", *OPTIONAL_KEYS))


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
