"""``oni note``, ``goal``, ``link`` and ``links``: notes, goals, and the links between records."""

from __future__ import annotations

import argparse
import sqlite3

from onigiri import docs, links, query
from onigiri.cli.common import _bounded_int, _d, _emit, _record_ref


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    note = sub.add_parser("note", parents=[common], help="notes").add_subparsers(
        dest="sub", required=True
    )
    nn = note.add_parser("new", parents=[common])
    nn.add_argument("--title", required=True)
    nn.add_argument("--body", default="")
    nn.add_argument("--kind")
    ns = note.add_parser("show", parents=[common], help="one note by slug")
    ns.add_argument("slug")
    nl = note.add_parser("ls", parents=[common], help="recent note metadata")
    nl.add_argument("--limit", default=20,
                    type=_bounded_int(1, 200, "note limit must be an integer from 1 to 200"),
                    help="number of notes to return (1-200; default: 20)")
    for leaf in note.choices.values():
        leaf.set_defaults(func=_note)

    goal = sub.add_parser("goal", parents=[common], help="goals").add_subparsers(
        dest="sub", required=True
    )
    gn = goal.add_parser("new", parents=[common])
    gn.add_argument("--title", required=True)
    gn.add_argument("--body", default="")
    gn.add_argument("--measure")
    gn.add_argument("--target")
    gn.add_argument("--accountability")
    gn.add_argument("--checkin-cadence")
    gs = goal.add_parser("set", parents=[common])
    gs.add_argument("slug")
    gs.add_argument("--title", default=argparse.SUPPRESS)
    gs.add_argument("--body", default=argparse.SUPPRESS)
    gs.add_argument("--measure", default=argparse.SUPPRESS)
    gs.add_argument("--target", default=argparse.SUPPRESS)
    gs.add_argument("--status", choices=docs.GOAL_STATUSES,
                    default=argparse.SUPPRESS)
    gs.add_argument("--accountability", default=argparse.SUPPRESS)
    gs.add_argument("--checkin-cadence", default=argparse.SUPPRESS)
    for leaf in goal.choices.values():
        leaf.set_defaults(func=_goal)

    ln = sub.add_parser("link", parents=[common], help="link two records")
    ln.add_argument("src")
    ln.add_argument("predicate", choices=links.PREDICATES)
    ln.add_argument("dst")
    ln.set_defaults(func=_link)

    lf = sub.add_parser("links", parents=[common], help="links touching a record")
    lf.add_argument("ident")
    lf.add_argument("--predicate", choices=links.PREDICATES)
    lf.set_defaults(func=_links)


def _note(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    if args.sub == "new":
        n = docs.create_note(conn, title=args.title, body=args.body,
                             kind=args.kind, actor=args.actor)
        _emit(_d(n), j, f"{n.slug}  {n.title}")
    elif args.sub == "show":
        n = docs.get_note(conn, args.slug)
        if n is None:
            raise KeyError(f"no note with slug {args.slug!r}")
        _emit(
            _d(n), j,
            f"{n.slug}  {n.title}\nkind: {n.kind or 'note'}\n"
            f"created: {n.created_at}\nupdated: {n.updated_at}\n\n{n.body}",
        )
    else:
        found = query.list_notes(conn, limit=args.limit)
        payload = [
            {field: getattr(n, field) for field in
             ("id", "slug", "title", "kind", "created_at", "updated_at")}
            for n in found
        ]
        _emit(payload, j, "\n".join(f"{n.slug}  {n.title}" for n in found))
    return 0


def _goal(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    if args.sub == "new":
        g = docs.create_goal(
            conn, title=args.title, body=args.body, measure=args.measure,
            target=args.target, accountability=args.accountability,
            checkin_cadence=args.checkin_cadence, actor=args.actor,
        )
    else:
        changes = {
            field: getattr(args, field)
            for field in (
                "title", "body", "status", "measure", "target",
                "accountability", "checkin_cadence",
            )
            if hasattr(args, field)
        }
        g = docs.update_goal(conn, args.slug, actor=args.actor, **changes)
    _emit(_d(g), j, f"{g.slug}  {g.title}")
    return 0


def _link(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    src_type, src_ident = _record_ref(conn, args.src)
    dst_type, dst_ident = _record_ref(conn, args.dst)
    link = links.create_link(
        conn, src_ident, args.predicate, dst_ident,
        src_type=src_type, dst_type=dst_type,
    )
    _emit(_d(link), j, f"{args.src} {args.predicate} {args.dst}")
    return 0


def _links(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    type_, ident = _record_ref(conn, args.ident)
    found = links.links_for(
        conn, ident, type_=type_, predicate=args.predicate
    )
    _emit(_d(found), j,
          "\n".join(f"{x.src_type}:{x.src_id} {x.predicate} "
                    f"{x.dst_type}:{x.dst_id}" for x in found))
    return 0
