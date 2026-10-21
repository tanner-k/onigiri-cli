"""The web UI — server-rendered, loopback only, no build step.

There is no authentication because there is no account: the security model is
a loopback bind plus the Host check below. Both are load-bearing. A localhost
server that mutates data is reachable from any page the user visits via DNS
rebinding — the attacker's hostname re-resolves to 127.0.0.1 and the browser
sends the request with the attacker's Host header — so refusing a non-loopback
Host is what makes "it's only on localhost" actually true.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware

from onigiri import config, db, ics

HERE = Path(__file__).parent
TEMPLATES = HERE / "templates"
STATIC = HERE / "static"

#: Host header values that mean "this machine". Ports are stripped before the
#: comparison, so 127.0.0.1:8766 and [::1]:8766 both pass. An empty or absent
#: Host is deliberately **not** here: this check is the security model, and a
#: model that fails open on a missing header is not one.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})

templates = Jinja2Templates(directory=str(TEMPLATES))


def asset_version(name: str) -> int:
    """Return a local first-party static asset's modification timestamp."""
    return (STATIC / name).stat().st_mtime_ns


templates.env.globals["asset_version"] = asset_version


def _hostname(header: str) -> str:
    """Strip the port from a Host header, IPv6 brackets included.

    A trailing ``:`` group is removed only when it is entirely digits. Stripping
    whatever follows the last colon would accept ``localhost:8766@evil.com`` as
    ``localhost`` — a browser cannot send that (``Host`` is a forbidden header
    derived from the parsed URL authority), but a guard that is the whole
    security model should not depend on the caller being a browser.
    """
    host = header.strip().lower()
    if host.startswith("["):
        bracket, _, rest = host.partition("]")
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return host  # junk after the literal — fail closed
        return bracket + "]"
    name, sep, port = host.rpartition(":")
    if sep and port.isdigit():
        return name
    return host


class HostGuard(BaseHTTPMiddleware):
    """Refuse any request whose Host header is not this machine."""

    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        if _hostname(request.headers.get("host", "")) not in LOOPBACK_HOSTS:
            return PlainTextResponse(
                "Onigiri serves 127.0.0.1 only. This request arrived with a "
                "different Host header, which is what a DNS-rebinding attack "
                "looks like.",
                status_code=421,
            )
        return await call_next(request)


def get_conn() -> Iterator[sqlite3.Connection]:
    """A read-only connection for the life of one request."""
    conn = db.connect(config.db_path(), read_only=True)
    try:
        yield conn
    finally:
        conn.close()


def get_writable_conn() -> Iterator[sqlite3.Connection]:
    """A read-write connection for the life of one request.

    Separate from :func:`get_conn` so a GET route cannot write by accident —
    the route's own signature declares which it needs.

    There is a third, unenforced defence on every route using this
    connection, beyond the loopback bind and the Host check documented in
    ``docs/web.md``: each takes a Pydantic ``BaseModel`` body, and FastAPI
    only parses a request body as JSON for an ``application/*+json``
    Content-Type. A cross-origin form POST sends
    ``application/x-www-form-urlencoded`` or ``text/plain``, which Pydantic
    then rejects with 422 before any handler code runs — no CORS headers are
    set, so a `fetch` with an explicit `application/json` header is
    preflighted and blocked instead. This is a property of how these routes
    accept input, not a check Onigiri performs: a future endpoint that reads
    its body with ``Form(...)`` instead of a Pydantic model opts back into
    exactly what a form POST can already do.
    """
    conn = db.connect(config.db_path())
    try:
        yield conn
    finally:
        conn.close()


def create_app() -> FastAPI:
    """Build the app. Import-time side effects would break the CLI's startup."""
    from onigiri.web import api, views

    application = FastAPI(title="Onigiri", docs_url="/api/docs")
    application.add_middleware(HostGuard)
    application.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
    application.include_router(views.router)

    @application.exception_handler(views.UnknownProject)
    async def unknown_project(request: Request, exc: views.UnknownProject):  # type: ignore[no-untyped-def]
        # A stale bookmark must land on a page that can leave the bad scope.
        conn = db.connect(config.db_path(), read_only=True)
        try:
            context = views.project_context(request, conn, None)
        finally:
            conn.close()
        return templates.TemplateResponse(
            request, "404.html", {**context, "key": None, "missing_project": exc.key},
            status_code=404,
        )

    application.include_router(api.router)
    return application


def serve(*, host: str = ics.HOST, port: int = 8766) -> None:
    """Run the UI.

    Raises:
        ValueError: ``host`` is routable. Same refusal as :func:`ics.serve` —
            a routable bind publishes your task titles at a guessable address.
    """
    if host not in ics.LOOPBACK:
        raise ValueError(
            f"refusing to bind {host!r}: the web UI serves loopback only"
            f" ({', '.join(sorted(ics.LOOPBACK))})"
        )
    # `oni serve` reaches here with the schema already applied, but serve() is
    # also called directly, and a first run should not 500 on a missing table.
    conn = db.connect(config.db_path())
    try:
        db.init_schema(conn)
    finally:
        conn.close()
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")
