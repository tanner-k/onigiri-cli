"""Item creation and reads. The four-level work hierarchy lives in one table."""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from onigiri import events, keys, repos, runner
from onigiri.models import ClaimResult, Item

KINDS: tuple[str, ...] = ("project", "epic", "story", "task")
PARENT_KINDS: dict[str, str] = {"epic": "project", "story": "epic", "task": "story"}
DEFAULT_LEASE_SECONDS = 1800
MIN_LEASE_SECONDS = 1
MAX_LEASE_SECONDS = 86400
CHECK_RESULT_FIELDS = frozenset({
    "argv", "ci_run_id", "ci_run_url", "commit", "dirty", "duration_s",
    "finished_at", "observed_item_revision", "outcome", "provenance_suitable",
    "reason", "recorded_item_revision", "repository", "source",
    "source_fingerprint_after", "source_fingerprint_before", "started_at", "target",
    "worktree",
})


class ClaimError(ValueError):
    """A claim cannot be acquired, renewed, or released."""


class RevisionConflict(ValueError):
    """A write was based on an item revision that is no longer current."""


def _require_revision(expected_revision: int | None) -> int:
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
        raise RevisionConflict("expected_revision is required")
    return expected_revision


def _check_revision(row: sqlite3.Row, expected_revision: int) -> None:
    if row["revision"] != expected_revision:
        raise RevisionConflict(
            f"stale expected_revision {expected_revision}; {row['key']} is at revision {row['revision']}"
        )


def _lease_seconds(value: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not MIN_LEASE_SECONDS <= value <= MAX_LEASE_SECONDS
    ):
        raise ValueError(
            f"lease_seconds must be an integer from {MIN_LEASE_SECONDS} to {MAX_LEASE_SECONDS}"
        )
    return value


def _claim_identity(owner: str, session: str) -> None:
    if not owner.strip() or not session.strip():
        raise ValueError("claim owner and session must be nonempty")


def _claim_time(at: str | None) -> tuple[str, datetime]:
    ts = at or keys.now()
    try:
        return ts, datetime.fromisoformat(ts)
    except ValueError as exc:
        raise ValueError("claim time must be an ISO-8601 timestamp") from exc


