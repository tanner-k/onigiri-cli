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
    agents, brief, ci, config, db, diagnostics, docs, events, export, ics, items, junit, keys, labels,
    links, memory, query, recall, repos, runner, search,
)
from onigiri.models import Event, Item, Note, Repo


class _ParseError(Exception):
    """An argparse error that can be emitted as JSON."""


class _Parser(argparse.ArgumentParser):
    json_errors = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # Abbreviated flags (`--act` for `--actor`) would parse silently, but
        # the raw-token actor scan below only recognizes the full spelling
        # and would misattribute the mutation to "human" instead. Require
        # flags in full so an abbreviation is a loud parse error instead.
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:
        if self.json_errors:
            raise _ParseError(message)
        super().error(message)


def _note_limit(value: str) -> int:
    try:
        limit = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("note limit must be an integer from 1 to 200") from exc
    if not 1 <= limit <= 200:
        raise argparse.ArgumentTypeError("note limit must be an integer from 1 to 200")
    return limit


def _context_limit(value: str) -> int:
    try:
        limit = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("context limit must be an integer from 1 to 200") from exc
    if not 1 <= limit <= 200:
        raise argparse.ArgumentTypeError("context limit must be an integer from 1 to 200")
    return limit


def _list_limit(value: str) -> int:
    try:
        limit = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("limit must be an integer from 1 to 200") from exc
    if not 1 <= limit <= 200:
        raise argparse.ArgumentTypeError("limit must be an integer from 1 to 200")
    return limit


def _kinds(value: str) -> tuple[str, ...]:
    kinds = tuple(value.split(","))
    for kind in kinds:
        if kind not in items.KINDS:
            raise argparse.ArgumentTypeError(
                f"unknown kind {kind!r}; expected one of {', '.join(items.KINDS)}"
            )
    return kinds


def _recall_limit(value: str) -> int:
    try:
        limit = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("limit must be an integer from 1 to 50") from exc
    if not 1 <= limit <= 50:
        raise argparse.ArgumentTypeError("limit must be an integer from 1 to 50")
    return limit


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


_CONTEXT_TEXT_LIMIT = 1_000
_CONTEXT_TITLE_LIMIT = 240


def _context_text(value: str | None, full_read: str) -> dict[str, object]:
    """Bound a potentially large stored string without hiding its read path."""
    text = value or ""
    return {
        "text": text[:_CONTEXT_TEXT_LIMIT],
        "truncated": len(text) > _CONTEXT_TEXT_LIMIT,
        "full_read": full_read,
    }


def _context_item(item: Item) -> dict[str, object]:
    full_read = f"oni show {item.key} --json"
    return {
        "key": item.key,
        "kind": item.kind,
        "title": item.title[:_CONTEXT_TITLE_LIMIT],
        "title_truncated": len(item.title) > _CONTEXT_TITLE_LIMIT,
        "status": item.status,
        "test_status": item.test_status,
        "priority": item.priority,
        "due": item.due,
        "updated_at": item.updated_at,
        "revision": item.revision,
        "claim": {
            "owner": item.claim_owner,
            "session": item.claim_session,
            "expires_at": item.claim_expires_at,
        },
        "full_read": full_read,
    }


def _context_blocker(item: Item) -> dict[str, object]:
    return {
        "key": item.key,
        "status": item.status,
        "full_read": f"oni show {item.key} --json",
    }


def _context_note(note: Note) -> dict[str, object]:
    """Small note projection with a command for the complete body."""
    full_read = f"oni note show {note.slug} --json"
    return {
        "slug": note.slug,
        "title": note.title[:_CONTEXT_TITLE_LIMIT],
        "title_truncated": len(note.title) > _CONTEXT_TITLE_LIMIT,
        "kind": note.kind,
        "updated_at": note.updated_at,
        "body": _context_text(note.body, full_read),
        "full_read": full_read,
    }


