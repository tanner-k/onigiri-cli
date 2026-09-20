"""Frozen row types. Nothing here mutates; updates return new objects."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Self


@dataclass(frozen=True, slots=True)
class Repo:
    id: int
    identity: str
    path: str
    added_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})


@dataclass(frozen=True, slots=True)
class Item:
    id: int
    revision: int
    key: str
    kind: str
    parent_id: int | None
    path: str
    repo_id: int | None
    title: str
    body: str
    type: str | None
    status: str
    test_target: str | None
    test_status: str
    test_ran_at: str | None
    last_check: str | None
    priority: int
    position: float
    due: str | None
    created_at: str
    updated_at: str
    done_at: str | None
    claim_owner: str | None
    claim_session: str | None
    claim_expires_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})


@dataclass(frozen=True, slots=True)
class ClaimResult:
    """A newly acquired or renewed claim generation.

    The token is deliberately absent from :class:`Item`, so ordinary reads,
    context packets, and events cannot disclose it.
    """

    item: Item
    claim_token: str


@dataclass(frozen=True, slots=True)
class Note:
    id: int
    slug: str
    title: str
    body: str
    kind: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})


@dataclass(frozen=True, slots=True)
class Goal:
    id: int
    slug: str
    title: str
    body: str
    measure: str | None
    target: str | None
    status: str
    accountability: str | None
    checkin_cadence: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})


@dataclass(frozen=True, slots=True)
class Link:
    id: int
    src_type: str
    src_id: int
    dst_type: str
    dst_id: int
    predicate: str
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})


@dataclass(frozen=True, slots=True)
class Label:
    id: int
    name: str
    color: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})


@dataclass(frozen=True, slots=True)
class Event:
    id: int
    ts: str
    item_key: str | None
    note_slug: str | None
    goal_slug: str | None
    field: str
    old: str | None
    new: str | None
    actor: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(**{k: row[k] for k in cls.__slots__})
