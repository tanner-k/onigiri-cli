"""``oni memory``: decision memory."""

from __future__ import annotations

import argparse
import sqlite3

from onigiri import memory as memory_mod
from onigiri.cli.common import _bounded_int, _d, _emit, _record_ref


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    mem = sub.add_parser("memory", parents=[common], help="decision memory").add_subparsers(
        dest="sub", required=True
    )
    for verb, summary in (("record", "record a decision the developer made or approved in chat"),
                          ("propose", "propose a decision inferred from an item or note")):
        mc = mem.add_parser(verb, parents=[common], help=summary)
        mc.add_argument("--project", required=True, help="project key the memory belongs to")
        mc.add_argument("--kind", required=True, choices=memory_mod.KINDS)
        mc.add_argument("--title", required=True, help="the statement")
        mc.add_argument("--body", default="", help="the rationale")
        mc.add_argument("--applies-to", dest="applies_to", metavar="KEY",
                        help="item it applies to, with its descendants; default: project-wide")
        if verb == "record":
            mc.add_argument("--excerpt", required=True, help="the developer's own words")
            mc.add_argument("--session", required=True, help="the conversation they were said in")
        else:
            mc.add_argument("--source", required=True, metavar="item:KEY|note:SLUG",
                            help="the record the decision was inferred from")
            mc.add_argument("--excerpt", required=True,
                            help="text quoted verbatim from the source")
    mem.add_parser("import", parents=[common],
                   help="propose existing decision, constraint, and lesson notes as memories")
    mshow = mem.add_parser("show", parents=[common], help="one memory by note slug")
    mshow.add_argument("slug")
    mls = mem.add_parser("ls", parents=[common], help="list memories, newest first")
    mls.add_argument("--project", help="project key; default: every project")
    mls.add_argument("--state", choices=memory_mod.LIST_FILTERS,
                     help="live = current and not stale; pending = proposed or stale")
    mls.add_argument("--limit", default=50,
                     type=_bounded_int(1, 200, "limit must be an integer from 1 to 200"),
                     help="most memories to return (1-200; default: 50)")
    for verb, summary in (("accept", "accept a proposed memory"),
                          ("reject", "reject a proposed or current memory"),
                          ("replace", "supersede a current memory with a corrected one")):
        mr = mem.add_parser(verb, parents=[common], help=summary)
        mr.add_argument("slug")
        mr.add_argument("--expected-revision", type=int, required=True)
        if verb == "replace":
            mr.add_argument("--title", required=True, help="the corrected statement")
            mr.add_argument("--body", default="", help="the rationale")
            mr.add_argument("--excerpt", required=True, help="the developer's own words")
            mr.add_argument("--session", required=True, help="the conversation they were said in")
    for leaf in mem.choices.values():
        leaf.set_defaults(func=_memory)


def _memory_line(m: memory_mod.Memory) -> str:
    stale = "  (stale)" if m.stale else ""
    return f"{m.slug}  {m.state:<10} r{m.revision}  {m.scope or 'project-wide'}  {m.title}{stale}"


def _memory_text(m: memory_mod.Memory) -> str:
    """The memory's line, its evidence and attribution, then its rationale."""
    if m.source_type == "chat":
        source = f"chat session {m.session}"
    else:
        source = f"{m.source_type}:{m.source}" if m.source else f"{m.source_type} (deleted)"
    lines = [
        _memory_line(m),
        f"kind: {m.kind}",
        f"project: {m.project}",
        f"source: {source}",
        f'excerpt: "{m.excerpt}"',
        f"recorded {m.created_at} by {m.created_by}",
    ]
    if m.reviewed_at:
        lines.append(f"reviewed {m.reviewed_at} by {m.reviewed_by}")
    return "\n".join([*lines, "", m.body])


def _memory(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    if args.sub == "show":
        m = memory_mod.require(conn, args.slug)
        _emit(_d(m), j, _memory_text(m))
    elif args.sub == "ls":
        rows, truncated = memory_mod.list_memories(
            conn, args.project, state=args.state, limit=args.limit)
        lines = [_memory_line(m) for m in rows] or ["No memories."]
        if truncated:
            lines.append(f"Truncated: showing the first {len(rows)}.")
        _emit({"memories": _d(rows), "truncated": truncated}, j, "\n".join(lines))
    elif args.sub == "import":
        result = memory_mod.import_notes(conn, actor=args.actor)
        _emit(
            {"imported": result.imported,
             "skipped": [{"slug": slug, "reason": reason}
                         for slug, reason in result.skipped]},
            j,
            "\n".join([
                f"imported {len(result.imported)}", *result.imported,
                *(f"skipped {slug}: {reason}" for slug, reason in result.skipped),
            ]),
        )
    elif args.sub in ("accept", "reject", "replace"):
        review = {"expected_revision": args.expected_revision, "actor": args.actor}
        if args.sub == "replace":
            m = memory_mod.replace(conn, args.slug, title=args.title, body=args.body,
                                   excerpt=args.excerpt, session=args.session, **review)
        else:
            m = getattr(memory_mod, args.sub)(conn, args.slug, **review)
        _emit(_d(m), j, _memory_line(m))
    else:
        fields = dict(
            project=args.project, kind=args.kind, title=args.title, body=args.body,
            scope=args.applies_to, excerpt=args.excerpt, actor=args.actor,
        )
        if args.sub == "record":
            m = memory_mod.record(conn, session=args.session, **fields)
        else:
            source_type, source = _record_ref(conn, args.source)
            m = memory_mod.propose(conn, source_type=source_type, source=source, **fields)
        _emit(_d(m), j, _memory_line(m))
    return 0
