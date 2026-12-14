"""``oni brief``, ``digest``, ``install-agents``, ``export`` and the ``serve`` commands."""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import pathlib
import sqlite3
import sys
from typing import Any

from onigiri import agents, brief, config, export, ics, keys
from onigiri.cli.common import _d, _emit, _emit_error, _summary
from onigiri.models import Item


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    br = sub.add_parser("brief", parents=[common], help="morning brief")
    br.add_argument("--date", help="YYYY-MM-DD; defaults to today")
    br.add_argument("--publish", action="store_true", help="save as a note")
    br.add_argument("--push", action="store_true", help="also send to ntfy")
    br.set_defaults(func=_brief)

    dg = sub.add_parser("digest", parents=[common], help="evening digest")
    dg.add_argument("--date", help="YYYY-MM-DD; defaults to today")
    dg.add_argument("--publish", action="store_true", help="save as a note")
    dg.add_argument("--push", action="store_true", help="also send to ntfy")
    dg.set_defaults(func=_digest)

    ia = sub.add_parser("install-agents", parents=[common],
                        help="render the launchd agents; --write to install them")
    ia.add_argument("--write", action="store_true",
                    help="write into ~/Library/LaunchAgents instead of printing")
    ia.add_argument("--target-dir", dest="target_dir",
                    help="where to write; defaults to ~/Library/LaunchAgents")
    ia.add_argument("--log-dir", dest="log_dir",
                    help="agent log destination; defaults to $ONIGIRI_HOME/logs")
    ia.set_defaults(func=_install_agents)

    # nargs="?" is what makes `--ics` and `--ics PATH` both work: absent leaves
    # the default None, present-without-a-value gives the const "", and "" means
    # "use the default path". Two flags instead of four. `--md` follows the same
    # shape, so one `export` carries both projections.
    ex = sub.add_parser("export", parents=[common], help="write derived artifacts")
    ex.add_argument("--md", nargs="?", const="", default=None, metavar="DIR",
                    help="write the markdown projection; DIR defaults to"
                         " $ONIGIRI_HOME/export")
    ex.add_argument("--commit", action="store_true",
                    help="git-commit the markdown destination after writing")
    ex.add_argument("--ics", nargs="?", const="", default=None, metavar="PATH",
                    help="write the calendar; PATH defaults to $ONIGIRI_HOME/calendar.ics")
    ex.set_defaults(func=_export)

    sv = sub.add_parser("serve-ics", parents=[common], help="serve the calendar on loopback")
    sv.add_argument("--port", type=int, help="defaults to [ics].port in config.toml")
    sv.set_defaults(func=_serve_ics)

    web = sub.add_parser("serve", parents=[common], help="the web UI, loopback only")
    web.add_argument("--port", type=int, default=8766)
    web.set_defaults(func=_serve)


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


def _summarized(report: Any) -> dict[str, Any]:
    """``_d(report)`` with every item list cut down to summaries."""
    out = _d(report)
    for f in dataclasses.fields(report):
        rows = getattr(report, f.name)
        if isinstance(rows, tuple) and rows and isinstance(rows[0], Item):
            out[f.name] = [_summary(i) for i in rows]
    return out


def _brief(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    if args.push and not args.publish:
        _emit_error("--push needs --publish", j)
        return 2
    snapshot = brief.build_brief(conn, at=_day_start(args.date))
    text = brief.render_brief(snapshot)
    note = push = None
    if args.publish:
        note, push = brief.publish(
            conn, title=f"Brief {snapshot.date}", body=text, kind="brief",
            push=args.push, actor=args.actor, at=snapshot.at,
        )
    if push is not None and not push.ok and not j:
        # The failure is already an event and shows up in tonight's
        # digest — that path stays silent, by spec, for the unattended
        # job. An interactive user should not wait eleven hours to learn
        # their push is broken.
        print(f"warning: push failed: {push.error}", file=sys.stderr)
    _emit(
        {"brief": _summarized(snapshot), "note": _d(note), "push": _d(push)}, j, text
    )
    return 0


def _digest(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    if args.push and not args.publish:
        _emit_error("--push needs --publish", j)
        return 2
    summary = brief.build_digest(conn, at=_day_start(args.date))
    text = brief.render_digest(summary)
    note = push = None
    if args.publish:
        note, push = brief.publish(
            conn, title=f"Digest {summary.date}", body=text, kind="digest",
            push=args.push, actor=args.actor, at=summary.at,
        )
    if push is not None and not push.ok and not j:
        print(f"warning: push failed: {push.error}", file=sys.stderr)
    _emit(
        {"digest": _summarized(summary), "note": _d(note), "push": _d(push)}, j, text
    )
    return 0


def _install_agents(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    target_dir = (
        pathlib.Path(args.target_dir) if args.target_dir
        else agents.default_target_dir()
    )
    log_dir = (
        pathlib.Path(args.log_dir) if args.log_dir
        else agents.default_log_dir()
    )
    try:
        executable = agents.oni_path()
    except FileNotFoundError as exc:
        _emit_error(exc, j)
        return 2
    planned = agents.install(
        executable=executable, log_dir=log_dir,
        target_dir=target_dir, write=args.write,
    )
    paths = [str(path) for path, _ in planned]
    if args.write:
        _emit(paths, j, "\n".join(paths))
        print(
            "load them with:\n"
            + "\n".join(f"  launchctl bootstrap gui/$UID {p}" for p in paths),
            file=sys.stderr,
        )
    else:
        rendered = "\n\n".join(
            f"# {path}\n{data.decode('utf-8')}" for path, data in planned
        )
        _emit(paths, j, rendered)
    return 0


def _export(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    # One subcommand, two independent projections: --md and --ics are
    # each optional and may be given together.
    if args.commit and args.md is None:
        _emit_error("--commit needs --md", j)
        return 2
    if args.md is None and args.ics is None:
        _emit_error("nothing to export; pass --md or --ics", j)
        return 2
    written: list[str] = []
    if args.md is not None:
        directory = pathlib.Path(args.md) if args.md else export.default_dir()
        written += [str(p) for p in export.write_markdown(conn, directory)]
        if args.commit:
            # Only the default directory (args.md == "") gets an
            # unrequested `git init` — it is Onigiri's own, so nothing
            # else could have set up a repo there. A user-supplied DIR
            # is theirs; git_commit's existing error stays correct for it.
            if not args.md and not (directory / ".git").exists():
                export.git_init(directory)
            sha = export.git_commit(directory, message=f"export {keys.now()[:10]}")
            print(sha or "nothing to commit", file=sys.stderr)
    if args.ics is not None:
        written.append(str(ics.write(conn, args.ics or None)))
    _emit(written, j, "\n".join(written))
    return 0


def _serve_ics(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    port = args.port if args.port is not None else config.load().ics_port
    server = ics.serve(db_path=config.db_path(), port=port)
    host, bound = server.server_address[:2]
    print(f"serving http://{host}:{bound}{ics.CALENDAR_PATH}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _serve(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    from onigiri.web import app as web_app

    print(f"http://127.0.0.1:{args.port}/", file=sys.stderr)
    web_app.serve(port=args.port)
    return 0