def _context_memory(m: memory.Memory) -> dict[str, object]:
    """Small memory projection: the decision, its evidence, and a command for all of it."""
    full_read = f"oni memory show {m.slug} --json"
    return {
        "slug": m.slug,
        "kind": m.kind,
        "title": m.title[:_CONTEXT_TITLE_LIMIT],
        "title_truncated": len(m.title) > _CONTEXT_TITLE_LIMIT,
        "state": m.state,
        "revision": m.revision,
        "scope": m.scope,
        "capture": m.capture,
        "source_type": m.source_type,
        "source": m.source,
        "session": m.session,
        "created_by": m.created_by,
        "reviewed_by": m.reviewed_by,
        "reviewed_at": m.reviewed_at,
        "excerpt": _context_text(m.excerpt, full_read),
        "body": _context_text(m.body, full_read),
        "full_read": full_read,
    }


def _context_event(event: Event, full_read: str) -> dict[str, object]:
    return {
        "id": event.id,
        "ts": event.ts,
        "field": event.field,
        "old": _context_text(event.old, full_read),
        "new": _context_text(event.new, full_read),
        "actor": event.actor,
        "full_read": full_read,
    }


def _context_collection(
    values: list[dict[str, object]], *, truncated: bool, full_read: str
) -> dict[str, object]:
    return {"items": values, "truncated": truncated, "full_read": full_read}


def _context_source_evidence(task: Item, assessment: items.EvidenceAssessment) -> dict[str, object]:
    """A bounded projection of stored evidence, with its current assessment."""
    try:
        evidence = json.loads(task.last_check) if task.last_check else {}
    except json.JSONDecodeError:
        evidence = {}
    if not isinstance(evidence, dict):
        evidence = {}
    full_read = f"oni show {task.key} --json"
    def value(name: str) -> object:
        stored = evidence.get(name)
        if isinstance(stored, str) and len(stored) > _CONTEXT_TEXT_LIMIT:
            return stored[:_CONTEXT_TEXT_LIMIT]
        return stored

    result = {
        "assessment": {"state": assessment.state, "reason": assessment.reason},
        "source": value("source"),
        "outcome": value("outcome"),
        "target": value("target"),
        "repository": value("repository"),
        "source_revision": value("commit"),
        "details": _context_text(task.last_check, full_read),
    }
    for name, output_name in (
        ("source", "source"), ("outcome", "outcome"), ("target", "target"),
        ("repository", "repository"), ("commit", "source_revision"),
    ):
        stored = evidence.get(name)
        if isinstance(stored, str) and len(stored) > _CONTEXT_TEXT_LIMIT:
            result[f"{output_name}_truncated"] = True
    return result


def _exception_row(row: dict[str, object]) -> dict[str, object]:
    """Keep follow-up rows compact while retaining an explicit full-read path."""
    result = dict(row)
    title = result.get("title")
    if isinstance(title, str):
        result["title"] = title[:_CONTEXT_TITLE_LIMIT]
        result["title_truncated"] = len(title) > _CONTEXT_TITLE_LIMIT
    key = result.get("key")
    if isinstance(key, str):
        result["full_read"] = f"oni show {key} --json"
    blocker = result.get("blocker")
    if isinstance(blocker, dict):
        blocker = dict(blocker)
        blocker_title = blocker.get("title")
        if isinstance(blocker_title, str):
            blocker["title"] = blocker_title[:_CONTEXT_TITLE_LIMIT]
            blocker["title_truncated"] = len(blocker_title) > _CONTEXT_TITLE_LIMIT
        blocker_key = blocker.get("key")
        if isinstance(blocker_key, str):
            blocker["full_read"] = f"oni show {blocker_key} --json"
        result["blocker"] = blocker
    note = result.get("note")
    if isinstance(note, dict):
        note = dict(note)
        note_title = note.get("title")
        if isinstance(note_title, str):
            note["title"] = note_title[:_CONTEXT_TITLE_LIMIT]
            note["title_truncated"] = len(note_title) > _CONTEXT_TITLE_LIMIT
        slug = note.get("slug")
        if isinstance(slug, str):
            note["full_read"] = f"oni note show {slug} --json"
        result["note"] = note
    return result


