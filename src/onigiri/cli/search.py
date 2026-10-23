"""``oni search`` and ``oni recall``."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from typing import Any

from onigiri import items, query, recall
from onigiri import search as search_mod
from onigiri.cli.common import _bounded_int, _d, _emit


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    se = sub.add_parser("search", parents=[common], help="full-text search")
    se.add_argument("query")
    se.add_argument("--items-only", action="store_true")
    se.add_argument("--notes-only", action="store_true")
    se.add_argument("--project", help="only results under this project key")
    se.add_argument("--kind", type=_kinds, help="comma-separated item kinds, e.g. epic,story")
    se.add_argument("--raw", action="store_true",
                    help="pass QUERY to FTS5 unchanged (AND/OR/NEAR/prefix*)")
    se.set_defaults(func=_search)

    rc = sub.add_parser("recall", parents=[common],
                        help="orient in a project: related epics, stories, notes + recent work")
    rc.add_argument("query", nargs="?", help="topic words; omit for recent work only")
    rc.add_argument("--project", help="project key to recall within (required without --expand)")
    rc.add_argument("--expand", metavar="KEY",
                    help="list the records one hop from this epic, story, or note")
    rc.add_argument("--limit", default=recall.HIT_LIMIT,
                    type=_bounded_int(1, 50, "limit must be an integer from 1 to 50"),
                    help=f"most matches to return (1-50; default: {recall.HIT_LIMIT})")
    rc.set_defaults(func=_recall)


def _kinds(value: str) -> tuple[str, ...]:
    kinds = tuple(value.split(","))
    for kind in kinds:
        if kind not in items.KINDS:
            raise argparse.ArgumentTypeError(
                f"unknown kind {kind!r}; expected one of {', '.join(items.KINDS)}"
            )
    return kinds


def _log_recall(conn: sqlite3.Connection, **entry: Any) -> None:
    """Log a recall call after its output; a failure warns and never changes the exit code."""
    try:
        recall.log_call(conn, **entry)
    except sqlite3.Error as exc:
        print(f"warning: recall not logged: {exc}", file=sys.stderr)


def _search(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    if args.project is not None:
        query.require_project(conn, args.project)
    find = search_mod.search if args.raw else search_mod.search_text
    try:
        hits = find(conn, args.query, want_items=not args.notes_only,
                    want_notes=not args.items_only,
                    project=args.project, kinds=args.kind)
    except sqlite3.OperationalError as exc:
        if not args.raw:
            raise
        raise ValueError(f"invalid FTS query: {exc}") from exc
    text = "\n".join(f"{h.kind:<5} {h.ident:<14} {h.title} — {h.snippet}"
                     for h in hits)
    if not args.raw and not search_mod.terms(args.query):
        text = "No searchable words in query."
    _emit(_d(hits), j, text)
    return 0


def _recall(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    if args.expand is not None:
        if args.query is not None or args.project is not None:
            raise ValueError("--expand takes no query or --project")
        expansion = recall.expand(conn, args.expand)
        text = _emit(_d(expansion), j, recall.render_expansion(expansion))
        _log_recall(conn, mode="expand", actor=args.actor, project=None,
                    anchor=args.expand, query=None,
                    returned=list(dict.fromkeys(n.ident for n in expansion.neighbors)),
                    chars=len(text))
    else:
        if args.project is None:
            raise ValueError("recall needs --project KEY, or --expand KEY")
        result = recall.recall(conn, args.project, args.query, hit_limit=args.limit)
        text = _emit(_d(result), j, recall.render(result))
        _log_recall(conn, mode="recall", actor=args.actor, project=args.project,
                    anchor=None, query=args.query,
                    returned=list(dict.fromkeys(
                        r.ident for r in result.hits + result.recent)),
                    chars=len(text))
    return 0
