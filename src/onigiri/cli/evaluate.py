"""``oni eval``: measure recall. Store-free; ``main`` routes it before the store opens."""

from __future__ import annotations

import argparse
import pathlib
import sqlite3

from onigiri import config, db, keys
from onigiri.cli.common import _bounded_int, _d, _emit, _emit_error


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    ev = sub.add_parser("eval", parents=[common], help="measure recall").add_subparsers(
        dest="sub", required=True
    )
    er = ev.add_parser("run", parents=[common],
                       help="score baselines A, D and recall on a frozen snapshot")
    er.add_argument("questions", help="TOML file of labeled questions")
    er.add_argument("--snapshot", required=True, help="store file made with `oni backup`")
    er.add_argument("--report", help="Markdown report to write; default:"
                    " docs/reports/<date>-recall-eval.md in the working directory")
    er.set_defaults(func=_eval_run)
    ec = ev.add_parser("candidates", parents=[common],
                       help="suggest questions from logged `recall` queries")
    ec.add_argument("--project", help="only this project's queries")
    ec.add_argument("--limit", type=_bounded_int(1, 200, "limit must be an integer from 1 to 200"),
                    default=50,
                    help="most candidates to return (1-200; default: 50)")
    ec.set_defaults(func=_eval_candidates)


def _eval_candidates(args: argparse.Namespace) -> int:
    """``oni eval candidates``: read the live store's recall log, never create or migrate it."""
    from onigiri import evaluation

    path = config.home() / "onigiri.db"  # unlike db_path(), creates nothing
    found: list[evaluation.Candidate] = []
    if path.is_file():
        conn: sqlite3.Connection | None = None
        try:
            conn = db.connect(path, read_only=True)
            found = evaluation.candidates(conn, project=args.project, limit=args.limit)
        except (KeyError, ValueError, sqlite3.Error) as exc:
            _emit_error(exc, args.json)
            return 2
        finally:
            if conn is not None:
                conn.close()
    lines = [
        f"{c.project:<6} {c.calls:>3}×  {c.query}  → {', '.join(c.returned[:5])}" for c in found
    ]
    _emit(_d(found), args.json, "\n".join(lines) or "No logged recall queries.")
    return 0


def _eval_run(args: argparse.Namespace) -> int:
    """``oni eval run``: score a throwaway copy of a snapshot, never the live store."""
    # Lazy: evaluation imports the cli package at the top.
    from onigiri import evaluation

    questions_file = pathlib.Path(args.questions)
    try:
        questions = evaluation.load_questions(questions_file)
        at = keys.now()
        # Refuse an existing report now, not after the run it would have recorded.
        report = evaluation.report_path(at, pathlib.Path(args.report) if args.report else None)
        result = evaluation.run(
            pathlib.Path(args.snapshot), questions,
            questions_file=str(questions_file.resolve()), at=at,
        )
        path = evaluation.write_report(result, report)
    except (KeyError, ValueError) as exc:
        _emit_error(exc, args.json)
        return 2
    _emit({"report": str(path), **_d(result)}, args.json, str(path))
    return 0
