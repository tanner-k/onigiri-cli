"""The ``oni`` command line — the agent-facing surface.

Every command accepts ``--json`` so an agent gets structured output in one call,
and ``--actor`` so mutations are attributed. Exit codes: 0 success, 1 nothing
found, 2 user error.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import shlex
import sqlite3
import sys
from typing import Any

from onigiri import (
    agents, ci, config, db, docs, items, junit, links, query, repos, runner, search,
)
from onigiri.models import Item, Repo


def _emit(payload: Any, as_json: bool, human: str) -> None:
    print(json.dumps(payload, indent=2) if as_json else human)


def _d(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if isinstance(obj, list):
        return [_d(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _d(v) for k, v in obj.items()}
    return obj


def _line(it: Item) -> str:
    test = f" [{it.test_status}]" if it.test_status != "none" else ""
    return f"{it.key:<12} {it.kind:<8} {it.status:<8}{test} {it.title}"


def _repo_line(r: Repo) -> str:
    return f"{r.id:<4} {r.identity:<50} {r.path}"


def _check_target(
    conn: sqlite3.Connection, repo_ident: str | None, target: str
) -> str | None:
    """Validate a target before it is written, running the repo's dry-run.

    Returns:
        A warning to print to stderr, or None when the target was fully checked.

    Raises:
        runner.TargetError: the target is unsafe or escapes the repo.
        ValueError: the repo's ``collect`` command says no such test exists.
        repos.ConfigError: the repo has no readable ``.onigiri.toml``.
        KeyError: ``repo_ident`` matches no registered repo.
    """
    if repo_ident is None:
        runner.validate_target(target)
        return f"{target!r} stored without a repo — containment unchecked"

    repo = repos.require_repo(conn, repo_ident)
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

    # ponytail: stub subcommands registered here; implemented by other tasks
    sub.add_parser("brief", parents=[common], help="morning brief (implemented by Task 3)")
    sub.add_parser("digest", parents=[common], help="evening digest (implemented by Task 4)")
    sub.add_parser("export", parents=[common], help="export (implemented by Task 5)")
    sub.add_parser("serve-ics", parents=[common], help="serve ICS (implemented by Task 6)")

    ia = sub.add_parser("install-agents", parents=[common],
                        help="render the launchd agents; --write to install them")
    ia.add_argument("--write", action="store_true",
                    help="write into ~/Library/LaunchAgents instead of printing")
    ia.add_argument("--target-dir", dest="target_dir",
                    help="where to write; defaults to ~/Library/LaunchAgents")
    ia.add_argument("--log-dir", dest="log_dir",
                    help="agent log destination; defaults to $ONIGIRI_HOME/logs")

    sub.add_parser("triage", parents=[common], help="everything unfiled")
    return p


def _dispatch(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    match args.cmd:
        case "add":
            warning = None
            repo_row = repos.require_repo(conn, args.repo) if args.repo else None
            if args.test:
                warning = _check_target(conn, args.repo, args.test)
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
                                     test_status=args.test_status, under=args.under)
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
            repo_id = repos.require_repo(conn, args.repo).id if args.repo else None
            if args.test_target:
                warning = _check_target(conn, args.repo or args.key, args.test_target)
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
        case "brief" | "digest" | "export" | "serve-ics":
            # ponytail: stub implementations; real versions in other tasks
            print(f"error: {args.cmd} is not yet implemented", file=sys.stderr)
            return 2
        case "install-agents":
            import pathlib
            target_dir = (
                pathlib.Path(args.target_dir) if args.target_dir
                else agents.default_target_dir()
            )
            log_dir = (
                pathlib.Path(args.log_dir) if args.log_dir
                else agents.default_log_dir()
            )
            planned = agents.install(
                executable=agents.oni_path(), log_dir=log_dir,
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
    except (KeyError, ValueError, FileNotFoundError, sqlite3.IntegrityError,
            repos.ConfigError, items.DoneGateError, junit.JUnitError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()


def run() -> None:
    """Console-script wrapper."""
    raise SystemExit(main())
