"""The web UI — server-rendered, loopback only, no build step.

There is no authentication because there is no account: the security model is
a loopback bind plus the Host check below. Both are load-bearing. A localhost
server that mutates data is reachable from any page the user visits via DNS
rebinding — the attacker's hostname re-resolves to 127.0.0.1 and the browser
sends the request with the attacker's Host header — so refusing a non-loopback
Host is what makes "it's only on localhost" actually true.

Writes also pass :class:`MutationGuard` (same-origin, JSON only), the CSRF
shape the Host check cannot see. The desktop window, and only it, adds a
per-launch session (:class:`DesktopGuard`); ``oni serve`` stays account-free.
"""

from __future__ import annotations

import hmac
import secrets
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware

from onigiri import config, db, ics

if TYPE_CHECKING:
    from onigiri.agent_sessions import SessionManager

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


#: Methods that never change state. Every other method is a write.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _is_json(content_type: str) -> bool:
    """``application/json`` or an ``application/*+json`` suffix type."""
    media = content_type.partition(";")[0].strip().lower()
    return media == "application/json" or (
        media.startswith("application/") and media.endswith("+json")
    )


class MutationGuard(BaseHTTPMiddleware):
    """Refuse a write that a page on another origin could have sent.

    Runs inside :class:`HostGuard`, so ``Host`` already names this machine.
    A supplied ``Origin`` must be exactly this server's own origin — the
    ``Host`` check alone passes a direct cross-site POST to ``127.0.0.1``,
    because its ``Host`` really is ``127.0.0.1``. An absent ``Origin`` is a
    machine caller (``curl``, a script): browsers attach ``Origin`` to every
    POST, so allowing its absence reopens nothing a browser can reach.

    The body must be declared JSON. A cross-site form or ``no-cors`` fetch can
    send ``text/plain``, form encodings, or no ``Content-Type`` at all without
    a preflight; refusing those here makes the rule Onigiri's own instead of
    a side effect of FastAPI's version-dependent body parsing.
    """

    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.method not in SAFE_METHODS:
            origin = request.headers.get("origin")
            own = f"http://{request.headers.get('host', '').strip().lower()}"
            if origin is not None and origin.strip().lower() != own:
                return PlainTextResponse(
                    "Onigiri refuses writes from another origin.", status_code=403
                )
            if not _is_json(request.headers.get("content-type", "")):
                return PlainTextResponse(
                    "Onigiri accepts writes as JSON only.", status_code=415
                )
        return await call_next(request)


class DesktopSession:
    """Per-launch credentials for the desktop window, held only in memory.

    The window opens :meth:`bootstrap_path` once. Its one-use nonce is
    exchanged for an HttpOnly, SameSite=Strict cookie carrying a *different*
    secret, so the URL — which WebKit may keep in its history — is worthless
    after first use. Nothing touches disk: a relaunch mints new secrets and
    every older cookie stops working. ``oni serve`` never builds one.
    """

    COOKIE = "onigiri_desktop"
    BOOTSTRAP_PATH = "/_desktop/bootstrap"

    def __init__(self) -> None:
        self._secret = secrets.token_urlsafe(32)
        self._nonces: set[str] = set()
        self._lock = threading.Lock()

    def bootstrap_path(self) -> str:
        """A fresh one-use sign-in path for the window to open."""
        nonce = secrets.token_urlsafe(32)
        with self._lock:
            self._nonces.add(nonce)
        return f"{self.BOOTSTRAP_PATH}?nonce={nonce}"

    def redeem(self, nonce: str) -> str | None:
        """Spend ``nonce``: the cookie value if it was live, else None."""
        with self._lock:
            if nonce not in self._nonces:
                return None
            self._nonces.discard(nonce)
        return self._secret

    def admits(self, cookie: str | None) -> bool:
        """Whether ``cookie`` is this launch's session secret."""
        return cookie is not None and hmac.compare_digest(
            cookie.encode(), self._secret.encode()
        )


