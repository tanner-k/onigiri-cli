import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from onigiri import db, items


NOW = "2026-08-03T12:00:00"
EXPIRED = "2026-08-03T12:00:11"


def _item(conn: sqlite3.Connection) -> str:
    return items.create_item(
        conn, kind="project", title="Auth", project_slug="AUTH", at=NOW
    ).key


def _state(conn: sqlite3.Connection, key: str) -> tuple[tuple[object, ...], list[tuple[object, ...]]]:
    row = conn.execute(
        "SELECT revision,claim_owner,claim_session,claim_token,claim_expires_at FROM item WHERE key = ?",
        (key,),
    ).fetchone()
    events = conn.execute(
        "SELECT field,old,new,actor FROM event WHERE item_key = ? ORDER BY id", (key,)
    ).fetchall()
    return tuple(row), [tuple(event) for event in events]


def test_claim_acquires_a_generation_without_exposing_its_token_in_item_or_events(
    conn: sqlite3.Connection,
) -> None:
    key = _item(conn)

    result = items.claim(
        conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:one", session="run-1", lease_seconds=10, at=NOW
    )

    assert result.claim_token
    assert result.item.claim_owner == "agent:one"
    assert result.item.claim_session == "run-1"
    assert result.item.claim_expires_at == "2026-08-03T12:00:10"
    assert result.item.revision == 2
    assert not hasattr(result.item, "claim_token")
    payloads = [json.loads(row[2]) for row in _state(conn, key)[1] if row[0].startswith("claim_")]
    assert payloads == [{"expires_at": "2026-08-03T12:00:10", "owner": "agent:one", "session": "run-1"}]
    assert result.claim_token not in str(_state(conn, key)[1])


def test_claim_requires_explicit_takeover_after_expiry_and_rotates_generation(
    conn: sqlite3.Connection,
) -> None:
    key = _item(conn)
    first = items.claim(conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:one", session="run-1", lease_seconds=10, at=NOW)
    before = _state(conn, key)

    with pytest.raises(items.ClaimError, match="takeover"):
        items.claim(conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:two", session="run-2", at=EXPIRED)

    assert _state(conn, key) == before
    reclaimed = items.claim(
        conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:two", session="run-2", takeover=True, at=EXPIRED
    )
    assert reclaimed.claim_token != first.claim_token
    assert reclaimed.item.revision == 3
    assert conn.execute(
        "SELECT field FROM event WHERE item_key = ? ORDER BY id DESC LIMIT 2", (key,)
    ).fetchall()[1][0] == "claim_reclaimed"


def test_renew_and_release_reject_an_expired_generation_after_reclaim(
    conn: sqlite3.Connection,
) -> None:
    key = _item(conn)
    first = items.claim(conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:one", session="run-1", lease_seconds=10, at=NOW)
    reclaimed = items.claim(
        conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:two", session="run-2", takeover=True, at=EXPIRED
    )
    before = _state(conn, key)

    with pytest.raises(items.ClaimError):
        items.renew(
            conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:one", session="run-1", token=first.claim_token, at=EXPIRED
        )
    with pytest.raises(items.ClaimError):
        items.release(
            conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:one", session="run-1", token=first.claim_token, at=EXPIRED
        )

    assert _state(conn, key) == before
    renewed = items.renew(
        conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:two", session="run-2", token=reclaimed.claim_token, at=EXPIRED
    )
    assert renewed.claim_token == reclaimed.claim_token
    assert renewed.item.revision == 4
    released = items.release(
        conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:two", session="run-2", token=reclaimed.claim_token, at=EXPIRED
    )
    assert (released.claim_owner, released.claim_session, released.claim_expires_at) == (None, None, None)
    assert released.revision == 5


@pytest.mark.parametrize("lease_seconds", [0, -1, 86401, True, "30"])
def test_claim_rejects_invalid_lease_without_writing(
    conn: sqlite3.Connection, lease_seconds: object
) -> None:
    key = _item(conn)
    before = _state(conn, key)

    with pytest.raises(ValueError, match="lease_seconds"):
        items.claim(conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:one", session="run-1", lease_seconds=lease_seconds, at=NOW)  # type: ignore[arg-type]

    assert _state(conn, key) == before


def test_competing_connections_have_one_claim_winner(tmp_path: Path) -> None:
    path = tmp_path / "race.db"
    setup = db.connect(path)
    db.init_schema(setup)
    key = _item(setup)
    setup.close()
    barrier = threading.Barrier(2)

    def compete(owner: str) -> str:
        connection = db.connect(path)
        try:
            barrier.wait()
            return items.claim(connection, key, expected_revision=items.require_item(connection, key).revision, owner=owner, session=owner, at=NOW).item.claim_owner or ""
        except (items.ClaimError, items.RevisionConflict):
            return "lost"
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(compete, ("agent:one", "agent:two")))

    assert outcomes.count("lost") == 1
    assert {outcome for outcome in outcomes if outcome != "lost"} <= {"agent:one", "agent:two"}


def test_event_failure_rolls_back_claim_and_revision(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = _item(conn)
    before = _state(conn, key)

    def fail_event(*args: object, **kwargs: object) -> None:
        raise RuntimeError("event sink failed")

    monkeypatch.setattr(items.events, "record", fail_event)
    with pytest.raises(RuntimeError, match="event sink failed"):
        items.claim(conn, key, expected_revision=items.require_item(conn, key).revision, owner="agent:one", session="run-1", at=NOW)

    assert _state(conn, key) == before
