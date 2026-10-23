"""Helpers shared by more than one command family: argparse types, emit, record refs."""

from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
import sqlite3
import sys
from collections.abc import Callable
from typing import Any

from onigiri import links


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