#: The desktop window's resource policy. Its navigation hook sees document
#: navigations only; this keeps every subresource — images, stylesheets,
#: fonts, fetches — on the app's own origin, including inside the note
#: preview's sandboxed srcdoc frame, which inherits it. Inline styles stay
#: allowed because the preview inlines its stylesheet, and inline CSS can
#: only fetch through url(), which img-src and font-src still govern.
#: 'unsafe-eval' because Vega compiles chart expressions with Function();
#: scripts still load from 'self' only.
DESKTOP_CSP = "; ".join((
    "default-src 'self'",
    "script-src 'self' 'unsafe-eval'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))


class DesktopGuard(BaseHTTPMiddleware):
    """Close every route and asset to anything but the desktop window.

    Runs inside :class:`HostGuard` and outside :class:`MutationGuard`. A
    desktop write must also carry an ``Origin``: the window is a browser, so
    it always sends one, and the desktop has no machine callers to excuse.
    """

    def __init__(self, app, session: DesktopSession) -> None:  # type: ignore[no-untyped-def]
        super().__init__(app)
        self.session = session

    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        cookie = DesktopSession.COOKIE
        if request.url.path == DesktopSession.BOOTSTRAP_PATH and request.method == "GET":
            secret = self.session.redeem(request.query_params.get("nonce", ""))
            if secret is None:
                return PlainTextResponse("This sign-in link is not valid.", status_code=403)
            response = RedirectResponse("/", status_code=303)
            response.headers["Cache-Control"] = "no-store"
            response.set_cookie(cookie, secret, httponly=True, samesite="strict", path="/")
            return response
        if not self.session.admits(request.cookies.get(cookie)):
            return PlainTextResponse(
                "This Onigiri server belongs to the desktop window.", status_code=403
            )
        if request.method not in SAFE_METHODS and "origin" not in request.headers:
            return PlainTextResponse("Desktop writes must carry an Origin.", status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = DESKTOP_CSP
        return response


class StoreIncompatible(Exception):
    """The store's schema is not the one this server's code was written for."""


def _open(*, read_only: bool) -> sqlite3.Connection:
    """A request's connection, refused if the schema moved since startup.

    A long-running server — a hidden desktop window, a forgotten ``oni
    serve`` — outlives a newer ``oni`` that migrates the store. Without this
    check its old SQL runs against the new schema, reads and writes alike.
    """
    # FastAPI may enter a sync dependency, run the handler and close it on
    # different workers. This connection still belongs to exactly one request.
    conn = db.connect(config.db_path(), read_only=read_only, check_same_thread=False)
    try:
        db.validate_schema_version(conn)
    except RuntimeError as exc:
        conn.close()
        raise StoreIncompatible(str(exc)) from exc
    return conn


def get_conn() -> Iterator[sqlite3.Connection]:
    """A read-only connection for the life of one request."""
    conn = _open(read_only=True)
    try:
        yield conn
    finally:
        conn.close()


def get_writable_conn() -> Iterator[sqlite3.Connection]:
    """A read-write connection for the life of one request.

    Separate from :func:`get_conn` so a GET route cannot write by accident —
    the route's own signature declares which it needs. Cross-site writes are
    refused before any route runs, by :class:`MutationGuard`.
    """
    conn = _open(read_only=False)
    try:
        yield conn
    finally:
        conn.close()


def create_app(
    *, desktop: DesktopSession | None = None, agent_sessions: SessionManager | None = None,
) -> FastAPI:
    """Build the app. Import-time side effects would break the CLI's startup.

    Args:
        desktop: The desktop window's session. ``None`` — what ``oni serve``
            passes — leaves the app open to any loopback browser, as before.
    """
    from onigiri.web import api, session_api, views

    if agent_sessions is not None and desktop is None:
        raise ValueError("Agent terminals require an authenticated desktop session")

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        try:
            yield
        finally:
            if agent_sessions is not None:
                agent_sessions.shutdown()

    application = FastAPI(title="Onigiri", docs_url="/api/docs", lifespan=lifespan)
    application.state.agent_sessions = agent_sessions
    # The last middleware added runs first: Host, desktop session, write rules.
    application.add_middleware(MutationGuard)
    if desktop is not None:
        application.add_middleware(DesktopGuard, session=desktop)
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

    @application.exception_handler(StoreIncompatible)
    async def store_incompatible(request: Request, exc: StoreIncompatible):  # type: ignore[no-untyped-def]
        message = (
            f"The Onigiri store changed while this server was running: {exc}. "
            "Restart Onigiri with a version that supports this store."
        )
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": message}, status_code=503)
        return PlainTextResponse(message, status_code=503)

    application.include_router(api.router)
    application.include_router(session_api.router)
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
