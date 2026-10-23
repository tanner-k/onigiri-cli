"""JSON mutation routes: the board's drag-and-drop move, and the note editor's
save. Both take a writable connection and a Pydantic body, and both return
404 for an unknown key/slug rather than raising."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, field_validator

from onigiri import docs, keys
from onigiri import items as items_mod
from onigiri.query import STATUSES
from onigiri.web.app import get_writable_conn

router = APIRouter()


class Move(BaseModel):
    """A drag-and-drop move: the new column, and the cards it landed between.

    ``after``/``before`` are the keys of the cards immediately above/below the
    drop point in the destination column — either or both may be absent (an
    empty column, or the top/bottom of one).
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal[STATUSES]
    expected_revision: int
    after: str | None = None
    before: str | None = None
    session: str | None = None
    claim_token: str | None = None
    override_claim: bool = False
    reason: str | None = None


class ItemCreate(BaseModel):
    """Fields a human can set when adding work; status starts in backlog."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[items_mod.KINDS]
    title: str
    parent_key: str | None = None
    project_slug: str | None = None
    body: str = ""
    priority: int = 0
    due: date | None = None

    @field_validator("title")
    @classmethod
    def required_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("title is required")
        return value.strip()

    @field_validator("parent_key", "project_slug", mode="before")
    @classmethod
    def blank_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value


class ItemEdit(BaseModel):
    """A complete editor draft, guarded by the revision the page displayed."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int
    title: str
    body: str
    status: Literal[STATUSES]
    priority: int
    due: date | None

    @field_validator("title")
    @classmethod
    def required_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("title is required")
        return value.strip()


