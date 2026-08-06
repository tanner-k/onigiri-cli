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
from fastapi import Depends, FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware

from onigiri import config, db, ics

HERE = Path(__file__).parent
TEMPLATES = HERE / "templates"
STATIC = HERE / "static"

#: Host header values that mean "this machine". Ports are stripped before the
#: comparison, so 127.0.0.1:8766 and [::1]:8766 both pass.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]", ""})

templates = Jinja2Templates(directory=str(TEMPLATES))


def _hostname(header: str) -> str:
    """Strip the port from a Host header, IPv6 brackets included."""
    host = header.strip().lower()
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.rsplit(":", 1)[0] if ":" in host else host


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
    db.init_schema(db.connect(config.db_path()))
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")
