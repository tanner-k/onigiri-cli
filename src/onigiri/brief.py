"""The morning brief: what is due, what is moving, what is red, what is unfiled.

A brief is a ``note`` row before it is a notification. ``publish`` commits the
row first and pushes second, so a dead ntfy server costs you a phone alert and
never a record — a notification service is never the system of record.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from onigiri import config, docs, events, keys, notify, query
from onigiri.models import Item, Note

#: Statuses that keep an item out of the brief. Its work is over.
CLOSED: tuple[str, ...] = ("done", "dropped")

#: Ceiling on the rows the brief scans. Closed items are filtered in Python,
#: so a vault with more than this many items due could crowd out a live one.
#: Raise it, or push the exclusion into SQL, if that day ever arrives.
SCAN_LIMIT = 500

#: The injectable push. Called as ``pusher(body, settings=..., title=...)``.
Pusher = Callable[..., notify.PushResult]


@dataclass(frozen=True, slots=True)
class Brief:
    """One morning's snapshot. Every field is derived; nothing here is stored."""

    date: str
    at: str
    due: tuple[Item, ...]
    working: tuple[Item, ...]
    red: tuple[Item, ...]
    unfiled_items: int
    unfiled_notes: int
    unfiled_goals: int

    @property
    def unfiled_total(self) -> int:
        """Everything awaiting triage, across items, notes, and goals."""
        return self.unfiled_items + self.unfiled_notes + self.unfiled_goals


def _open(rows: list[Item]) -> tuple[Item, ...]:
    return tuple(i for i in rows if i.status not in CLOSED)


def build_brief(conn: sqlite3.Connection, *, at: str | None = None) -> Brief:
    """Assemble the brief for the day containing ``at``.

    ``due`` is everything due on that day **or earlier** and not closed —
    overdue work is exactly what a morning brief exists to surface.

    Args:
        conn: Open database connection.
        at: Injected clock, ``YYYY-MM-DDTHH:MM:SS``. Defaults to now.
    """
    ts = at or keys.now()
    day = ts[:10]
    unfiled = query.unfiled(conn)
    return Brief(
        date=day,
        at=ts,
        due=_open(query.list_items(conn, due_before=day, limit=SCAN_LIMIT)),
        working=tuple(query.list_items(conn, status="working", limit=SCAN_LIMIT)),
        red=_open(query.list_items(conn, test_status="red", limit=SCAN_LIMIT)),
        unfiled_items=len(unfiled["items"]),
        unfiled_notes=len(unfiled["notes"]),
        unfiled_goals=len(unfiled["goals"]),
    )


def _item_line(item: Item) -> str:
    due = f"  due {item.due}" if item.due else ""
    return f"  {item.key:<12} {item.status:<8} {item.title}{due}"


def _section(heading: str, rows: tuple[Item, ...]) -> list[str]:
    body = [_item_line(i) for i in rows] or ["  none"]
    return [f"{heading} ({len(rows)})", *body, ""]


def render_brief(brief: Brief) -> str:
    """Plain text, suitable for a terminal and for an ntfy body."""
    lines = [f"Brief {brief.date}", ""]
    lines += _section("Due", brief.due)
    lines += _section("In progress", brief.working)
    lines += _section("Red tests", brief.red)
    lines.append(
        f"Unfiled: {brief.unfiled_items} items, "
        f"{brief.unfiled_notes} notes, {brief.unfiled_goals} goals"
    )
    return "\n".join(lines)


def publish(
    conn: sqlite3.Connection,
    *,
    title: str,
    body: str,
    kind: str,
    push: bool = False,
    settings: config.Settings | None = None,
    pusher: Pusher = notify.push,
    actor: str = "human",
    at: str | None = None,
) -> tuple[Note, notify.PushResult | None]:
    """Persist ``body`` as a note, then optionally push it.

    The ordering is the point. ``docs.create_note`` commits, so by the time
    ``pusher`` runs the row is on disk and no failure downstream can take it
    back. Config is only read when ``push`` is true, so a malformed
    ``config.toml`` cannot stop you reading your own brief.

    Args:
        conn: Open database connection.
        title: Note title, and the ntfy ``Title`` header.
        body: Note body, and the ntfy message.
        kind: Note kind — ``"brief"`` or ``"digest"``.
        push: Send to ntfy after persisting.
        settings: Overrides :func:`config.load`. Only consulted when pushing.
        pusher: Injected push, so tests never touch the network.
        actor: Attribution for the events written here.
        at: Injected clock.

    Returns:
        The persisted note, and the push outcome (``None`` when not pushing).
    """
    ts = at or keys.now()
    note = docs.create_note(conn, title=title, body=body, kind=kind, actor=actor, at=ts)
    if not push:
        return note, None

    resolved = settings if settings is not None else config.load()
    try:
        result = pusher(body, settings=resolved, title=title)
    except Exception as exc:  # noqa: BLE001
        # notify.push is contracted never to raise, but publish must not depend
        # on that holding: an unattended launchd job losing the brief to a
        # surprise exception is the failure this whole ordering exists to stop.
        # Not swallowed — recorded as an event the digest surfaces (spec §14).
        result = notify.PushResult(ok=False, error=f"{type(exc).__name__}: {exc}")

    events.record(
        conn,
        field="push",
        new="ok" if result.ok else (result.error or "failed"),
        note_slug=note.slug,
        actor=actor,
        at=ts,
    )
    conn.commit()
    return note, result
