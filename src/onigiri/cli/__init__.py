"""The ``oni`` command line — the agent-facing surface.

Every command accepts ``--json`` so an agent gets structured output in one call,
and ``--actor`` so mutations are attributed. Exit codes: 0 success, 1 nothing
found, 2 user error.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from typing import Any

from onigiri import config, db, export, junit, labels, repos
from onigiri import items as items_mod  # `items` below is the cli.items submodule
from onigiri.cli import (admin, context, evaluate, items, memory, notes, orient, reports,
                         search, testing)
from onigiri.cli.common import _d  # noqa: F401  (re-exported: tests call cli._d)
from onigiri.cli.common import _emit_error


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


def _json_requested(argv: list[str] | None) -> bool:
    tokens = sys.argv[1:] if argv is None else argv
    # label's changes use REMAINDER, so flags after the command are labels by
    # contract rather than global options (see its parser in cli/items.py).
    # Only the real subcommand counts: skip leading global options (--actor
    # takes a value) so a data value such as `search label` is not mistaken
    # for it.
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--actor":
            index += 2
        elif token == "--json" or token.startswith("--actor="):
            index += 1
        else:
            break
    if index < len(tokens) and tokens[index] == "label":
        tokens = tokens[:index]
    return "--json" in tokens


def _actor_requested(argv: list[str] | None) -> str:
    tokens = sys.argv[1:] if argv is None else argv
    actor = "human"
    for index, token in enumerate(tokens):
        if token == "--actor" and index + 1 < len(tokens):
            actor = tokens[index + 1]
        elif token.startswith("--actor="):
            actor = token.removeprefix("--actor=")
    return actor


def _build_parser() -> argparse.ArgumentParser:
    # A shared parent so --json/--actor work both before AND after the
    # subcommand (`oni --json show X` and `oni show X --json` both work).
    # A subparser does not inherit its parent's options — argparse requires
    # each one to declare them itself, hence `parents=[common]` everywhere.
    common = argparse.ArgumentParser(
        add_help=False, argument_default=argparse.SUPPRESS, allow_abbrev=False
    )
    common.add_argument("--json", action="store_true", help="structured output")
    common.add_argument("--actor", help="who is making this change")

    p = _Parser(
        prog="oni", description="Local-first agent-native planning", parents=[common]
    )
    p.set_defaults(json=False, actor="human")
    sub = p.add_subparsers(dest="cmd", parser_class=_Parser)

    items.register(sub, common)
    context.register(sub, common)
    search.register(sub, common)
    memory.register(sub, common)
    evaluate.register(sub, common)
    notes.register(sub, common)
    testing.register(sub, common)
    reports.register(sub, common)
    admin.register(sub, common)
    orient.register(sub, common)
    return p


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    _Parser.json_errors = _json_requested(argv)
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except _ParseError as exc:
        _emit_error(exc, True)
        return 2
    except SystemExit as exc:
        # argparse calls sys.exit() directly on a parse error (e.g. an
        # invalid --status choice) instead of raising something main() can
        # catch below. Convert it back into a normal return so main() always
        # returns rather than exits — run() is the only place that exits.
        return exc.code if isinstance(exc.code, int) else 2
    if args.cmd is None:
        parser.print_help(sys.stderr)
        return 2
    # Every parser level accepts the common flags, but argparse assigns an
    # absent descendant default after a present ancestor. Recover the command
    # line value once so prefix and suffix forms remain equivalent.
    args.json = _json_requested(argv)
    args.actor = _actor_requested(argv)

    # These open no store here: doctor/backup/eval never touch the real one, and
    # orient opens it itself, read-only, without creating or migrating it.
    if args.cmd in ("doctor", "backup", "eval", "orient"):
        return args.func(args)

    path = config.db_path()
    summary = args.cmd in ("brief", "digest") and not args.publish
    read_only_command = summary or args.cmd in ("context", "history", "exceptions", "rollup")
    read_only_summary = read_only_command and path.exists()
    if read_only_command and not read_only_summary:
        conn = db.connect(":memory:")
    else:
        conn = db.connect(path, read_only=read_only_summary)
    try:
        if read_only_summary:
            try:
                db.validate_schema_version(conn)
            except RuntimeError as exc:
                _emit_error(
                    f"{exc}; run a write command or `oni doctor` to see the schema state",
                    args.json,
                )
                return 2
        else:
            db.init_schema(conn)
        return args.func(args, conn)
    # junit.JUnitError, not ci.CIError: CIError is a subclass of it, and an
    # unreadable report must not escape as a traceback either.
    # FileNotFoundError is deliberately absent: its one raise site
    # (agents.oni_path, for `install-agents`) catches it locally. Every other
    # FNF already becomes its own error type before it could reach here, and
    # catching it globally would silently turn the next stray `open()` — say,
    # a broken install's missing schema.sql — into a misleading "user error".
    except (KeyError, ValueError, sqlite3.IntegrityError, repos.ConfigError,
            items_mod.DoneGateError, items_mod.ClaimError, items_mod.RevisionConflict,
            junit.JUnitError, export.ExportError,
            labels.LabelError) as exc:
        _emit_error(exc, args.json)
        return 2
    finally:
        conn.close()


def run() -> None:
    """Console-script wrapper."""
    raise SystemExit(main())