def _exception_payload(
    conn: sqlite3.Connection, key: str, *, stale_after_days: int, limit: int
) -> dict[str, object]:
    observed_at = keys.now()
    report = query.scoped_exceptions(
        conn, key, at=observed_at, stale_after_days=stale_after_days, limit=limit
    )
    return {
        "scope": {"key": key, "full_read": f"oni show {key} --json"},
        "observed_at": observed_at,
        "stale_after_days": stale_after_days,
        "stale_before": (
            datetime.datetime.fromisoformat(observed_at)
            - datetime.timedelta(days=stale_after_days)
        ).strftime("%Y-%m-%dT%H:%M:%S"),
        "exceptions": {
            name: {"items": [_exception_row(row) for row in page["items"]], "truncated": page["truncated"]}
            for name, page in report.items()
        },
    }


def _emit(payload: Any, as_json: bool, human: str) -> str:
    """Print the JSON or human text and return it, so callers can measure it."""
    text = json.dumps(payload, indent=2) if as_json else human
    print(text)
    return text


def _log_recall(conn: sqlite3.Connection, **entry: Any) -> None:
    """Log a recall call after its output; a failure warns and never changes the exit code."""
    try:
        recall.log_call(conn, **entry)
    except sqlite3.Error as exc:
        print(f"warning: recall not logged: {exc}", file=sys.stderr)


def _emit_error(error: Exception | str, as_json: bool) -> None:
    """Emit a domain or parser error without mixing machine and human output."""
    message = error.args[0] if isinstance(error, KeyError) else str(error)
    if as_json:
        print(json.dumps({"error": message}))
    else:
        print(f"error: {error}", file=sys.stderr)


def _json_requested(argv: list[str] | None) -> bool:
    tokens = sys.argv[1:] if argv is None else argv
    # label's changes use REMAINDER, so flags after the command are labels by
    # contract rather than global options (see its parser help below). Only the
    # real subcommand counts: skip leading global options (--actor takes a
    # value) so a data value such as `search label` is not mistaken for it.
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


def _memory_line(m: memory.Memory) -> str:
    stale = "  (stale)" if m.stale else ""
    return f"{m.slug}  {m.state:<10} r{m.revision}  {m.scope or 'project-wide'}  {m.title}{stale}"


def _memory_text(m: memory.Memory) -> str:
    """The memory's line, its evidence and attribution, then its rationale."""
    if m.source_type == "chat":
        source = f"chat session {m.session}"
    else:
        source = f"{m.source_type}:{m.source}" if m.source else f"{m.source_type} (deleted)"
    lines = [
        _memory_line(m),
        f"kind: {m.kind}",
        f"project: {m.project}",
        f"applies to: {m.scope or 'project-wide'}",
        f"source: {source}{' (stale)' if m.stale else ''}",
        f'excerpt: "{m.excerpt}"',
        f"recorded {m.created_at} by {m.created_by}",
    ]
    if m.reviewed_at:
        lines.append(f"reviewed {m.reviewed_at} by {m.reviewed_by}")
    return "\n".join([*lines, "", m.body])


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


