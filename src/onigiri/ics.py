"""The calendar projection: items with a due date, as RFC 5545 text.

Hand-rolled rather than delegated to a package, because the subset a due date
needs is small and this project has no runtime dependencies. Two details are
where every hand-rolled implementation goes wrong, and both are tested: lines
fold at 75 **octets** and a fold must never split a multi-byte character, and an
all-day ``DTEND`` is **exclusive**.

Nothing reads this back. Deleting the file is a rebuild, never data loss.
"""

from __future__ import annotations

import hashlib
import http.server
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from onigiri import config, db, keys, query
from onigiri.models import Item

PRODID = "-//onigiri//oni//EN"
CALENDAR_PATH = "/calendar.ics"

#: Bind address. Apple Calendar fetches from this machine, so loopback is
#: enough. Google fetches subscribed URLs from Google's servers, where
#: 127.0.0.1 means nothing — reaching it would mean publishing your task titles
#: at a guessable address, so a routable bind is refused rather than configured.
HOST = "127.0.0.1"
LOOPBACK: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

#: RFC 5545 §3.1: content lines are folded at 75 octets, excluding the CRLF.
LINE_LIMIT = 75

#: `due <= FAR_FUTURE` is how "has a due date at all" is spelled with the one
#: filter query.list_items offers. Cheaper than a second parameter nothing else
#: would use.
FAR_FUTURE = "9999-12-31"
LIMIT = 5000

#: VEVENT has no COMPLETED — that value belongs to VTODO. A finished item is
#: still a confirmed event that happened.
STATUS: dict[str, str] = {
    "backlog": "CONFIRMED",
    "working": "CONFIRMED",
    "waiting": "TENTATIVE",
    "done": "CONFIRMED",
    "dropped": "CANCELLED",
}


def uid(key: str) -> str:
    """A stable UID for an item key.

    Subscribed calendars match on UID, so this must not drift: the same task
    must update in place rather than appear twice.
    """
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    return f"{digest}@onigiri.local"


def escape(text: str) -> str:
    """Escape RFC 5545 TEXT. Backslash first, or the other escapes get eaten."""
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def fold(line: str) -> str:
    """Fold one content line at 75 octets, never mid-character.

    Continuation lines begin with a single space, which is not part of the
    value, so each one carries a byte less than the first.
    """
    raw = line.encode("utf-8")
    if len(raw) <= LINE_LIMIT:
        return line
    chunks: list[str] = []
    start = 0
    limit = LINE_LIMIT
    while start < len(raw):
        end = min(start + limit, len(raw))
        # 0b10xxxxxx is a UTF-8 continuation byte: back off until `end` sits on
        # a character boundary.
        while end < len(raw) and (raw[end] & 0xC0) == 0x80:
            end -= 1
        chunks.append(raw[start:end].decode("utf-8"))
        start = end
        limit = LINE_LIMIT - 1
    return "\r\n ".join(chunks)


def sequence(conn: sqlite3.Connection, key: str) -> int:
    """Revision number for an item, derived from its event count.

    The event log is append-only, so this only ever grows — which is exactly
    what SEQUENCE requires, and it needs no column of its own.
    """
    row = conn.execute(
        "SELECT count(*) FROM event WHERE item_key = ?", (key,)
    ).fetchone()
    return int(row[0])


def _description(item: Item) -> str:
    return f"status: {item.status}\ntest: {item.test_status}\npath: {item.path}"


def event_lines(conn: sqlite3.Connection, item: Item, *, dtstamp: str) -> list[str]:
    """One VEVENT, folded.

    Raises:
        AssertionError: ``item.due`` is ``None``. Callers filter on ``due``
            first; :func:`render` is the only caller and already does.
        ValueError: ``item.due`` is not a valid ISO date.
    """
    assert item.due is not None  # callers filter on `due`; render() is the only one
    start = date.fromisoformat(item.due)
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid(item.key)}",
        f"SEQUENCE:{sequence(conn, item.key)}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART;VALUE=DATE:{start.strftime('%Y%m%d')}",
        # Exclusive, per RFC 5545 §3.8.2.2. A task due the 4th ends on the 5th;
        # the day-early bug is what this line exists to not have.
        f"DTEND;VALUE=DATE:{(start + timedelta(days=1)).strftime('%Y%m%d')}",
        f"SUMMARY:{escape(f'{item.key} {item.title}')}",
        f"DESCRIPTION:{escape(_description(item))}",
        f"STATUS:{STATUS[item.status]}",
        "END:VEVENT",
    ]
    return [fold(line) for line in lines]


def render(conn: sqlite3.Connection, *, at: str | None = None) -> str:
    """The whole calendar as RFC 5545 text, CRLF-terminated.

    Args:
        conn: Open database connection.
        at: Injected clock, used for DTSTAMP. Defaults to now.
    """
    ts = at or keys.now()
    dtstamp = f"{ts.replace('-', '').replace(':', '')}Z"
    rows = sorted(
        query.list_items(conn, due_before=FAR_FUTURE, limit=LIMIT),
        key=lambda i: i.key,  # priority orders `oni ls`; a diffed file wants keys
    )
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Onigiri",
    ]
    for item in rows:
        lines += event_lines(conn, item, dtstamp=dtstamp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def default_path() -> Path:
    """Where ``oni export --ics`` writes when given no path."""
    return config.home() / "calendar.ics"


def write(
    conn: sqlite3.Connection,
    path: Path | str | None = None,
    *,
    at: str | None = None,
) -> Path:
    """Render the calendar to a file. Returns the path written."""
    target = Path(path) if path is not None else default_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    # newline="" or Python translates the \n half of every CRLF again, and the
    # file ships with \r\r\n on any platform whose linesep is not \n.
    target.write_text(render(conn, at=at), encoding="utf-8", newline="")
    return target


def make_handler(db_path: Path) -> type[http.server.BaseHTTPRequestHandler]:
    """A handler that renders the calendar from ``db_path`` on every GET.

    A connection per request, because a sqlite3 connection belongs to the thread
    that made it and this server is threaded. Read-only, because a calendar feed
    has no business writing.
    """

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 — the name http.server dispatches on
            if self.path.split("?", 1)[0] != CALENDAR_PATH:
                self.send_error(404, "no such calendar")
                return
            conn = db.connect(db_path, read_only=True)
            try:
                body = render(conn).encode("utf-8")
            finally:
                conn.close()
            self.send_response(200)
            self.send_header("Content-Type", "text/calendar; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            """Silence. Calendar.app polls every five minutes, forever, and a
            launchd log nobody can read past is the same as no log."""

    return Handler


def serve(
    *, db_path: Path, port: int, host: str = HOST
) -> http.server.ThreadingHTTPServer:
    """Bind the calendar server. The caller runs ``serve_forever``.

    Args:
        db_path: Database to render from.
        port: TCP port. 0 asks the OS for a free one, which is what tests use.
        host: Bind address. Must be loopback.

    Raises:
        ValueError: ``host`` is routable. See :data:`HOST`.
    """
    if host not in LOOPBACK:
        raise ValueError(
            f"refusing to bind {host!r}: the calendar serves loopback only, and a"
            f" reachable feed publishes your task titles at a guessable address"
        )
    return http.server.ThreadingHTTPServer((host, port), make_handler(db_path))
