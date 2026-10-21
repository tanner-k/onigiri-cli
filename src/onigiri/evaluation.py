"""Measuring recall: the labeled questions it is scored against.

A question file is TOML with one ``[[question]]`` table per question. Only the
developer writes questions; this module defines the format and reads it.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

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
