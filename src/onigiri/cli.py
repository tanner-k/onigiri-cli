"""The ``oni`` command line — the agent-facing surface.

Every command accepts ``--json`` so an agent gets structured output in one call,
and ``--actor`` so mutations are attributed. Exit codes: 0 success, 1 nothing
found, 2 user error.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
import pathlib
import shlex
import sqlite3
import sys
from typing import Any

from onigiri import (
    agents, brief, capture, ci, config, db, docs, export, ics, items, junit, keys,
    labels, links, query, repos, runner, search, transcribe,
)
from onigiri.models import Item, Repo


def _emit(payload: Any, as_json: bool, human: str) -> None:
    print(json.dumps(payload, indent=2) if as_json else human)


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


def _repo_line(r: Repo) -> str:
    return f"{r.id:<4} {r.identity:<50} {r.path}"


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


def _check_target(
    conn: sqlite3.Connection, repo: Repo | None, target: str
) -> str | None:
    """Validate a target before it is written, running the repo's dry-run.

    Takes a resolved repo rather than an identifier so each caller decides how
    to find one. An explicit ``--repo`` that matches nothing is a typo and must
    raise; a repo merely inherited from an ancestor may legitimately be absent,
    and only degrades the check.

    Returns:
        A warning to print to stderr, or None when the target was fully checked.

    Raises:
        runner.TargetError: the target is unsafe or escapes the repo.
        ValueError: the repo's ``collect`` command says no such test exists.
        repos.ConfigError: the repo has no readable ``.onigiri.toml``.
    """
    if repo is None:
        runner.validate_target(target)
        return f"{target!r} stored without a repo — containment unchecked"

    runner.validate_target(target, repo.path)
    cfg = repos.load_config(repo)
    if not cfg.collect:
        return (
            f"repo {repo.identity} has no [commands].collect;"
            f" {target!r} stored unvalidated"
        )
    run = runner.run_test(repo.path, cfg.collect, target, timeout=cfg.timeout)
    if run.status != "green":
        detail = (run.stderr or run.stdout).strip().splitlines()
        tail = detail[-1] if detail else "no output"
        raise ValueError(f"collect found no test {target!r} in {repo.identity}: {tail}")
    return None


def _build_parser() -> argparse.ArgumentParser:
    # A shared parent so --json/--actor work both before AND after the
    # subcommand (`oni --json show X` and `oni show X --json` both work).
    # A subparser does not inherit its parent's options — argparse requires
    # each one to declare them itself, hence `parents=[common]` everywhere.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="structured output")
    common.add_argument("--actor", default="human", help="who is making this change")

    p = argparse.ArgumentParser(
        prog="oni", description="Local-first agent-native planning", parents=[common]
    )
    sub = p.add_subparsers(dest="cmd")

    add = sub.add_parser("add", parents=[common], help="create an item")
    add.add_argument("--kind", required=True, choices=items.KINDS)
    add.add_argument("--title", required=True)
    add.add_argument("--parent")
    add.add_argument("--repo", help="registered repo this item's test lives in")
    add.add_argument("--slug", help="project key prefix, when there is no parent")
    add.add_argument("--body", default="")
    add.add_argument("--type")
    add.add_argument("--test")
    add.add_argument("--due")
    add.add_argument("--priority", type=int, default=0)

    show = sub.add_parser("show", parents=[common], help="one item")
    show.add_argument("key")
    show.add_argument("--children", action="store_true")

    ls = sub.add_parser("ls", parents=[common], help="filtered list")
    ls.add_argument("--status")
    ls.add_argument("--kind", choices=items.KINDS)
    ls.add_argument("--test", dest="test_status", choices=("none", "red", "green"))
    ls.add_argument("--under")
    ls.add_argument("--label")

    tree = sub.add_parser("tree", parents=[common], help="indented subtree")
    tree.add_argument("key")
    tree.add_argument("--depth", type=int)

    nxt = sub.add_parser("next", parents=[common], help="highest-priority actionable item")
    nxt.add_argument("--kind", choices=items.KINDS)
    nxt.add_argument("--under")

    st = sub.add_parser("set", parents=[common], help="update fields")
    st.add_argument("key")
    st.add_argument("--title")
    st.add_argument("--body")
    st.add_argument("--status")
    st.add_argument("--priority", type=int)
    st.add_argument("--test-target", dest="test_target")
    st.add_argument("--repo", help="attach this item to a registered repo")
    st.add_argument("--force", action="store_true",
                    help="close a task whose test is not green (requires --reason)")
    st.add_argument("--reason", help="why the test gate was overridden")
    st.add_argument("--due")

    mv = sub.add_parser("mv", parents=[common], help="reparent an item")
    mv.add_argument("key")
    mv.add_argument("--parent", default=None)

    se = sub.add_parser("search", parents=[common], help="full-text search")
    se.add_argument("query")
    se.add_argument("--items-only", action="store_true")
    se.add_argument("--notes-only", action="store_true")

    note = sub.add_parser("note", parents=[common], help="notes").add_subparsers(
        dest="sub", required=True
    )
    nn = note.add_parser("new", parents=[common])
    nn.add_argument("--title", required=True)
    nn.add_argument("--body", default="")
    nn.add_argument("--kind")

    goal = sub.add_parser("goal", parents=[common], help="goals").add_subparsers(
        dest="sub", required=True
    )
    gn = goal.add_parser("new", parents=[common])
    gn.add_argument("--title", required=True)
    gn.add_argument("--body", default="")
    gn.add_argument("--measure")
    gn.add_argument("--target")

    ln = sub.add_parser("link", parents=[common], help="link two records")
    ln.add_argument("src")
    ln.add_argument("predicate", choices=links.PREDICATES)
    ln.add_argument("dst")

    lf = sub.add_parser("links", parents=[common], help="links touching a record")
    lf.add_argument("ident")
    lf.add_argument("--predicate", choices=links.PREDICATES)

    # No parents=[common]: a subparser's own --json default would clobber the
    # global one. Label uses REMAINDER, which consumes all tokens after ident,
    # so the subparser cannot inherit --json without breaking global flag parsing.
    lab = sub.add_parser(
        "label",
        help="attach or remove labels: oni label AUTH-1 +bug -wip")
    lab.add_argument("ident", help="item key or note slug")
    lab.add_argument("changes", nargs=argparse.REMAINDER, metavar="+NAME|-NAME")

    # No parents=[common]: a subparser's own --json default would clobber the
    # global one, and `oni --json test KEY` is how an agent calls this.
    te = sub.add_parser("test", help="run one item's test and record the result")
    te.add_argument("key")
    te.add_argument("--repo", help="override the repo resolved from the item")

    repo = sub.add_parser("repo", help="managed repositories")
    repo_sub = repo.add_subparsers(dest="sub", required=True)
    ra = repo_sub.add_parser("add", help="register a repo")
    ra.add_argument("path")
    repo_sub.add_parser("ls", help="list registered repos")

    sc = sub.add_parser("sync-ci", help="pull the latest CI results onto items")
    sc.add_argument("repo", help="repo identity, path, directory name, or item key")
    sc.add_argument("--branch", help="restrict to the latest run on this branch")
    sc.add_argument("--artifact", default=ci.ARTIFACT_NAME,
                    help=f"JUnit artifact name (default: {ci.ARTIFACT_NAME})")

    br = sub.add_parser("brief", parents=[common], help="morning brief")
    br.add_argument("--date", help="YYYY-MM-DD; defaults to today")
    br.add_argument("--push", action="store_true", help="also send to ntfy")

    dg = sub.add_parser("digest", parents=[common], help="evening digest")
    dg.add_argument("--date", help="YYYY-MM-DD; defaults to today")
    dg.add_argument("--push", action="store_true", help="also send to ntfy")
    ia = sub.add_parser("install-agents", parents=[common],
                        help="render the launchd agents; --write to install them")
    ia.add_argument("--write", action="store_true",
                    help="write into ~/Library/LaunchAgents instead of printing")
    ia.add_argument("--target-dir", dest="target_dir",
                    help="where to write; defaults to ~/Library/LaunchAgents")
    ia.add_argument("--log-dir", dest="log_dir",
                    help="agent log destination; defaults to $ONIGIRI_HOME/logs")

    sub.add_parser("triage", parents=[common], help="everything unfiled")

    cap = sub.add_parser(
        "capture", parents=[common],
        help="voice memo to unfiled rows; records from the mic with no FILE")
    cap.add_argument("file", nargs="?", help="audio file; omit to record")

    sub.add_parser("doctor", parents=[common],
                   help="what is installed, what is missing")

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


def _doctor(as_json: bool) -> int:
    """Report what a voice capture would need and whether it is here."""
    settings = config.load()
    voice = settings.voice
    resolved = transcribe.available(voice.transcribe)
    recorder = transcribe.available(voice.record)
    known = voice.backend in transcribe.READERS
    report = {
        "home": str(config.home()),
        "database": str(config.db_path()),
        "config": str(config.config_path()),
        "transcribe": {
            "backend": voice.backend,
            "known": known,
            "command": voice.transcribe,
            "path": resolved,
            "available": resolved is not None,
        },
        "record": {
            "command": voice.record,
            "path": recorder,
            "available": recorder is not None,
        },
    }
    if as_json:
        _emit(report, True, "")
    else:
        for label, block in (("transcribe", report["transcribe"]),
                             ("record", report["record"])):
            mark = "ok " if block["available"] else "MISSING"
            print(f"{mark} {label}: {block['path'] or block['command']}")
        if not known:
            print(f"MISSING backend: {voice.backend!r} is not a known reader")
    return 0 if (known and report["transcribe"]["available"]) else 1


def _capture(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    voice = config.load().voice
    if args.file:
        audio = pathlib.Path(args.file)
    else:
        stamp = keys.now().replace(":", "-")
        audio = capture.record(
            config.home() / "inbox" / f"{stamp}.wav", voice=voice)
    result = capture.capture(
        conn, audio, voice=voice, actor=args.actor,
        transcriber=transcribe.transcribe,
    )
    _emit(
        _d(result),
        args.json,
        f"{result.kind}: {len(result.item_keys)} item(s), note {result.note_slug}",
    )
    return 0


def _dispatch(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    match args.cmd:
        case "add":
            warning = None
            repo_row = repos.require_repo(conn, args.repo) if args.repo else None
            if args.test:
                # Two jobs, deliberately not one variable: `repo_row` is what
                # gets attached below, while validation may borrow a repo from
                # the parent's chain — the ordinary case, since repos are
                # attached at the project and targets are written on tasks.
                warning = _check_target(
                    conn,
                    repo_row or (repos.repo_for_item(conn, args.parent)
                                 if args.parent else None),
                    args.test,
                )
            it = items.create_item(
                conn, kind=args.kind, title=args.title, parent_key=args.parent,
                project_slug=args.slug, body=args.body, type=args.type,
                test_target=args.test, due=args.due, priority=args.priority,
                actor=args.actor,
            )
            if repo_row is not None:
                it = items.update_item(conn, it.key, repo_id=repo_row.id,
                                       actor=args.actor)
            if warning:
                print(f"warning: {warning}", file=sys.stderr)
            _emit(_d(it), j, _line(it))
        case "show":
            it = items.require_item(conn, args.key)
            if args.children:
                kids = items.children(conn, args.key)
                _emit({"item": _d(it), "children": _d(kids)}, j,
                      "\n".join([_line(it), *(f"  {_line(k)}" for k in kids)]))
            else:
                _emit(_d(it), j, _line(it))
        case "ls":
            found = query.list_items(conn, status=args.status, kind=args.kind,
                                     test_status=args.test_status, under=args.under,
                                     label=args.label)
            _emit(_d(found), j, "\n".join(_line(i) for i in found))
        case "tree":
            rows = query.tree(conn, args.key, args.depth)
            _emit([{"depth": d, **_d(i)} for d, i in rows], j,
                  "\n".join(f"{'  ' * d}{_line(i)}" for d, i in rows))
        case "next":
            it = query.next_item(conn, kind=args.kind, under=args.under)
            if it is None:
                print("nothing actionable", file=sys.stderr)
                return 1
            _emit(_d(it), j, _line(it))
        case "set":
            warning = None
            repo_row = repos.require_repo(conn, args.repo) if args.repo else None
            repo_id = repo_row.id if repo_row else None
            if args.test_target:
                warning = _check_target(
                    conn, repo_row or repos.repo_for_item(conn, args.key), args.test_target
                )
            it = items.update_item(
                conn, args.key, title=args.title, body=args.body, status=args.status,
                priority=args.priority, test_target=args.test_target, due=args.due,
                repo_id=repo_id, force=args.force, reason=args.reason,
                actor=args.actor,
            )
            if warning:
                print(f"warning: {warning}", file=sys.stderr)
            _emit(_d(it), j, _line(it))
        case "mv":
            it = items.move_item(conn, args.key, args.parent, actor=args.actor)
            _emit(_d(it), j, _line(it))
        case "search":
            hits = search.search(conn, args.query, want_items=not args.notes_only,
                                 want_notes=not args.items_only)
            _emit(_d(hits), j,
                  "\n".join(f"{h.kind:<5} {h.ident:<14} {h.title} — {h.snippet}"
                            for h in hits))
        case "note":
            n = docs.create_note(conn, title=args.title, body=args.body,
                                 kind=args.kind, actor=args.actor)
            _emit(_d(n), j, f"{n.slug}  {n.title}")
        case "goal":
            g = docs.create_goal(conn, title=args.title, body=args.body,
                                 measure=args.measure, target=args.target,
                                 actor=args.actor)
            _emit(_d(g), j, f"{g.slug}  {g.title}")
        case "link":
            link = links.create_link(conn, args.src, args.predicate, args.dst)
            _emit(_d(link), j, f"{args.src} {args.predicate} {args.dst}")
        case "links":
            found = links.links_for(conn, args.ident, predicate=args.predicate)
            _emit(_d(found), j,
                  "\n".join(f"{x.src_type}:{x.src_id} {x.predicate} "
                            f"{x.dst_type}:{x.dst_id}" for x in found))
        case "label":
            for change in args.changes:
                if change.startswith("--"):
                    raise ValueError(
                        f"{change!r}: put global flags before the subcommand"
                        f" (oni {change} label ...) — after `label`, every argument is"
                        f" read as a +name or -name change"
                    )
                if change.startswith("+"):
                    labels.attach(conn, args.ident, change[1:], actor=args.actor)
                elif change.startswith("-"):
                    labels.detach(conn, args.ident, change[1:], actor=args.actor)
                else:
                    raise ValueError(
                        f"{change!r}: each change must start with + or -")
            current = labels.for_ident(conn, args.ident)
            _emit(_d(current), j,
                  f"{args.ident}: {' '.join(lb.name for lb in current) or '(none)'}")
            return 0
        case "test":
            it = items.require_item(conn, args.key)
            if not it.test_target:
                print(
                    f"error: {it.key} has no test target;"
                    f" set one with `oni set {it.key} --test-target ...`",
                    file=sys.stderr,
                )
                return 2
            repo = repos.require_repo(conn, args.repo or it.key)
            cfg = repos.load_config(repo)
            template = repos.require_command(repo, cfg, "test")
            outcome = runner.run_test(
                repo.path, template, it.test_target, timeout=cfg.timeout
            )
            it = items.record_test_result(conn, it.key, outcome, actor=args.actor)
            _emit(
                {"item": _d(it), "run": _d(outcome)},
                j,
                f"{outcome.status}  {it.key}  {shlex.join(outcome.argv)}"
                f"  ({outcome.duration_s:.1f}s)",
            )
            if outcome.status != "green":
                if outcome.reason:
                    # Why it is red when the exit code says otherwise. First,
                    # because it is the part the suite output cannot explain.
                    print(f"error: {outcome.reason}", file=sys.stderr)
                tail = (outcome.stderr or outcome.stdout).strip()
                if tail:
                    print(tail[-2000:], file=sys.stderr)
                # 1, not 2: the command worked, the test did not. A pre-push
                # hook wants to distinguish "failing" from "misconfigured".
                return 1
        case "repo":
            if args.sub == "add":
                r = repos.add_repo(conn, args.path)
                _emit(_d(r), j, _repo_line(r))
            else:
                found = repos.list_repos(conn)
                _emit(_d(found), j, "\n".join(_repo_line(r) for r in found))
        case "sync-ci":
            target_repo = repos.require_repo(conn, args.repo)
            updated = ci.sync(
                conn, target_repo, branch=args.branch, artifact=args.artifact,
                actor="ci",
            )
            _emit(
                [{"key": k, "test_status": s} for k, s in updated],
                j,
                "\n".join(f"{s:<6} {k}" for k, s in updated) or "nothing matched",
            )
        case "brief":
            snapshot = brief.build_brief(conn, at=_day_start(args.date))
            text = brief.render_brief(snapshot)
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
            summary = brief.build_digest(conn, at=_day_start(args.date))
            text = brief.render_digest(summary)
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
                print(f"error: {exc}", file=sys.stderr)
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
        case "triage":
            out = query.unfiled(conn)
            _emit(_d(out), j,
                  "\n".join([
                      *(f"item  {i.key:<12} {i.title}" for i in out["items"]),
                      *(f"note  {n.slug:<12} {n.title}" for n in out["notes"]),
                      *(f"goal  {g.slug:<12} {g.title}" for g in out["goals"]),
                  ]))
        case "export":
            # One subcommand, two independent projections: --md and --ics are
            # each optional and may be given together.
            if args.commit and args.md is None:
                print("error: --commit needs --md", file=sys.stderr)
                return 2
            if args.md is None and args.ics is None:
                print("error: nothing to export; pass --md or --ics", file=sys.stderr)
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
        case "capture":
            return _capture(args, conn)
        case "doctor":
            return _doctor(args.json)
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
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse calls sys.exit() directly on a parse error (e.g. an
        # invalid --status choice) instead of raising something main() can
        # catch below. Convert it back into a normal return so main() always
        # returns rather than exits — run() is the only place that exits.
        return exc.code if isinstance(exc.code, int) else 2
    if args.cmd is None:
        parser.print_help(sys.stderr)
        return 2

    conn = db.connect(config.db_path())
    try:
        db.init_schema(conn)
        return _dispatch(args, conn)
    # junit.JUnitError, not ci.CIError: CIError is a subclass of it, and an
    # unreadable report must not escape as a traceback either.
    # FileNotFoundError is deliberately absent: its one raise site
    # (agents.oni_path, for `install-agents`) catches it locally. Every other
    # FNF already becomes its own error type before it could reach here, and
    # catching it globally would silently turn the next stray `open()` — say,
    # a broken install's missing schema.sql — into a misleading "user error".
    except (KeyError, ValueError, sqlite3.IntegrityError,
            repos.ConfigError, items.DoneGateError, junit.JUnitError,
            export.ExportError, capture.CaptureError,
            transcribe.TranscribeError, labels.LabelError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()


def run() -> None:
    """Console-script wrapper."""
    raise SystemExit(main())