def _claim_event_payload(row: sqlite3.Row) -> str:
    return json.dumps(
        {
            "expires_at": row["claim_expires_at"],
            "owner": row["claim_owner"],
            "session": row["claim_session"],
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _claim_matches(
    row: sqlite3.Row, *, owner: str, session: str, token: str, now: str
) -> bool:
    return (
        row["claim_owner"] == owner
        and row["claim_session"] == session
        and row["claim_token"] == token
        and row["claim_expires_at"] is not None
        and row["claim_expires_at"] > now
    )


def _override_payload(row: sqlite3.Row, reason: str) -> str:
    return json.dumps(
        {
            "expires_at": row["claim_expires_at"],
            "owner": row["claim_owner"],
            "reason": reason,
            "session": row["claim_session"],
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _authorize_claim(
    row: sqlite3.Row,
    *,
    owner: str | None,
    session: str | None,
    token: str | None,
    now: str,
    override_claim: bool,
    reason: str | None,
    actor: str,
) -> str | None:
    """Validate a row's lease, returning an override audit payload if revoked."""
    if row["claim_owner"] is None:
        return None
    if override_claim:
        if actor.split(":", 1)[0] != "human":
            raise ClaimError("only a human may override a claim")
        if not (reason or "").strip():
            raise ClaimError("overriding a claim requires a nonempty reason")
        return _override_payload(row, reason.strip())
    if (
        owner is None
        or session is None
        or token is None
        or not _claim_matches(row, owner=owner, session=session, token=token, now=now)
    ):
        raise ClaimError(
            f"{row['key']} is claimed; current unexpired claim credentials are required"
        )
    return None


def _record_override(
    conn: sqlite3.Connection, *, key: str, payload: str, actor: str, at: str
) -> None:
    events.record(
        conn, field="claim_overridden", new=payload, item_key=key, actor=actor, at=at
    )


def _claim_row(conn: sqlite3.Connection, key: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM item WHERE key = ?", (key,)).fetchone()
    if row is None:
        raise KeyError(f"no item with key {key!r}")
    return row


def _revision_event(
    conn: sqlite3.Connection, *, key: str, old: int, new: int, actor: str, at: str
) -> None:
    events.record(
        conn, field="revision", old=str(old), new=str(new), item_key=key,
        actor=actor, at=at,
    )


def _check_result(
    evidence: dict[str, object] | None,
    *,
    run: runner.TestRun,
    item: Item,
) -> str:
    """Validate and canonicalize one immutable check observation."""
    data: dict[str, object] = dict(evidence or {})
    if not data:
        data = {
            "source": "local", "outcome": run.status, "target": item.test_target,
            "argv": list(run.argv), "started_at": run.started_at,
            "finished_at": run.finished_at, "duration_s": run.duration_s,
            "repository": None, "worktree": None, "commit": None, "dirty": None,
            "source_fingerprint_before": None, "source_fingerprint_after": None,
            "reason": run.reason, "ci_run_url": None, "ci_run_id": None,
        }
    unknown = set(data) - CHECK_RESULT_FIELDS
    if unknown:
        raise ValueError(f"unknown check evidence fields: {', '.join(sorted(unknown))}")
    data["observed_item_revision"] = item.revision
    data["recorded_item_revision"] = item.revision + 1
    source = data.get("source")
    outcome = data.get("outcome")
    if source not in {"local", "ci", "not_applicable"}:
        raise ValueError("check evidence source must be local, ci, or not_applicable")
    expected_outcomes = {"not_applicable"} if source == "not_applicable" else {"green", "red"}
    if outcome not in expected_outcomes:
        raise ValueError("check evidence outcome does not match its source")
    if run.status != ("none" if source == "not_applicable" else outcome):
        raise ValueError("check evidence outcome does not match the stored test status")
    if source == "not_applicable" and not isinstance(data.get("reason"), str):
        raise ValueError("not-applicable checks require a nonempty reason")
    if source == "not_applicable" and not data["reason"].strip():  # type: ignore[union-attr]
        raise ValueError("not-applicable checks require a nonempty reason")
    argv = data.get("argv")
    if argv is not None and (not isinstance(argv, list) or not all(isinstance(v, str) for v in argv)):
        raise ValueError("check evidence argv must be a list of strings or null")
    for field in ("target", "started_at", "finished_at", "repository", "worktree", "commit",
                  "reason", "ci_run_url", "ci_run_id", "source_fingerprint_before",
                  "source_fingerprint_after"):
        if data.get(field) is not None and not isinstance(data[field], str):
            raise ValueError(f"check evidence {field} must be a string or null")
    if data.get("dirty") is not None and not isinstance(data["dirty"], bool):
        raise ValueError("check evidence dirty must be a boolean or null")
    if data.get("duration_s") is not None and not isinstance(data["duration_s"], (int, float)):
        raise ValueError("check evidence duration_s must be a number or null")
    if source == "local":
        before = data.get("source_fingerprint_before")
        after = data.get("source_fingerprint_after")
        data["provenance_suitable"] = isinstance(before, str) and before == after
    elif source == "ci":
        data["provenance_suitable"] = isinstance(data.get("commit"), str)
    else:
        data["provenance_suitable"] = True
    if set(data) != CHECK_RESULT_FIELDS:
        missing = CHECK_RESULT_FIELDS - set(data)
        raise ValueError(f"missing check evidence fields: {', '.join(sorted(missing))}")
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def claim(
    conn: sqlite3.Connection,
    key: str,
    *,
    owner: str,
    session: str,
    expected_revision: int | None = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    takeover: bool = False,
    at: str | None = None,
) -> ClaimResult:
    """Acquire an unclaimed item, or explicitly reclaim an expired lease."""
    _claim_identity(owner, session)
    seconds = _lease_seconds(lease_seconds)
    expected = _require_revision(expected_revision)
    conn.execute("BEGIN IMMEDIATE")
    try:
        ts, current = _claim_time(at)
        before = _claim_row(conn, key)
        _check_revision(before, expected)
        expiry = (current + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S")
        if before["claim_owner"] is not None:
            if before["claim_expires_at"] > ts:
                raise ClaimError(f"{key} already has an active claim")
            if not takeover:
                raise ClaimError(
                    f"{key} has an expired claim; pass takeover=True to reclaim it"
                )
            event_field = "claim_reclaimed"
        else:
            event_field = "claim_acquired"
        token = "oni_" + secrets.token_urlsafe(32)
        updated = conn.execute(
            "UPDATE item SET claim_owner = ?, claim_session = ?, claim_token = ?, "
            "claim_expires_at = ?, revision = revision + 1, updated_at = ? "
            "WHERE id = ? AND revision = ?",
            (owner, session, token, expiry, ts, before["id"], expected),
        )
        if updated.rowcount != 1:
            raise ClaimError(f"{key} claim changed concurrently")
        after = _claim_row(conn, key)
        events.record(
            conn, field=event_field, new=_claim_event_payload(after), item_key=key,
            actor=owner, at=ts,
        )
        _revision_event(
            conn, key=key, old=before["revision"], new=after["revision"], actor=owner, at=ts
        )
        conn.commit()
        return ClaimResult(Item.from_row(after), token)
    except Exception:
        conn.rollback()
        raise


def renew(
    conn: sqlite3.Connection,
    key: str,
    *,
    owner: str,
    session: str,
    token: str,
    expected_revision: int | None = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    at: str | None = None,
) -> ClaimResult:
    """Extend one current claim generation without changing its token."""
    _claim_identity(owner, session)
    seconds = _lease_seconds(lease_seconds)
    expected = _require_revision(expected_revision)
    conn.execute("BEGIN IMMEDIATE")
    try:
        ts, current = _claim_time(at)
        before = _claim_row(conn, key)
        _check_revision(before, expected)
        if not _claim_matches(
            before, owner=owner, session=session, token=token, now=ts
        ):
            raise ClaimError(f"{key} claim generation is not current")
        expiry = (current + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S")
        updated = conn.execute(
            "UPDATE item SET claim_expires_at = ?, revision = revision + 1, updated_at = ? "
            "WHERE id = ? AND revision = ?",
            (expiry, ts, before["id"], expected),
        )
        if updated.rowcount != 1:
            raise ClaimError(f"{key} claim changed concurrently")
        after = _claim_row(conn, key)
        events.record(
            conn, field="claim_renewed", new=_claim_event_payload(after), item_key=key,
            actor=owner, at=ts,
        )
        _revision_event(
            conn, key=key, old=before["revision"], new=after["revision"], actor=owner, at=ts
        )
        conn.commit()
        return ClaimResult(Item.from_row(after), token)
    except Exception:
        conn.rollback()
        raise


def release(
    conn: sqlite3.Connection,
    key: str,
    *,
    owner: str,
    session: str,
    token: str,
    expected_revision: int | None = None,
    at: str | None = None,
) -> Item:
    """Release one current claim generation."""
    _claim_identity(owner, session)
    expected = _require_revision(expected_revision)
    conn.execute("BEGIN IMMEDIATE")
    try:
        ts, _ = _claim_time(at)
        before = _claim_row(conn, key)
        _check_revision(before, expected)
        if not _claim_matches(
            before, owner=owner, session=session, token=token, now=ts
        ):
            raise ClaimError(f"{key} claim generation is not current")
        event_payload = _claim_event_payload(before)
        updated = conn.execute(
            "UPDATE item SET claim_owner = NULL, claim_session = NULL, claim_token = NULL, "
            "claim_expires_at = NULL, revision = revision + 1, updated_at = ? "
            "WHERE id = ? AND revision = ?",
            (ts, before["id"], expected),
        )
        if updated.rowcount != 1:
            raise ClaimError(f"{key} claim changed concurrently")
        after = _claim_row(conn, key)
        events.record(
            conn, field="claim_released", new=event_payload, item_key=key,
            actor=owner, at=ts,
        )
        _revision_event(
            conn, key=key, old=before["revision"], new=after["revision"], actor=owner, at=ts
        )
        conn.commit()
        return Item.from_row(after)
    except Exception:
        conn.rollback()
        raise


def require_parent_key(
    kind: str, parent_key: str | None, *, message_suffix: str = ""
) -> None:
    """Reject non-project work that has no parent key."""
    expected = PARENT_KINDS.get(kind)
    if parent_key is None and expected is not None:
        raise ValueError(f"{kind} requires a {expected} parent{message_suffix}")


def _repo_path(conn: sqlite3.Connection, repo_id: int | None) -> str | None:
    """Filesystem path of the repo an item is attached to, if any.

    Raw SQL rather than importing :mod:`onigiri.repos`, which keeps the import
    graph one-way: items may import runner, nothing imports items.
    """
    if repo_id is None:
        return None
    row = conn.execute("SELECT path FROM repo WHERE id = ?", (repo_id,)).fetchone()
    return row["path"] if row else None


def get_item(conn: sqlite3.Connection, key: str) -> Item | None:
    """The item with this key, or None."""
    row = conn.execute("SELECT * FROM item WHERE key = ?", (key,)).fetchone()
    return Item.from_row(row) if row else None


def require_item(conn: sqlite3.Connection, key: str) -> Item:
    """The item with this key.

    Raises:
        KeyError: if no such item exists.
    """
    it = get_item(conn, key)
    if it is None:
        raise KeyError(f"no item with key {key!r}")
    return it


def children(conn: sqlite3.Connection, key: str) -> list[Item]:
    """Direct children, ordered by position then key."""
    parent = require_item(conn, key)
    rows = conn.execute(
        "SELECT * FROM item WHERE parent_id = ? ORDER BY position, key", (parent.id,)
    ).fetchall()
    return [Item.from_row(r) for r in rows]


def create_item(
    conn: sqlite3.Connection,
    *,
    kind: str,
    title: str,
    parent_key: str | None = None,
    project_slug: str | None = None,
    body: str = "",
    type: str | None = None,
    test_target: str | None = None,
    due: str | None = None,
    priority: int = 0,
    actor: str = "human",
    at: str | None = None,
) -> Item:
    """Create an item and its ``created`` event in one transaction.

    Args:
        kind: One of :data:`KINDS`.
        parent_key: Parent item. ``None`` only for a project.
        project_slug: Key prefix for a project without a parent; defaults to a
            slug of its title.

    Returns:
        The created item.

    Raises:
        ValueError: unknown kind, or a non-project has no parent.
        KeyError: ``parent_key`` names an item that does not exist.
        sqlite3.IntegrityError: the parent's kind cannot hold this kind.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}; expected one of {KINDS}")
    require_parent_key(kind, parent_key)

    if test_target is not None:
        # No repo is attached at creation, so this is the syntax half only.
        # `oni add --repo` runs the containment half in the CLI first, and
        # update_item runs it on every later write.
        runner.validate_target(test_target)

    ts = at or keys.now()

    if parent_key is None:
        slug = project_slug or keys.slugify(title).upper()
        parent_id = None
    else:
        parent = require_item(conn, parent_key)
        slug = keys.project_of(parent.key)
        parent_id = parent.id

    key = slug if kind == "project" and parent_id is None else keys.next_key(conn, slug)
    path = keys.compute_path(conn, parent_id, key)

    conn.execute(
        "INSERT INTO item (key, kind, parent_id, path, title, body, type,"
        " test_target, priority, due, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (key, kind, parent_id, path, title, body, type, test_target, priority, due, ts, ts),
    )
    events.record(conn, field="created", new=kind, item_key=key, actor=actor, at=ts)
    conn.commit()
    return require_item(conn, key)


UPDATABLE: tuple[str, ...] = (
    "title", "body", "status", "type", "priority",
    "position", "test_target", "test_status", "due", "repo_id",
)


class DoneGateError(Exception):
    """A task was told to be done while its test was not green.

    The one rule Onigiri exists to enforce. Raised from
    :func:`update_item` — the single place any status change passes through —
    so the CLI, the web UI, and any agent all hit the same wall.
    """


@dataclass(frozen=True, slots=True)
class EvidenceAssessment:
    """Whether stored evidence currently verifies a task's delivered scope."""

    state: str
    reason: str

    @property
    def verified(self) -> bool:
        return self.state in {"verified", "not_applicable"}


def _effective_repo(conn: sqlite3.Connection, item: Item, repo_id: int | None):
    if repo_id is None:
        return repos.repo_for_item(conn, item.key)
    row = conn.execute("SELECT * FROM repo WHERE id = ?", (repo_id,)).fetchone()
    return None if row is None else repos.Repo.from_row(row)


def _current_completion_was_forced(conn: sqlite3.Connection, key: str) -> bool:
    """Whether the task's current done transition has a force audit event."""
    done = conn.execute(
        "SELECT id FROM event WHERE item_key = ? AND field = 'status' AND new = 'done' "
        "ORDER BY id DESC LIMIT 1",
        (key,),
    ).fetchone()
    return done is not None and conn.execute(
        "SELECT 1 FROM event WHERE item_key = ? AND field = 'done_forced' AND id > ?",
        (key, done["id"]),
    ).fetchone() is not None


def assess_completion_evidence(
    conn: sqlite3.Connection,
    item: Item,
    *,
    test_target: str | None = None,
    repo_id: int | None = None,
    status: str | None = None,
) -> EvidenceAssessment:
    """Assess the latest check against an item's current (or proposed) scope.

    Revisions protect recording an observation.  The observed source identity,
    target, and repository determine whether that observation still describes
    what will be delivered after later administrative item edits.
    """
    effective_status = item.status if status is None else status
    if effective_status == "waiting":
        return EvidenceAssessment("unknown", "waiting work is not verified")
    ancestors = item.path.split("/")[:-1]
    if ancestors and conn.execute(
        "SELECT 1 FROM item WHERE status = 'waiting' AND key IN (%s)" % ",".join("?" * len(ancestors)),
        ancestors,
    ).fetchone() is not None:
        return EvidenceAssessment("unknown", "blocked by waiting work")
    if conn.execute(
        "SELECT 1 FROM link dependency "
        "JOIN item blocker ON dependency.src_type = 'item' AND dependency.src_id = blocker.id "
        "JOIN item blocked ON dependency.dst_type = 'item' AND dependency.dst_id = blocked.id "
        "WHERE dependency.predicate = 'blocks' AND blocker.status != 'done' "
        "AND (? = blocked.path OR ? LIKE blocked.path || '/%') LIMIT 1",
        (item.path, item.path),
    ).fetchone() is not None:
        return EvidenceAssessment("unknown", "blocked by unresolved dependency")
    if item.kind != "task":
        return EvidenceAssessment("unknown", "only tasks carry completion evidence")
    if item.status == "done" and _current_completion_was_forced(conn, item.key):
        return EvidenceAssessment("overridden", "current completion was forced")
    try:
        evidence = json.loads(item.last_check) if item.last_check else None
    except json.JSONDecodeError:
        evidence = None
    if not isinstance(evidence, dict):
        return EvidenceAssessment("unknown", "no structured check evidence")

    target = item.test_target if test_target is None else test_target
    repo = _effective_repo(conn, item, repo_id)
    repository = repo.identity if repo else None
    if evidence.get("target") != target or evidence.get("repository") != repository:
        return EvidenceAssessment("stale", "evidence does not match the current check scope")

    source = evidence.get("source")
    if source == "not_applicable":
        reason = evidence.get("reason")
        if evidence.get("outcome") == "not_applicable" and isinstance(reason, str) and reason.strip():
            return EvidenceAssessment("not_applicable", "not applicable")
        return EvidenceAssessment("failed", "not-applicable evidence needs a reason")

    if (
        source not in {"local", "ci"}
        or evidence.get("outcome") != "green"
        or evidence.get("provenance_suitable") is not True
    ):
        return EvidenceAssessment("failed", "no current passing evidence")
    if repo is None:
        return EvidenceAssessment("failed", "passing evidence has no managed repository")

    current = runner.capture_source_identity(repo.path)
    if source == "local":
        fields = {
            "worktree": current["worktree"],
            "commit": current["commit"],
            "dirty": current["dirty"],
            "source_fingerprint_after": current["fingerprint"],
        }
        if (
            not isinstance(current["fingerprint"], str)
            or evidence.get("source_fingerprint_before") != current["fingerprint"]
            or any(evidence.get(field) != value for field, value in fields.items())
        ):
            return EvidenceAssessment("stale", "local evidence does not match delivered source")
        return EvidenceAssessment("verified", "current local pass")

    if (
        not isinstance(current["commit"], str)
        or current["dirty"] is not False
        or evidence.get("commit") != current["commit"]
    ):
        return EvidenceAssessment("stale", "CI evidence does not match the clean delivered commit")
    return EvidenceAssessment("verified", "current CI pass")


def _check_done_gate(
    conn: sqlite3.Connection,
    item: Item,
    *,
    test_target: str | None,
    repo_id: int | None,
    force: bool,
    reason: str | None,
) -> str | None:
    """Decide whether ``item`` may become done.

    Returns:
        The override reason when the gate was forced open, else None. A non-None
        return means the caller must record a ``done_forced`` event.

    Raises:
        DoneGateError: the task lacks matching evidence and was not forced with a reason.
    """
    if item.kind != "task":
        return None
    assessment = assess_completion_evidence(
        conn, item, test_target=test_target, repo_id=repo_id, status="done"
    )
    if not force and not assessment.verified:
        raise DoneGateError(
            f"{item.key} lacks matching completion evidence ({assessment.reason});"
            f" run `oni test {item.key}` or record --not-applicable with a reason,"
            f" or override with --force --reason '...'"
        )
    if force and not (reason or "").strip():
        raise DoneGateError(
            f"forcing {item.key} done requires"
            f" --reason; overrides are recorded and show up in the digest"
        )
    return reason.strip() if force else None


def update_item(
    conn: sqlite3.Connection,
    key: str,
    *,
    title: str | None = None,
    body: str | None = None,
    status: str | None = None,
    type: str | None = None,
    priority: int | None = None,
    position: float | None = None,
    test_target: str | None = None,
    test_status: str | None = None,
    repo_id: int | None = None,
    due: str | None = None,
    clear_due: bool = False,
    force: bool = False,
    reason: str | None = None,
    actor: str = "human",
    expected_revision: int | None = None,
    session: str | None = None,
    claim_token: str | None = None,
    override_claim: bool = False,
    append: str | None = None,
    release: bool = False,
    at: str | None = None,
) -> Item:
    """Update fields, writing one event per field that actually changed.

    ``append`` adds text to the body after one blank line (body only if empty).
    ``release`` also drops the caller's claim in the same update, so both
    happen or neither; it needs the caller's current claim credentials.

    Setting ``status='done'`` stamps ``done_at`` on the first transition only, so
    reruns are idempotent; moving off ``done`` clears it.

    Returns:
        The item after the update.

    Raises:
        KeyError: no such item.
        DoneGateError: ``status='done'`` on a task whose test is not green.
        runner.TargetError: ``test_target`` is unsafe or escapes the repo.
        sqlite3.IntegrityError: a value violates a CHECK constraint.
    """
    if clear_due and due is not None:
        raise ValueError("due and clear_due cannot be used together")
    if append is not None and body is not None:
        raise ValueError("append and body cannot be used together")
    expected = _require_revision(expected_revision)
    conn.execute("BEGIN IMMEDIATE")
    try:
        ts = at or keys.now()
        raw_before = _claim_row(conn, key)
        _check_revision(raw_before, expected)
        override = _authorize_claim(
            raw_before, owner=actor, session=session, token=claim_token, now=ts,
            override_claim=override_claim, reason=reason, actor=actor,
        )
        if release and not (
            session is not None and claim_token is not None
            and _claim_matches(
                raw_before, owner=actor, session=session, token=claim_token, now=ts
            )
        ):
            raise ClaimError(f"{key} claim generation is not current")
        before = Item.from_row(raw_before)
        if append is not None:
            text = re.sub(r"\A(?:[ \t]*\r?\n)+|(?:\r?\n[ \t]*)+\Z", "", append)
            if text.strip():
                body = f"{before.body.rstrip()}\n\n{text}" if before.body.strip() else text
        proposed = {
            "title": title, "body": body, "status": status, "type": type,
            "priority": priority, "position": position, "test_target": test_target,
            "test_status": test_status, "repo_id": repo_id, "due": due,
        }
        changes = {
            f: v for f, v in proposed.items()
            if v is not None and v != getattr(before, f)
        }
        if clear_due and before.due is not None:
            changes["due"] = None
        if not changes and override is None and not release:
            conn.commit()
            return before

        if "test_target" in changes:
            effective_repo_id = changes.get("repo_id", before.repo_id)
            runner.validate_target(changes["test_target"], _repo_path(conn, effective_repo_id))

        forced_reason: str | None = None
        if changes.get("status") == "done":
            forced_reason = _check_done_gate(
                conn,
                before,
                test_target=changes.get("test_target", before.test_target),
                repo_id=changes.get("repo_id", before.repo_id),
                force=force,
                reason=reason,
            )

        assignments = [f"{field} = ?" for field in changes]
        params: list[object] = list(changes.values())
        if "status" in changes:
            if changes["status"] == "done":
                assignments.append("done_at = ?")
                params.append(ts)
            elif before.status == "done":
                assignments.append("done_at = NULL")
        if override is not None or release:
            assignments.extend([
                "claim_owner = NULL", "claim_session = NULL", "claim_token = NULL",
                "claim_expires_at = NULL",
            ])
        assignments.extend(["revision = revision + 1", "updated_at = ?"])
        params.extend([ts, before.id, expected])
        changed = conn.execute(
            f"UPDATE item SET {', '.join(assignments)} WHERE id = ? AND revision = ?", params
        )
        if changed.rowcount != 1:
            raise RevisionConflict(f"{key} changed concurrently")
        for field, value in changes.items():
            events.record(
                conn, field=field, old=str(getattr(before, field)), new=str(value),
                item_key=key, actor=actor, at=ts,
            )
        if override is not None:
            _record_override(conn, key=key, payload=override, actor=actor, at=ts)
        if release:
            events.record(
                conn, field="claim_released", new=_claim_event_payload(raw_before),
                item_key=key, actor=actor, at=ts,
            )
        if forced_reason is not None:
            events.record(
                conn, field="done_forced", old=before.test_status, new=forced_reason,
                item_key=key, actor=actor, at=ts,
            )
        _revision_event(conn, key=key, old=expected, new=expected + 1, actor=actor, at=ts)
        conn.commit()
        return require_item(conn, key)
    except Exception:
        conn.rollback()
        raise


def move_item(
    conn: sqlite3.Connection,
    key: str,
    new_parent_key: str | None,
    *,
    actor: str = "human",
    expected_revision: int | None = None,
    session: str | None = None,
    claim_token: str | None = None,
    override_claim: bool = False,
    reason: str | None = None,
    at: str | None = None,
) -> Item:
    """Reparent an item and rewrite the materialized path of its whole subtree.

    The key never changes — only ``path`` and ``parent_id`` do — so every existing
    reference to this item stays valid.

    Raises:
        KeyError: the item or the new parent does not exist.
        ValueError: a non-project is moved to no parent, or the new parent is
            the item itself or one of its descendants.
        sqlite3.IntegrityError: the new parent's kind cannot hold this kind.
    """
    expected = _require_revision(expected_revision)
    conn.execute("BEGIN IMMEDIATE")
    try:
        ts = at or keys.now()
        raw_before = _claim_row(conn, key)
        _check_revision(raw_before, expected)
        root_override = _authorize_claim(
            raw_before, owner=actor, session=session, token=claim_token, now=ts,
            override_claim=override_claim, reason=reason, actor=actor,
        )
        before = Item.from_row(raw_before)
        require_parent_key(before.kind, new_parent_key)
        if new_parent_key is None:
            new_parent_id, new_path = None, before.key
        else:
            parent = require_item(conn, new_parent_key)
            if parent.path == before.path or parent.path.startswith(f"{before.path}/"):
                raise ValueError(f"{new_parent_key} is {key} or a descendant of it")
            new_parent_id, new_path = parent.id, f"{parent.path}/{before.key}"
        if before.parent_id == new_parent_id:
            if root_override is not None:
                changed = conn.execute(
                    "UPDATE item SET claim_owner = NULL, claim_session = NULL, "
                    "claim_token = NULL, claim_expires_at = NULL, revision = revision + 1, "
                    "updated_at = ? WHERE id = ? AND revision = ?",
                    (ts, before.id, expected),
                )
                if changed.rowcount != 1:
                    raise RevisionConflict(f"{key} changed concurrently")
                _record_override(conn, key=key, payload=root_override, actor=actor, at=ts)
                _revision_event(conn, key=key, old=expected, new=expected + 1, actor=actor, at=ts)
            conn.commit()
            return require_item(conn, key)

        rows = conn.execute(
            "SELECT * FROM item WHERE path = ? OR path LIKE ? ORDER BY length(path), id",
            (before.path, f"{before.path}/%"),
        ).fetchall()
        overrides: dict[int, str] = {}
        for row in rows[1:]:
            if row["claim_owner"] is not None:
                if not override_claim:
                    raise ClaimError(
                        f"{row['key']} is a claimed descendant; release it or use --override-claim --reason"
                    )
                descendant_override = _authorize_claim(
                    row, owner=None, session=None, token=None, now=ts,
                    override_claim=True, reason=reason, actor=actor,
                )
                assert descendant_override is not None
                overrides[row["id"]] = descendant_override
        if root_override is not None:
            overrides[raw_before["id"]] = root_override

        for row in rows:
            is_root = row["id"] == raw_before["id"]
            old_path = row["path"]
            path = new_path if is_root else new_path + old_path[len(before.path):]
            assignments = ["path = ?", "updated_at = ?", "revision = revision + 1"]
            params: list[object] = [path, ts]
            if is_root:
                assignments.insert(0, "parent_id = ?")
                params.insert(0, new_parent_id)
            if row["id"] in overrides:
                assignments.extend([
                    "claim_owner = NULL", "claim_session = NULL", "claim_token = NULL",
                    "claim_expires_at = NULL",
                ])
            params.extend([row["id"], row["revision"]])
            changed = conn.execute(
                f"UPDATE item SET {', '.join(assignments)} WHERE id = ? AND revision = ?", params
            )
            if changed.rowcount != 1:
                raise RevisionConflict(f"{row['key']} changed concurrently")
            if is_root:
                events.record(conn, field="moved", old=old_path, new=path,
                              item_key=row["key"], actor=actor, at=ts)
            else:
                events.record(conn, field="path", old=old_path, new=path,
                              item_key=row["key"], actor=actor, at=ts)
            if row["id"] in overrides:
                _record_override(conn, key=row["key"], payload=overrides[row["id"]], actor=actor, at=ts)
            _revision_event(conn, key=row["key"], old=row["revision"],
                            new=row["revision"] + 1, actor=actor, at=ts)
        conn.commit()
        return require_item(conn, key)
    except Exception:
        conn.rollback()
        raise


def record_test_result(
    conn: sqlite3.Connection,
    key: str,
    run: runner.TestRun,
    *,
    actor: str = "human",
    expected_revision: int | None = None,
    session: str | None = None,
    claim_token: str | None = None,
    override_claim: bool = False,
    reason: str | None = None,
    evidence: dict[str, object] | None = None,
    at: str | None = None,
) -> Item:
    """Store the outcome of one test execution.

    Writes ``test_status`` and ``test_ran_at`` and appends a ``test_status``
    event — always, even when the status did not change. Unlike a field edit, a
    test run is an observation, and time-in-red is derived by counting them.

    A timed-out run gets a second ``test_timeout`` event, so an infrastructure
    problem is distinguishable from a genuine failure in the digest.

    A run whose verdict did not come from the exit code — a target that matched
    no test, a command that wrote no report — gets a ``test_reason`` event
    carrying that explanation. Otherwise "red on exit 0" would be unreadable
    three days later.

    Raises:
        KeyError: no such item.
    """
    expected = _require_revision(expected_revision)
    conn.execute("BEGIN IMMEDIATE")
    try:
        ts = at or keys.now()
        raw_before = _claim_row(conn, key)
        _check_revision(raw_before, expected)
        override = _authorize_claim(
            raw_before, owner=actor, session=session, token=claim_token, now=ts,
            override_claim=override_claim, reason=reason, actor=actor,
        )
        before = Item.from_row(raw_before)
        check_result = _check_result(evidence, run=run, item=before)
        assignments = ["test_status = ?", "test_ran_at = ?", "last_check = ?", "updated_at = ?", "revision = revision + 1"]
        params: list[object] = [run.status, ts, check_result, ts]
        if override is not None:
            assignments.extend([
                "claim_owner = NULL", "claim_session = NULL", "claim_token = NULL",
                "claim_expires_at = NULL",
            ])
        params.extend([before.id, expected])
        changed = conn.execute(
            f"UPDATE item SET {', '.join(assignments)} WHERE id = ? AND revision = ?", params
        )
        if changed.rowcount != 1:
            raise RevisionConflict(f"{key} changed concurrently")
        events.record(conn, field="test_status", old=before.test_status, new=run.status,
                      item_key=key, actor=actor, at=ts)
        events.record(conn, field="check_result", old=None, new=check_result,
                      item_key=key, actor=actor, at=ts)
        if override is not None:
            _record_override(conn, key=key, payload=override, actor=actor, at=ts)
        if run.reason:
            events.record(conn, field="test_reason", old=None, new=run.reason,
                          item_key=key, actor=actor, at=ts)
        if run.timed_out:
            events.record(conn, field="test_timeout", old=None,
                          new=f"killed after {run.duration_s:.0f}s", item_key=key, actor=actor, at=ts)
        _revision_event(conn, key=key, old=expected, new=expected + 1, actor=actor, at=ts)
        conn.commit()
        return require_item(conn, key)
    except Exception:
        conn.rollback()
        raise
