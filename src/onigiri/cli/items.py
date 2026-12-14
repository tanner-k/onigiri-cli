"""Item commands: create, read, update, claim, move and label."""

from __future__ import annotations

import argparse
import sqlite3
import sys

from onigiri import events, labels, query, repos, runner
from onigiri import items as items_mod
from onigiri.cli.common import _d, _emit, _record_ref, _summary
from onigiri.models import Item, Repo


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    add = sub.add_parser("add", parents=[common], help="create an item")
    add.add_argument("--kind", required=True, choices=items_mod.KINDS)
    add.add_argument("--title", required=True)
    add.add_argument("--parent")
    add.add_argument("--repo", help="registered repo this item's test lives in")
    add.add_argument("--slug", help="project key prefix, when there is no parent")
    add.add_argument("--body", default="")
    add.add_argument("--type")
    add.add_argument("--test")
    add.add_argument("--due")
    add.add_argument("--priority", type=int, default=0)
    add.set_defaults(func=_add)

    show = sub.add_parser("show", parents=[common], help="one item")
    show.add_argument("key")
    show.add_argument("--children", action="store_true")
    show.set_defaults(func=_show)

    ls = sub.add_parser("ls", parents=[common], help="filtered list")
    ls.add_argument("--status")
    ls.add_argument("--kind", choices=items_mod.KINDS)
    ls.add_argument("--test", dest="test_status", choices=("none", "red", "green"))
    ls.add_argument("--under")
    ls.add_argument("--label")
    ls.set_defaults(func=_ls)

    tree = sub.add_parser("tree", parents=[common], help="indented subtree")
    tree.add_argument("key")
    tree.add_argument("--depth", type=int)
    tree.set_defaults(func=_tree)

    nxt = sub.add_parser("next", parents=[common], help="highest-priority actionable item")
    nxt.add_argument("--kind", choices=items_mod.KINDS)
    nxt.add_argument("--under")
    nxt.set_defaults(func=_next)

    history = sub.add_parser("history", parents=[common], help="complete item event history")
    history.add_argument("key")
    history.set_defaults(func=_history)

    st = sub.add_parser("set", parents=[common], help="update fields")
    st.add_argument("key")
    st.add_argument("--title")
    st.add_argument("--body")
    st.add_argument("--append", metavar="TEXT",
                    help="add TEXT to the end of the body after a blank line (not with --body)")
    st.add_argument("--status")
    st.add_argument("--priority", type=int)
    st.add_argument("--test-target", dest="test_target")
    st.add_argument("--repo", help="attach this item to a registered repo")
    st.add_argument("--force", action="store_true",
                    help="close a task whose test is not green (requires --reason)")
    st.add_argument("--reason", help="why the test gate was overridden")
    st.add_argument("--expected-revision", type=int, required=True)
    st.add_argument("--session")
    st.add_argument("--claim-token")
    st.add_argument("--override-claim", action="store_true")
    st.add_argument("--due")
    st.add_argument("--release", action="store_true",
                    help="after the update, release your claim (needs --session and --claim-token)")
    st.set_defaults(func=_set)

    claim = sub.add_parser("claim", parents=[common], help="acquire an item lease")
    claim.add_argument("key")
    claim.add_argument("--session", required=True)
    claim.add_argument("--expected-revision", type=int, required=True)
    claim.add_argument("--lease-seconds", type=int, default=items_mod.DEFAULT_LEASE_SECONDS)
    claim.add_argument("--takeover", action="store_true",
                       help="reclaim an expired lease")
    claim.set_defaults(func=_claim)

    renew = sub.add_parser("renew", parents=[common], help="renew an item lease")
    renew.add_argument("key")
    renew.add_argument("--session", required=True)
    renew.add_argument("--claim-token", required=True)
    renew.add_argument("--expected-revision", type=int, required=True)
    renew.add_argument("--lease-seconds", type=int, default=items_mod.DEFAULT_LEASE_SECONDS)
    renew.set_defaults(func=_renew)

    release = sub.add_parser("release", parents=[common], help="release an item lease")
    release.add_argument("key")
    release.add_argument("--session", required=True)
    release.add_argument("--claim-token", required=True)
    release.add_argument("--expected-revision", type=int, required=True)
    release.set_defaults(func=_release)

    mv = sub.add_parser("mv", parents=[common], help="reparent an item")
    mv.add_argument("key")
    mv.add_argument("--parent", default=None)
    mv.add_argument("--expected-revision", type=int, required=True)
    mv.add_argument("--session")
    mv.add_argument("--claim-token")
    mv.add_argument("--override-claim", action="store_true")
    mv.add_argument("--reason")
    mv.set_defaults(func=_mv)

    # Label uses REMAINDER, which consumes all tokens after ident. Its shared
    # flags therefore work before the changes, while trailing --json/--actor
    # stays an invalid label change as documented.
    lab = sub.add_parser(
        "label", parents=[common],
        help="attach or remove labels: oni label AUTH-1 +bug -wip")
    lab.add_argument("ident", help="item key or note slug")
    lab.add_argument("changes", nargs=argparse.REMAINDER, metavar="+NAME|-NAME")
    lab.set_defaults(func=_label)


def _line(it: Item) -> str:
    test = f" [{it.test_status}]" if it.test_status != "none" else ""
    return f"{it.key:<12} {it.kind:<8} {it.status:<8}{test} {it.title}"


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


