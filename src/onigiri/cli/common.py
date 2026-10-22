"""Helpers shared by every command family: parser plumbing, emit, and small projections."""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
import pathlib
import sqlite3
import sys
from collections.abc import Callable
from typing import Any

from onigiri import items, links
from onigiri.models import Item


class _ParseError(Exception):
    """An argparse error that can be emitted as JSON."""


class _Parser(argparse.ArgumentParser):
    json_errors = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # Abbreviated flags (`--act` for `--actor`) would parse silently, but
        # the raw-token actor scan below only recognizes the full spelling
        # and would misattribute the mutation to "human" instead. Require
        # flags in full so an abbreviation is a loud parse error instead.
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:
        if self.json_errors:
            raise _ParseError(message)
        super().error(message)


def _bounded_int(low: int, high: int, message: str) -> Callable[[str], int]:
    """An argparse ``type``: an integer in ``low``..``high``, else an error saying ``message``."""

    def parse(value: str) -> int:
        try:
            number = int(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(message) from exc
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(message)
        return number

    return parse


def _kinds(value: str) -> tuple[str, ...]:
    kinds = tuple(value.split(","))
    for kind in kinds:
        if kind not in items.KINDS:
            raise argparse.ArgumentTypeError(
                f"unknown kind {kind!r}; expected one of {', '.join(items.KINDS)}"
            )
    return kinds


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _emit(payload: Any, as_json: bool, human: str) -> str:
    """Print the JSON or human text and return it, so callers can measure it."""
    text = json.dumps(payload, indent=2) if as_json else human
    print(text)
    return text


def _emit_error(error: Exception | str, as_json: bool) -> None:
    """Emit a domain or parser error without mixing machine and human output."""
    message = error.args[0] if isinstance(error, KeyError) else str(error)
    if as_json:
        print(json.dumps({"error": message}))
    else:
        print(f"error: {error}", file=sys.stderr)


def _d(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        # Back through _d: asdict converts nested dataclasses but copies
        # everything else verbatim, so Path fields need the walk below.
        return _d(dataclasses.asdict(obj))
    if isinstance(obj, list):
        return [_d(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _d(v) for k, v in obj.items()}
    if isinstance(obj, pathlib.Path):
        return str(obj)
    return obj


def _line(it: Item) -> str:
    test = f" [{it.test_status}]" if it.test_status != "none" else ""
    return f"{it.key:<12} {it.kind:<8} {it.status:<8}{test} {it.title}"


def _day_start(date: str | None) -> str | None:
    """``YYYY-MM-DD`` to a midnight timestamp, or None for "now".

    Raises:
        ValueError: ``date`` is not a valid ISO date. ``main`` turns that into
            exit code 2.
    """
    if date is None:
        return None
    datetime.date.fromisoformat(date)
    return f"{date}T00:00:00"


def _record_ref(conn: sqlite3.Connection, ref: str) -> tuple[str, str]:
    """Resolve ``type:identifier`` or an unambiguous legacy identifier."""
    type_, separator, ident = ref.partition(":")
    if separator:
        if type_ not in links.RECORD_TYPES:
            raise ValueError(
                f"unknown record type {type_!r}; use item:, note:, or goal:"
            )
        if not ident:
            raise ValueError(f"empty identifier in record reference {ref!r}")
        links.resolve(conn, ident, type_=type_)
        return type_, ident

    matches = []
    for candidate in links.RECORD_TYPES:
        try:
            links.resolve(conn, ref, type_=candidate)
        except KeyError:
            continue
        matches.append(candidate)
    if not matches:
        raise KeyError(f"no item, note, or goal with identifier {ref!r}")
    if len(matches) > 1:
        typed = ", ".join(f"{candidate}:{ref}" for candidate in matches)
        raise ValueError(
            f"ambiguous record reference {ref!r}; use a typed reference: {typed}"
        )
    return matches[0], ref
