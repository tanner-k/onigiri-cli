"""The ``oni`` command line — the agent-facing surface.

Every command accepts ``--json`` so an agent gets structured output in one call,
and ``--actor`` so mutations are attributed. Exit codes: 0 success, 1 nothing
found, 2 user error.
"""

from __future__ import annotations

import argparse
import pathlib
import sqlite3
import sys

from onigiri import agents, brief, config, db, diagnostics, export, ics, junit, keys, labels, repos
from onigiri import items as items_mod  # `items` below is the cli.items submodule
from onigiri.cli import context, evaluate, items, memory, notes, search, testing
from onigiri.cli.common import _d, _day_start, _emit, _emit_error, _ParseError, _Parser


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

    br = sub.add_parser("brief", parents=[common], help="morning brief")
    br.add_argument("--date", help="YYYY-MM-DD; defaults to today")
    br.add_argument("--publish", action="store_true", help="save as a note")
    br.add_argument("--push", action="store_true", help="also send to ntfy")

    dg = sub.add_parser("digest", parents=[common], help="evening digest")
    dg.add_argument("--date", help="YYYY-MM-DD; defaults to today")
    dg.add_argument("--publish", action="store_true", help="save as a note")
    dg.add_argument("--push", action="store_true", help="also send to ntfy")
    ia = sub.add_parser("install-agents", parents=[common],
                        help="render the launchd agents; --write to install them")
    ia.add_argument("--write", action="store_true",
                    help="write into ~/Library/LaunchAgents instead of printing")
    ia.add_argument("--target-dir", dest="target_dir",
                    help="where to write; defaults to ~/Library/LaunchAgents")
    ia.add_argument("--log-dir", dest="log_dir",
                    help="agent log destination; defaults to $ONIGIRI_HOME/logs")

    sub.add_parser("doctor", parents=[common],
                   help="report installation, store, and repository diagnostics")

    backup = sub.add_parser("backup", parents=[common],
                            help="copy and validate the store at a new path")
    backup.add_argument("destination", help="new SQLite backup destination")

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

    sv = sub.add_parser("serve-ics", parents=[common], help="serve the calendar on loopback")
    sv.add_argument("--port", type=int, help="defaults to [ics].port in config.toml")

    web = sub.add_parser("serve", parents=[common], help="the web UI, loopback only")
    web.add_argument("--port", type=int, default=8766)
    return p


def _dispatch(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    match args.cmd:
        case "brief":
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
                {"brief": _d(snapshot), "note": _d(note), "push": _d(push)}, j, text
            )
        case "digest":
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
                {"digest": _d(summary), "note": _d(note), "push": _d(push)}, j, text
            )
        case "install-agents":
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
        case "export":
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
        case "serve-ics":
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
        case "serve":
            from onigiri.web import app as web_app

            print(f"http://127.0.0.1:{args.port}/", file=sys.stderr)
            web_app.serve(port=args.port)
            return 0
    return 0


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

    if args.cmd == "doctor":
        report = diagnostics.report()
        _emit(report, args.json, "\n".join([
            f"executable: {report['executable']['path'] or 'not found'}",
            f"package: {report['package']['path']} ({report['package']['version'] or 'unknown'})",
            f"checkout: {report['checkout']['path']}",
            f"store: {report['store']['path']} ({report['store']['status']})",
        ]))
        return 0

    if args.cmd == "backup":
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

    if args.cmd == "eval":  # never opens the real store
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
        # Families that have moved out of _dispatch register their handler as
        # `func`; everything else still routes through the if-chain.
        handler = getattr(args, "func", None)
        return handler(args, conn) if handler else _dispatch(args, conn)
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
