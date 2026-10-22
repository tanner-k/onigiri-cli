"""``oni doctor`` and ``oni backup``: store-free; ``main`` routes them before the store opens."""

from __future__ import annotations

import argparse

from onigiri import config, db, diagnostics
from onigiri.cli.common import _emit, _emit_error


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    doctor = sub.add_parser("doctor", parents=[common],
                            help="report installation, store, and repository diagnostics")
    doctor.set_defaults(func=_doctor)

    backup = sub.add_parser("backup", parents=[common],
                            help="copy and validate the store at a new path")
    backup.add_argument("destination", help="new SQLite backup destination")
    backup.set_defaults(func=_backup)


def _doctor(args: argparse.Namespace) -> int:
    report = diagnostics.report()
    _emit(report, args.json, "\n".join([
        f"executable: {report['executable']['path'] or 'not found'}",
        f"package: {report['package']['path']} ({report['package']['version'] or 'unknown'})",
        f"checkout: {report['checkout']['path']}",
        f"store: {report['store']['path']} ({report['store']['status']})",
    ]))
    return 0


def _backup(args: argparse.Namespace) -> int:
    try:
        report = db.backup(config.home() / "onigiri.db", args.destination)
    except ValueError as exc:
        _emit_error(exc, args.json)
        return 2
    _emit(report, args.json, "\n".join([
        f"backup: {report['destination']}",
        f"keys: {report['keys']}",
        f"links: {report['links']}",
        f"evidence: {report['evidence']}",
        f"events: {report['events']}",
    ]))
    return 0
