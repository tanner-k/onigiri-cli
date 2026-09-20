import sqlite3
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from onigiri import db, ics, items


def _due(conn: sqlite3.Connection, title: str, due: str | None) -> str:
    """One valid rooted task with a due date."""
    project = items.get_item(conn, "CAL")
    if project is None:
        project = items.create_item(conn, kind="project", title="Calendar", project_slug="CAL")
    epic = items.create_item(conn, kind="epic", title="Schedule", parent_key=project.key)
    story = items.create_item(conn, kind="story", title=title, parent_key=epic.key)
    return items.create_item(
        conn, kind="task", title=title, parent_key=story.key, due=due,
        at="2026-08-04T09:00:00",
    ).key


def _unfold(text: str) -> str:
    """Reverse RFC 5545 folding: a CRLF followed by one space is not a break."""
    return text.replace("\r\n ", "")


def test_fold_leaves_a_short_line_alone() -> None:
    assert ics.fold("SUMMARY:hello") == "SUMMARY:hello"


def test_fold_breaks_at_75_octets_with_a_leading_space() -> None:
    folded = ics.fold("SUMMARY:" + "a" * 200)
    lines = folded.split("\r\n")
    assert len(lines[0].encode("utf-8")) <= ics.LINE_LIMIT
    assert all(line.startswith(" ") for line in lines[1:])
    assert _unfold(folded) == "SUMMARY:" + "a" * 200


def test_fold_never_splits_a_multibyte_character() -> None:
    # "é" is two octets; a naive 75-character fold splits one in half and the
    # whole calendar becomes undecodable.
    folded = ics.fold("SUMMARY:" + "é" * 100)
    for line in folded.split("\r\n"):
        line.encode("utf-8").decode("utf-8")  # must not raise
    assert _unfold(folded) == "SUMMARY:" + "é" * 100


def test_escape_handles_backslash_semicolon_comma_and_newline() -> None:
    assert ics.escape("a\\b;c,d\ne") == "a\\\\b\\;c\\,d\\ne"


def test_escape_leaves_a_colon_alone() -> None:
    # RFC 5545 escapes ; , \ and newline in TEXT. A colon is not on that list.
    assert ics.escape("see: this") == "see: this"


def test_uid_is_stable_for_a_key() -> None:
    assert ics.uid("AUTH-3") == ics.uid("AUTH-3")


def test_uid_differs_between_keys() -> None:
    assert ics.uid("AUTH-3") != ics.uid("AUTH-4")


def test_sequence_grows_with_the_event_log(conn: sqlite3.Connection) -> None:
    key = _due(conn, "Ship", "2026-08-04")
    before = ics.sequence(conn, key)
    items.update_item(conn, key, expected_revision=items.require_item(conn, key).revision, title="Ship it", at="2026-08-04T10:00:00")
    assert ics.sequence(conn, key) > before


def test_all_day_dtend_is_the_following_day(conn: sqlite3.Connection) -> None:
    _due(conn, "Ship", "2026-08-04")
    text = ics.render(conn, at="2026-08-04T09:00:00")
    assert "DTSTART;VALUE=DATE:20260804" in text
    assert "DTEND;VALUE=DATE:20260805" in text


def test_status_maps_dropped_to_cancelled(conn: sqlite3.Connection) -> None:
    key = _due(conn, "Ship", "2026-08-04")
    items.update_item(conn, key, expected_revision=items.require_item(conn, key).revision, status="dropped", at="2026-08-04T10:00:00")
    assert "STATUS:CANCELLED" in ics.render(conn, at="2026-08-04T11:00:00")


def test_status_maps_waiting_to_tentative(conn: sqlite3.Connection) -> None:
    key = _due(conn, "Ship", "2026-08-04")
    items.update_item(conn, key, expected_revision=items.require_item(conn, key).revision, status="waiting", at="2026-08-04T10:00:00")
    assert "STATUS:TENTATIVE" in ics.render(conn, at="2026-08-04T11:00:00")


def test_render_uses_crlf_throughout(conn: sqlite3.Connection) -> None:
    _due(conn, "Ship", "2026-08-04")
    text = ics.render(conn, at="2026-08-04T09:00:00")
    assert "\r\n" in text
    assert "\n" not in text.replace("\r\n", "")


def test_render_omits_items_with_no_due_date(conn: sqlite3.Connection) -> None:
    _due(conn, "Dated", "2026-08-04")
    _due(conn, "Undated", None)
    text = ics.render(conn, at="2026-08-04T09:00:00")
    assert text.count("BEGIN:VEVENT") == 1
    assert "Undated" not in text


def test_render_is_ordered_by_key(conn: sqlite3.Connection) -> None:
    first = _due(conn, "Alpha", "2026-08-09")
    second = _due(conn, "Beta", "2026-08-04")
    items.update_item(conn, second, expected_revision=items.require_item(conn, second).revision, priority=9, at="2026-08-04T10:00:00")
    text = ics.render(conn, at="2026-08-04T11:00:00")
    # Priority orders `oni ls`; it must not reorder a file that gets diffed.
    assert text.index(ics.uid(first)) < text.index(ics.uid(second))


def test_regenerating_produces_identical_bytes(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """Spec §15: deleting a derived artifact must be a rebuild, never a change."""
    _due(conn, "Ship", "2026-08-04")
    target = tmp_path / "calendar.ics"
    ics.write(conn, target, at="2026-08-04T09:00:00")
    first = target.read_bytes()
    target.unlink()
    ics.write(conn, target, at="2026-08-04T09:00:00")
    assert target.read_bytes() == first


def test_write_does_not_translate_the_line_endings(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    _due(conn, "Ship", "2026-08-04")
    target = ics.write(conn, tmp_path / "calendar.ics", at="2026-08-04T09:00:00")
    assert b"\r\r\n" not in target.read_bytes()


def test_serve_refuses_a_routable_host(tmp_path: Path) -> None:
    # The Google catch: a subscribable URL Google can reach is a URL anyone can
    # reach, and the payload is your task titles.
    with pytest.raises(ValueError, match="loopback"):
        ics.serve(db_path=tmp_path / "x.db", port=0, host="0.0.0.0")


def test_the_server_returns_the_calendar(tmp_path: Path) -> None:
    path = tmp_path / "serve.db"
    conn = db.connect(path)
    db.init_schema(conn)
    _due(conn, "Ship", "2026-08-04")
    conn.close()

    server = ics.serve(db_path=path, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        url = f"http://{host}:{port}{ics.CALENDAR_PATH}"
        with urllib.request.urlopen(url, timeout=5) as response:
            body = response.read().decode("utf-8")
            content_type = response.headers["Content-Type"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert body.startswith("BEGIN:VCALENDAR")
    assert "Ship" in body
    assert content_type == "text/calendar; charset=utf-8"


def test_the_server_404s_on_any_other_path(tmp_path: Path) -> None:
    path = tmp_path / "serve.db"
    conn = db.connect(path)
    db.init_schema(conn)
    conn.close()

    server = ics.serve(db_path=path, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(f"http://{host}:{port}/secrets", timeout=5)
        assert caught.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