def _record_ref(conn: sqlite3.Connection, ref: str) -> tuple[str, str]:
    """Resolve ``type:identifier`` or an unambiguous legacy identifier."""
    type_, separator, ident = ref.partition(":")
    if separator:
        if type_ not in links.RECORD_TYPES:
            raise ValueError(
                f"unknown record type {type_!r}; use item:, note:, or goal:"
            )
        if not ident:
            raise ValueError(f"empty identifier in record reference {ref!r}")
        links.resolve(conn, ident, type_=type_)
        return type_, ident

    matches = []
    for candidate in links.RECORD_TYPES:
        try:
            links.resolve(conn, ref, type_=candidate)
        except KeyError:
            continue
        matches.append(candidate)
    if not matches:
        raise KeyError(f"no item, note, or goal with identifier {ref!r}")
    if len(matches) > 1:
        typed = ", ".join(f"{candidate}:{ref}" for candidate in matches)
        raise ValueError(
            f"ambiguous record reference {ref!r}; use a typed reference: {typed}"
        )
    return matches[0], ref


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

    exceptions = sub.add_parser("exceptions", parents=[common], help="bounded scoped workflow exceptions")
    exceptions.add_argument("key")
    exceptions.add_argument("--limit", type=_context_limit, default=20,
                            help="per-exception rows (1-200; default: 20)")
    exceptions.add_argument("--stale-after-days", type=_positive_int, default=7,
                            help="working/waiting activity age threshold (default: 7)")

    rollup = sub.add_parser("rollup", parents=[common], help="unbounded task completion and verification rollup")
    rollup.add_argument("key")

    context = sub.add_parser("context", parents=[common], help="bounded task handoff packet")
    context.add_argument("key")
    context.add_argument("--limit", type=_context_limit, default=10,
                         help="per-list rows (1-200; default: 10)")

    history = sub.add_parser("history", parents=[common], help="complete item event history")
    history.add_argument("key")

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
    st.add_argument("--expected-revision", type=int, required=True)
    st.add_argument("--session")
    st.add_argument("--claim-token")
    st.add_argument("--override-claim", action="store_true")
    st.add_argument("--due")

    claim = sub.add_parser("claim", parents=[common], help="acquire an item lease")
    claim.add_argument("key")
    claim.add_argument("--session", required=True)
    claim.add_argument("--expected-revision", type=int, required=True)
    claim.add_argument("--lease-seconds", type=int, default=items.DEFAULT_LEASE_SECONDS)
    claim.add_argument("--takeover", action="store_true",
                       help="reclaim an expired lease")

    renew = sub.add_parser("renew", parents=[common], help="renew an item lease")
    renew.add_argument("key")
    renew.add_argument("--session", required=True)
    renew.add_argument("--claim-token", required=True)
    renew.add_argument("--expected-revision", type=int, required=True)
    renew.add_argument("--lease-seconds", type=int, default=items.DEFAULT_LEASE_SECONDS)

    release = sub.add_parser("release", parents=[common], help="release an item lease")
    release.add_argument("key")
    release.add_argument("--session", required=True)
    release.add_argument("--claim-token", required=True)
    release.add_argument("--expected-revision", type=int, required=True)

    mv = sub.add_parser("mv", parents=[common], help="reparent an item")
    mv.add_argument("key")
    mv.add_argument("--parent", default=None)
    mv.add_argument("--expected-revision", type=int, required=True)
    mv.add_argument("--session")
    mv.add_argument("--claim-token")
    mv.add_argument("--override-claim", action="store_true")
    mv.add_argument("--reason")

    se = sub.add_parser("search", parents=[common], help="full-text search")
    se.add_argument("query")
    se.add_argument("--items-only", action="store_true")
    se.add_argument("--notes-only", action="store_true")
    se.add_argument("--project", help="only results under this project key")
    se.add_argument("--kind", type=_kinds, help="comma-separated item kinds, e.g. epic,story")
    se.add_argument("--raw", action="store_true",
                    help="pass QUERY to FTS5 unchanged (AND/OR/NEAR/prefix*)")

    rc = sub.add_parser("recall", parents=[common],
                        help="orient in a project: related epics, stories, notes + recent work")
    rc.add_argument("query", nargs="?", help="topic words; omit for recent work only")
    rc.add_argument("--project", help="project key to recall within (required without --expand)")
    rc.add_argument("--expand", metavar="KEY",
                    help="list the records one hop from this epic, story, or note")
    rc.add_argument("--limit", type=_recall_limit, default=recall.HIT_LIMIT,
                    help=f"most matches to return (1-50; default: {recall.HIT_LIMIT})")

    mem = sub.add_parser("memory", parents=[common], help="decision memory").add_subparsers(
        dest="sub", required=True
    )
    for verb, summary in (("record", "record a decision the developer made or approved in chat"),
                          ("propose", "propose a decision inferred from an item or note")):
        mc = mem.add_parser(verb, parents=[common], help=summary)
        mc.add_argument("--project", required=True, help="project key the memory belongs to")
        mc.add_argument("--kind", required=True, choices=memory.KINDS)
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
    mls.add_argument("--state", choices=memory.LIST_FILTERS,
                     help="live = current and not stale; pending = proposed or stale")
    mls.add_argument("--limit", type=_list_limit, default=50,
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

    ev = sub.add_parser("eval", parents=[common], help="measure recall").add_subparsers(
        dest="sub", required=True
    )
    er = ev.add_parser("run", parents=[common],
                       help="score baselines A, D and recall on a frozen snapshot")
    er.add_argument("questions", help="TOML file of labeled questions")
    er.add_argument("--snapshot", required=True, help="store file made with `oni backup`")
    er.add_argument("--report", help="Markdown report to write; default:"
                    " docs/reports/<date>-recall-eval.md in the working directory")
    ec = ev.add_parser("candidates", parents=[common],
                       help="suggest questions from logged `recall` queries")
    ec.add_argument("--project", help="only this project's queries")
    ec.add_argument("--limit", type=_list_limit, default=50,
                    help="most candidates to return (1-200; default: 50)")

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
    nl.add_argument("--limit", type=_note_limit, default=20,
                    help="number of notes to return (1-200; default: 20)")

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

    ln = sub.add_parser("link", parents=[common], help="link two records")
    ln.add_argument("src")
    ln.add_argument("predicate", choices=links.PREDICATES)
    ln.add_argument("dst")

    lf = sub.add_parser("links", parents=[common], help="links touching a record")
    lf.add_argument("ident")
    lf.add_argument("--predicate", choices=links.PREDICATES)

    # Label uses REMAINDER, which consumes all tokens after ident. Its shared
    # flags therefore work before the changes, while trailing --json/--actor
    # stays an invalid label change as documented.
    lab = sub.add_parser(
        "label", parents=[common],
        help="attach or remove labels: oni label AUTH-1 +bug -wip")
    lab.add_argument("ident", help="item key or note slug")
    lab.add_argument("changes", nargs=argparse.REMAINDER, metavar="+NAME|-NAME")

    te = sub.add_parser("test", parents=[common], help="run one item's test and record the result")
    te.add_argument("key")
    te.add_argument("--repo", help="override the repo resolved from the item")
    te.add_argument("--expected-revision", type=int, required=True)
    te.add_argument("--session")
    te.add_argument("--claim-token")
    te.add_argument("--override-claim", action="store_true")
    te.add_argument("--reason")
    te.add_argument("--not-applicable", action="store_true",
                    help="record that this item has no applicable test (requires --reason)")

    repo = sub.add_parser("repo", parents=[common], help="managed repositories")
    repo_sub = repo.add_subparsers(dest="sub", required=True)
    ra = repo_sub.add_parser("add", parents=[common], help="register a repo")
    ra.add_argument("path")
    repo_sub.add_parser("ls", parents=[common], help="list registered repos")

    sc = sub.add_parser("sync-ci", parents=[common], help="pull the latest CI results onto items")
    sc.add_argument("repo", help="repo identity, path, directory name, or item key")
    sc.add_argument("--branch", help="restrict to the latest run on this branch")
    sc.add_argument("--artifact", default=ci.ARTIFACT_NAME,
                    help=f"JUnit artifact name (default: {ci.ARTIFACT_NAME})")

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
        case "add":
            items.require_parent_key(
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
            it = items.create_item(
                conn, kind=args.kind, title=args.title, parent_key=args.parent,
                project_slug=args.slug, body=args.body, type=args.type,
                test_target=args.test, due=args.due, priority=args.priority,
                actor=args.actor,
            )
            if repo_row is not None:
                it = items.update_item(conn, it.key, repo_id=repo_row.id,
                                       actor=args.actor, expected_revision=it.revision)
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
                if j:
                    _emit(None, True, "nothing actionable")
                else:
                    print("nothing actionable", file=sys.stderr)
                return 1
            _emit(_d(it), j, _line(it))
        case "exceptions":
            payload = _exception_payload(
                conn, args.key, stale_after_days=args.stale_after_days, limit=args.limit
            )
            counts = ", ".join(
                f"{name}: {len(page['items'])}{'+' if page['truncated'] else ''}"
                for name, page in payload["exceptions"].items()
            )
            _emit(payload, j, counts)
        case "rollup":
            payload = {
                "scope": {"key": args.key, "full_read": f"oni show {args.key} --json"},
                "tasks": query.progress_rollup(conn, args.key),
            }
            _emit(payload, j, " ".join(f"{name}: {value}" for name, value in payload["tasks"].items()))
        case "context":
            packet = query.task_context(conn, args.key, limit=args.limit)
            task = packet["task"]
            assert isinstance(task, Item)
            task_read = f"oni show {task.key} --json"
            evidence = packet["evidence"]
            blockers = packet["blockers"]
            activity = packet["activity"]
            ancestors = packet["ancestors"]
            assert all(isinstance(item, Item) for item in ancestors)
            assert all(isinstance(item, Item) for item in blockers)
            handoff = packet["handoff"]
            decisions, decisions_truncated = memory.applicable(conn, task.key, limit=args.limit)
            assessment = packet["assessment"]
            assert isinstance(assessment, items.EvidenceAssessment)
            payload = {
                "task": _context_item(task),
                "criteria_and_context": _context_text(task.body, task_read),
                "ancestors": _context_collection(
                    [_context_item(item) for item in ancestors],
                    truncated=False,
                    full_read=task_read,
                ),
                "references": {
                    "handoff": _context_note(handoff) if handoff is not None else None,
                    "decisions": _context_collection(
                        [_context_memory(m) for m in decisions],
                        truncated=decisions_truncated,
                        full_read=("oni memory ls --project "
                                   f"{task.path.split('/')[0]} --state live --json"),
                    ),
                    "evidence": _context_collection(
                        [_context_note(note) for note in evidence],
                        truncated=bool(packet["evidence_truncated"]),
                        full_read=f"oni links item:{task.key} --json",
                    ),
                },
                "incoming_blockers": _context_collection(
                    [_context_blocker(item) for item in blockers],
                    truncated=bool(packet["blockers_truncated"]),
                    full_read=f"oni links item:{task.key} --json",
                ),
                "activity": _context_collection(
                    [_context_event(event, f"oni history {task.key} --json")
                     for event in activity],
                    truncated=bool(packet["activity_truncated"]),
                    full_read=f"oni history {task.key} --json",
                ),
                "source_evidence": _context_source_evidence(task, assessment),
            }
            _emit(
                payload, j,
                "\n".join([
                    f"{task.key}  {task.title[:_CONTEXT_TITLE_LIMIT]}",
                    f"handoff: {getattr(handoff, 'slug', 'none')}",
                    f"decisions: {len(decisions)}{'+' if decisions_truncated else ''}",
                    f"blockers: {len(blockers)}",
                ]),
            )
        case "history":
            items.require_item(conn, args.key)
            history = events.for_item(conn, args.key, limit=None)
            _emit(_d(history), j, "\n".join(
                f"{event.ts}  {event.field}  {event.old!r} -> {event.new!r}"
                for event in history
            ))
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
                actor=args.actor, expected_revision=args.expected_revision,
                session=args.session, claim_token=args.claim_token,
                override_claim=args.override_claim,
            )
            if warning:
                print(f"warning: {warning}", file=sys.stderr)
            _emit(_d(it), j, _line(it))
        case "claim":
            result = items.claim(
                conn, args.key, owner=args.actor, session=args.session,
                expected_revision=args.expected_revision, lease_seconds=args.lease_seconds,
                takeover=args.takeover,
            )
            _emit(_d(result), j, f"{_line(result.item)}\nclaim token: {result.claim_token}")
        case "renew":
            result = items.renew(
                conn, args.key, owner=args.actor, session=args.session,
                token=args.claim_token, expected_revision=args.expected_revision,
                lease_seconds=args.lease_seconds,
            )
            _emit(_d(result), j, f"{_line(result.item)}\nclaim token: {result.claim_token}")
        case "release":
            it = items.release(
                conn, args.key, owner=args.actor, session=args.session,
                token=args.claim_token, expected_revision=args.expected_revision,
            )
            _emit(_d(it), j, _line(it))
        case "mv":
            it = items.move_item(
                conn, args.key, args.parent, actor=args.actor,
                expected_revision=args.expected_revision, session=args.session,
                claim_token=args.claim_token, override_claim=args.override_claim,
                reason=args.reason,
            )
            _emit(_d(it), j, _line(it))
        case "search":
            if args.project is not None:
                query.require_project(conn, args.project)
            find = search.search if args.raw else search.search_text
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
            if not args.raw and not search.terms(args.query):
                text = "No searchable words in query."
            _emit(_d(hits), j, text)
        case "recall":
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
        case "memory":
            if args.sub == "show":
                m = memory.require(conn, args.slug)
                _emit(_d(m), j, _memory_text(m))
            elif args.sub == "ls":
                rows, truncated = memory.list_memories(
                    conn, args.project, state=args.state, limit=args.limit)
                lines = [_memory_line(m) for m in rows] or ["No memories."]
                if truncated:
                    lines.append(f"Truncated: showing the first {len(rows)}.")
                _emit({"memories": _d(rows), "truncated": truncated}, j, "\n".join(lines))
            elif args.sub == "import":
                result = memory.import_notes(conn, actor=args.actor)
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
                    m = memory.replace(conn, args.slug, title=args.title, body=args.body,
                                       excerpt=args.excerpt, session=args.session, **review)
                else:
                    m = getattr(memory, args.sub)(conn, args.slug, **review)
                _emit(_d(m), j, _memory_line(m))
            else:
                fields = dict(
                    project=args.project, kind=args.kind, title=args.title, body=args.body,
                    scope=args.applies_to, excerpt=args.excerpt, actor=args.actor,
                )
                if args.sub == "record":
                    m = memory.record(conn, session=args.session, **fields)
                else:
                    source_type, source = _record_ref(conn, args.source)
                    m = memory.propose(conn, source_type=source_type, source=source, **fields)
                _emit(_d(m), j, _memory_line(m))
        case "note":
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
        case "goal":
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
        case "link":
            src_type, src_ident = _record_ref(conn, args.src)
            dst_type, dst_ident = _record_ref(conn, args.dst)
            link = links.create_link(
                conn, src_ident, args.predicate, dst_ident,
                src_type=src_type, dst_type=dst_type,
            )
            _emit(_d(link), j, f"{args.src} {args.predicate} {args.dst}")
        case "links":
            type_, ident = _record_ref(conn, args.ident)
            found = links.links_for(
                conn, ident, type_=type_, predicate=args.predicate
            )
            _emit(_d(found), j,
                  "\n".join(f"{x.src_type}:{x.src_id} {x.predicate} "
                            f"{x.dst_type}:{x.dst_id}" for x in found))
        case "label":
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
        case "test":
            it = items.require_item(conn, args.key)
            if args.not_applicable:
                applicable_repo = repos.require_repo(conn, args.repo) if args.repo else repos.repo_for_item(conn, it.key)
                outcome = runner.TestRun(
                    status="none", argv=(), returncode=None, stdout="", stderr="",
                    timed_out=False, duration_s=0.0, reason=args.reason,
                )
                evidence = {
                    "source": "not_applicable", "outcome": "not_applicable",
                    "target": it.test_target, "argv": None, "started_at": None,
                    "finished_at": None, "duration_s": None,
                    "repository": applicable_repo.identity if applicable_repo else None,
                    "worktree": None, "commit": None, "dirty": None,
                    "source_fingerprint_before": None, "source_fingerprint_after": None,
                    "reason": args.reason, "ci_run_url": None, "ci_run_id": None,
                }
                it = items.record_test_result(
                    conn, it.key, outcome, actor=args.actor,
                    expected_revision=args.expected_revision, session=args.session,
                    claim_token=args.claim_token, override_claim=args.override_claim,
                    reason=args.reason, evidence=evidence,
                )
                _emit({"item": _d(it), "run": _d(outcome)}, j, f"not applicable  {it.key}")
                return 0
            if not it.test_target:
                _emit_error(
                    f"{it.key} has no test target;"
                    f" set one with `oni set {it.key} --test-target ...`", j
                )
                return 2
            repo = repos.require_repo(conn, args.repo or it.key)
            cfg = repos.load_config(repo)
            template = repos.require_command(repo, cfg, "test")
            before_source = runner.capture_source_identity(repo.path)
            outcome = runner.run_test(
                repo.path, template, it.test_target, timeout=cfg.timeout
            )
            after_source = runner.capture_source_identity(repo.path)
            evidence = {
                "source": "local", "outcome": outcome.status, "target": it.test_target,
                "argv": list(outcome.argv), "started_at": outcome.started_at,
                "finished_at": outcome.finished_at, "duration_s": outcome.duration_s,
                "repository": repo.identity, "worktree": before_source["worktree"],
                "commit": before_source["commit"],
                "dirty": (None if before_source["dirty"] is None or after_source["dirty"] is None
                          else bool(before_source["dirty"] or after_source["dirty"])),
                "source_fingerprint_before": before_source["fingerprint"],
                "source_fingerprint_after": after_source["fingerprint"],
                "reason": outcome.reason, "ci_run_url": None, "ci_run_id": None,
            }
            it = items.record_test_result(
                conn, it.key, outcome, actor=args.actor,
                expected_revision=args.expected_revision, session=args.session,
                claim_token=args.claim_token, override_claim=args.override_claim,
                reason=args.reason, evidence=evidence,
            )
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
            result = ci.sync(
                conn, target_repo, branch=args.branch, artifact=args.artifact,
                actor="ci",
            )
            human = [f"{s:<6} {k}" for k, s in result.updated]
            human += [f"reject {k}: {why}" for k, why in result.rejected]
            _emit(
                {
                    "updated": [{"key": k, "test_status": s} for k, s in result.updated],
                    "rejected": [{"key": k, "error": why} for k, why in result.rejected],
                },
                j,
                "\n".join(human) or "nothing matched",
            )
            # 1, not 2: the command ran, but some CI evidence did not land.
            return 1 if result.rejected else 0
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


def _eval(args: argparse.Namespace) -> int:
    """``oni eval``: ``run`` works on a throwaway copy of a snapshot, ``candidates`` reads only."""
    if args.sub == "candidates":
        return _eval_candidates(args)
    # Lazy: evaluation imports this module at the top.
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
        return _eval(args)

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
        return _dispatch(args, conn)
    # junit.JUnitError, not ci.CIError: CIError is a subclass of it, and an
    # unreadable report must not escape as a traceback either.
    # FileNotFoundError is deliberately absent: its one raise site
    # (agents.oni_path, for `install-agents`) catches it locally. Every other
    # FNF already becomes its own error type before it could reach here, and
    # catching it globally would silently turn the next stray `open()` — say,
    # a broken install's missing schema.sql — into a misleading "user error".
    except (KeyError, ValueError, sqlite3.IntegrityError, repos.ConfigError,
            items.DoneGateError, items.ClaimError, items.RevisionConflict,
            junit.JUnitError, export.ExportError,
            labels.LabelError) as exc:
        _emit_error(exc, args.json)
        return 2
    finally:
        conn.close()


def run() -> None:
    """Console-script wrapper."""
    raise SystemExit(main())
