"""``oni context``, ``oni exceptions`` and ``oni rollup``: bounded, read-only task views."""

from __future__ import annotations

import argparse
import datetime
import json
import sqlite3

from onigiri import items, keys, query
from onigiri import memory as memory_mod
from onigiri.cli.common import _bounded_int, _emit, _summary
from onigiri.models import Event, Item, Note


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    context_limit = _bounded_int(1, 200, "context limit must be an integer from 1 to 200")
    exceptions = sub.add_parser("exceptions", parents=[common], help="bounded scoped workflow exceptions")
    exceptions.add_argument("key")
    exceptions.add_argument("--limit", type=context_limit, default=20,
                            help="per-exception rows (1-200; default: 20)")
    exceptions.add_argument("--stale-after-days", type=_positive_int, default=7,
                            help="working/waiting activity age threshold (default: 7)")

    rollup = sub.add_parser("rollup", parents=[common], help="unbounded task completion and verification rollup")
    rollup.add_argument("key")

    context = sub.add_parser("context", parents=[common], help="bounded task handoff packet")
    context.add_argument("key")
    context.add_argument("--limit", type=context_limit, default=10,
                         help="per-list rows (1-200; default: 10)")

    exceptions.set_defaults(func=_exceptions)
    rollup.set_defaults(func=_rollup)
    context.set_defaults(func=_context)


_CONTEXT_TEXT_LIMIT = 1_000
_CONTEXT_TITLE_LIMIT = 240


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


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


def _context_memory(m: memory_mod.Memory) -> dict[str, object]:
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
        "session": None if m.session is None else m.session[:_CONTEXT_TITLE_LIMIT],
        "session_truncated": len(m.session or "") > _CONTEXT_TITLE_LIMIT,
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


def _exception_row(row: dict[str, object], *, is_memory: bool = False) -> dict[str, object]:
    """Keep follow-up rows compact while retaining an explicit full-read path.

    A pending-memory row also names where its revision lives (``memory_full_read``), since
    that is what ``oni memory accept`` needs.
    """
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
            if is_memory:
                result["memory_full_read"] = f"oni memory show {slug} --json"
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
            name: {
                "items": [_exception_row(row, is_memory=name == "pending_memories")
                          for row in page["items"]],
                "truncated": page["truncated"],
            }
            for name, page in report.items()
        },
    }


def _exceptions(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    payload = _exception_payload(
        conn, args.key, stale_after_days=args.stale_after_days, limit=args.limit
    )
    counts = ", ".join(
        f"{name}: {len(page['items'])}{'+' if page['truncated'] else ''}"
        for name, page in payload["exceptions"].items()
    )
    _emit(payload, j, counts)
    return 0


def _rollup(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
    payload = {
        "scope": {"key": args.key, "full_read": f"oni show {args.key} --json"},
        "tasks": query.progress_rollup(conn, args.key),
    }
    _emit(payload, j, " ".join(f"{name}: {value}" for name, value in payload["tasks"].items()))
    return 0


def _context(args: argparse.Namespace, conn: sqlite3.Connection) -> int:
    j = args.json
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
    decisions, decisions_truncated = memory_mod.applicable(conn, task.key, limit=args.limit)
    assessment = packet["assessment"]
    assert isinstance(assessment, items.EvidenceAssessment)
    payload = {
        "task": _context_item(task),
        "criteria_and_context": _context_text(task.body, task_read),
        "ancestors": _context_collection(
            [_summary(item) for item in ancestors],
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
    return 0