def _add(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    items_mod.require_parent_key(
        args.kind, args.parent, message_suffix="; pass --parent"
    )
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
    it = items_mod.create_item(
        conn, kind=args.kind, title=args.title, parent_key=args.parent,
        project_slug=args.slug, body=args.body, type=args.type,
        test_target=args.test, due=args.due, priority=args.priority,
        actor=args.actor,
    )
    if repo_row is not None:
        it = items_mod.update_item(conn, it.key, repo_id=repo_row.id,
                                   actor=args.actor, expected_revision=it.revision)
    if warning:
        print(f"warning: {warning}", file=sys.stderr)
    _emit(_d(it), j, _line(it))
    return 0


def _show_text(it: Item) -> str:
    """Item line, a revision/claim/test line, then the body after a blank line."""
    claim = (f"{it.claim_owner} until {it.claim_expires_at}"
             if it.claim_owner else "unclaimed")
    head = f"{_line(it)}\nrevision {it.revision}  {claim}  test {it.test_status}"
    return f"{head}\n\n{it.body}" if it.body else head


def _show(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    it = items_mod.require_item(conn, args.key)
    if args.children:
        kids = items_mod.children(conn, args.key)
        _emit({"item": _d(it), "children": [_summary(k) for k in kids]}, j,
              "\n".join([_show_text(it), *(["", *(f"  {_line(k)}" for k in kids)] if kids else [])]))
    else:
        _emit(_d(it), j, _show_text(it))
    return 0


def _ls(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    found = query.list_items(conn, status=args.status, kind=args.kind,
                             test_status=args.test_status, under=args.under,
                             label=args.label)
    _emit([_summary(i) for i in found], j, "\n".join(_line(i) for i in found))
    return 0


def _tree(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    rows = query.tree(conn, args.key, args.depth)
    _emit([{"depth": d, **_summary(i)} for d, i in rows], j,
          "\n".join(f"{'  ' * d}{_line(i)}" for d, i in rows))
    return 0


def _next(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    it = query.next_item(conn, kind=args.kind, under=args.under)
    if it is None:
        if j:
            _emit(None, True, "nothing actionable")
        else:
            print("nothing actionable", file=sys.stderr)
        return 1
    _emit(_d(it), j, _line(it))
    return 0


def _history(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    items_mod.require_item(conn, args.key)
    history = events.for_item(conn, args.key, limit=None)
    _emit(_d(history), j, "\n".join(
        f"{event.ts}  {event.field}  {event.old!r} -> {event.new!r}"
        for event in history
    ))
    return 0


def _set(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    warning = None
    repo_row = repos.require_repo(conn, args.repo) if args.repo else None
    repo_id = repo_row.id if repo_row else None
    if args.test_target:
        warning = _check_target(
            conn, repo_row or repos.repo_for_item(conn, args.key), args.test_target
        )
    it = items_mod.update_item(
        conn, args.key, title=args.title, body=args.body, status=args.status,
        priority=args.priority, test_target=args.test_target, due=args.due,
        repo_id=repo_id, force=args.force, reason=args.reason,
        actor=args.actor, expected_revision=args.expected_revision,
        session=args.session, claim_token=args.claim_token,
        override_claim=args.override_claim, append=args.append,
        release=args.release,
    )
    if warning:
        print(f"warning: {warning}", file=sys.stderr)
    _emit(_d(it), j, _line(it))
    return 0


def _claim(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    result = items_mod.claim(
        conn, args.key, owner=args.actor, session=args.session,
        expected_revision=args.expected_revision, lease_seconds=args.lease_seconds,
        takeover=args.takeover,
    )
    _emit(_d(result), j, f"{_line(result.item)}\nclaim token: {result.claim_token}")
    return 0


def _renew(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    result = items_mod.renew(
        conn, args.key, owner=args.actor, session=args.session,
        token=args.claim_token, expected_revision=args.expected_revision,
        lease_seconds=args.lease_seconds,
    )
    _emit(_d(result), j, f"{_line(result.item)}\nclaim token: {result.claim_token}")
    return 0


def _release(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    it = items_mod.release(
        conn, args.key, owner=args.actor, session=args.session,
        token=args.claim_token, expected_revision=args.expected_revision,
    )
    _emit(_d(it), j, _line(it))
    return 0


def _mv(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    it = items_mod.move_item(
        conn, args.key, args.parent, actor=args.actor,
        expected_revision=args.expected_revision, session=args.session,
        claim_token=args.claim_token, override_claim=args.override_claim,
        reason=args.reason,
    )
    _emit(_d(it), j, _line(it))
    return 0


def _label(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    type_, ident = _record_ref(conn, args.ident)
    for change in args.changes:
        if change.startswith("--"):
            raise ValueError(
                f"{change!r}: put global flags before the subcommand"
                f" (oni {change} label ...) — after `label`, every argument is"
                f" read as a +name or -name change"
            )
        if change.startswith("+"):
            labels.attach(
                conn, ident, change[1:], type_=type_, actor=args.actor
            )
        elif change.startswith("-"):
            labels.detach(
                conn, ident, change[1:], type_=type_, actor=args.actor
            )
        else:
            raise ValueError(
                f"{change!r}: each change must start with + or -")
    current = labels.for_ident(conn, ident, type_=type_)
    _emit(_d(current), j,
          f"{args.ident}: {' '.join(lb.name for lb in current) or '(none)'}")
    return 0
