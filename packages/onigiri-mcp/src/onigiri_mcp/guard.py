"""Bounds what anonymous callers can make the OAuth endpoints write to disk."""
import shutil
import time
from collections import deque
from pathlib import Path

from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

# ponytail: one global window, not per client; a flood also delays the owner's
# reconnect, but existing tokens and tool calls are never limited.
AUTHORIZE_LIMIT = 10
AUTHORIZE_WINDOW_SECONDS = 60
MIN_FREE_BYTES = 1 << 30


class OAuthEndpointGuard:
    """Refuses client registration and rate- and disk-limits sign-in starts.

    Claude connects with its published client metadata document, so dynamic
    registration is never needed. Each ``/authorize`` call can store state.
    """

    def __init__(self, app: ASGIApp, auth_home: Path) -> None:
        self.app = app
        self.auth_home = auth_home
        self.recent: deque[float] = deque()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path") if scope["type"] == "http" else None
        if path == "/register":
            refusal = PlainTextResponse("Client registration is disabled.", status_code=403)
        elif path == "/authorize":
            refusal = self._authorize_refusal()
        else:
            refusal = None
        if refusal is not None:
            await refusal(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _authorize_refusal(self) -> PlainTextResponse | None:
        if shutil.disk_usage(self.auth_home).free < MIN_FREE_BYTES:
            return PlainTextResponse("Sign-in is paused: the server is low on disk space.", status_code=503)
        now = time.monotonic()
        while self.recent and now - self.recent[0] > AUTHORIZE_WINDOW_SECONDS:
            self.recent.popleft()
        if len(self.recent) >= AUTHORIZE_LIMIT:
            return PlainTextResponse(
                "Too many sign-in attempts. Try again in a minute.", status_code=429,
                headers={"Retry-After": str(AUTHORIZE_WINDOW_SECONDS)},
            )
        self.recent.append(now)
        return None