@router.post("/api/items")
def create_item(edit: ItemCreate, conn: sqlite3.Connection = Depends(get_writable_conn)) -> JSONResponse:
    if edit.kind == "project":
        if edit.parent_key is not None:
            return JSONResponse({"error": "projects cannot have a parent"}, status_code=422)
        if edit.project_slug is not None and (
            not edit.project_slug or not edit.project_slug.isascii()
            or not edit.project_slug.isalnum() or not edit.project_slug[0].isalpha()
        ):
            return JSONResponse({"error": "project key must be letters and digits, starting with a letter"}, status_code=422)
    else:
        if edit.project_slug is not None:
            return JSONResponse({"error": "only projects have a project key"}, status_code=422)
        if edit.parent_key is None:
            return JSONResponse({"error": f"{edit.kind} requires a parent"}, status_code=422)
        parent = items_mod.get_item(conn, edit.parent_key)
        if parent is None:
            return JSONResponse({"error": f"no item with key {edit.parent_key!r}"}, status_code=404)
        if parent.kind != items_mod.PARENT_KINDS[edit.kind]:
            return JSONResponse({"error": f"{edit.kind} requires a {items_mod.PARENT_KINDS[edit.kind]} parent"}, status_code=422)
    try:
        project_slug = edit.project_slug
        if edit.kind == "project" and project_slug is None:
            project_slug = keys.slugify(edit.title).upper().replace("-", "")
            if not project_slug[0].isalpha():
                project_slug = "P" + project_slug
        item = items_mod.create_item(
            conn, kind=edit.kind, title=edit.title, parent_key=edit.parent_key,
            project_slug=project_slug, body=edit.body, priority=edit.priority,
            due=edit.due.isoformat() if edit.due else None, actor="human",
        )
    except (ValueError, sqlite3.IntegrityError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    return JSONResponse(asdict(item), status_code=201)


@router.post("/api/items/{key}")
def edit_item(key: str, edit: ItemEdit, conn: sqlite3.Connection = Depends(get_writable_conn)) -> JSONResponse:
    try:
        item = items_mod.update_item(
            conn, key, title=edit.title, body=edit.body, status=edit.status,
            priority=edit.priority, due=edit.due.isoformat() if edit.due else None,
            clear_due=edit.due is None, expected_revision=edit.expected_revision,
            actor="human",
        )
    except KeyError:
        return JSONResponse({"error": f"no item with key {key!r}"}, status_code=404)
    except (items_mod.DoneGateError, items_mod.ClaimError, items_mod.RevisionConflict) as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except (ValueError, sqlite3.IntegrityError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    return JSONResponse(asdict(item))


def _resolve_neighbor(
    conn: sqlite3.Connection, neighbor_key: str | None, moving_key: str, status: str
) -> items_mod.Item | None:
    """Look up a client-supplied neighbour key, or ``None`` if it's not usable.

    ``after``/``before`` come straight from the browser, unvalidated. They
    only ever affect visual ordering — the Done gate and status validation
    happen independently in `items.update_item` — so a bad neighbour is
    ignored rather than treated as a reason to fail the whole move.

    Returns:
        The neighbour's item, or None if the key is absent, unknown, the
        card being moved, or not in the destination column.
    """
    if neighbor_key is None:
        return None
    neighbor = items_mod.get_item(conn, neighbor_key)
    if neighbor is None or neighbor.key == moving_key or neighbor.status != status:
        return None
    return neighbor


def _resolve_position(
    conn: sqlite3.Connection, moving_key: str, status: str, after: str | None, before: str | None
) -> float:
    """The float position for a card dropped between ``after`` and ``before``."""
    # ponytail: float midpoints, ~50 inserts between the same pair before
    # precision runs out; renumber the column if that ever happens. Also
    # falls back to after+1 when after/before are equal or out of order —
    # an existing tie, not just accumulated precision loss.
    after_item = _resolve_neighbor(conn, after, moving_key, status)
    before_item = _resolve_neighbor(conn, before, moving_key, status)
    if after_item is not None and before_item is not None:
        if after_item.position >= before_item.position:
            return after_item.position + 1
        return (after_item.position + before_item.position) / 2
    if after_item is not None:
        return after_item.position + 1
    if before_item is not None:
        return before_item.position - 1
    return 0.0


@router.post("/api/items/{key}/move")
def move_card(
    key: str, move: Move, conn: sqlite3.Connection = Depends(get_writable_conn)
) -> JSONResponse:
    """Drag a card to a new column/position.

    One service call: `items.update_item` writes the event and enforces the
    Done gate, so this route re-implements neither.

    Returns:
        200 with the updated item; 409 when the Done gate refuses a task whose
        test is not green; 404 for an unknown key. An unknown status never
        reaches here — Pydantic rejects it at the boundary with a 422.
    """
    position = _resolve_position(conn, key, move.status, move.after, move.before)
    try:
        item = items_mod.update_item(
            conn, key, status=move.status, position=position, actor="human",
            expected_revision=move.expected_revision, session=move.session,
            claim_token=move.claim_token, override_claim=move.override_claim,
            reason=move.reason,
        )
    except KeyError:
        return JSONResponse({"error": f"no item with key {key!r}"}, status_code=404)
    except (items_mod.DoneGateError, items_mod.ClaimError, items_mod.RevisionConflict) as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    return JSONResponse(asdict(item))


class NoteEdit(BaseModel):
    """The one field the editor lets you change: the body.

    ``extra="forbid"`` because the clients here are not all human. Pydantic's
    default is to ignore an unknown field, so a caller posting a ``title``
    would get a 200 and silently never change the title — and an automated
    caller has no way to notice. A 422 naming the field is the honest answer.
    """

    model_config = ConfigDict(extra="forbid")

    body: str


class GoalEdit(BaseModel):
    """The complete editable goal record submitted by the goal editor."""

    model_config = ConfigDict(extra="forbid")

    title: str
    body: str
    status: Literal[docs.GOAL_STATUSES]
    measure: str | None = None
    target: str | None = None
    accountability: str | None = None
    checkin_cadence: str | None = None

    @field_validator(
        "measure", "target", "accountability", "checkin_cadence", mode="before"
    )
    @classmethod
    def blank_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value


@router.post("/api/notes/{slug}")
def save_note(
    slug: str, edit: NoteEdit, conn: sqlite3.Connection = Depends(get_writable_conn)
) -> JSONResponse:
    """Save a note's body through ``docs.update_note`` — markdown in, markdown out.

    Returns:
        200 with the updated note; 404 for an unknown slug; 409 when the note is a
        current decision memory, which only ``oni memory replace`` may change.
    """
    try:
        note = docs.update_note(conn, slug, body=edit.body, actor="human")
    except KeyError:
        return JSONResponse({"error": f"no note with slug {slug!r}"}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    return JSONResponse(asdict(note))


@router.post("/api/goals/{slug}")
def save_goal(
    slug: str, edit: GoalEdit, conn: sqlite3.Connection = Depends(get_writable_conn)
) -> JSONResponse:
    """Save a goal through ``docs.update_goal`` and return the current row."""
    try:
        goal = docs.update_goal(conn, slug, actor="human", **edit.model_dump())
    except KeyError:
        return JSONResponse({"error": f"no goal with slug {slug!r}"}, status_code=404)
    return JSONResponse(asdict(goal))
