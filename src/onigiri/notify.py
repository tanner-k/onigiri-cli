"""Push a line of text to ntfy over one stdlib HTTP POST.

Chosen over iMessage because macOS TCC attaches permission to the *responsible
process* — under launchd that is ``launchd`` itself, which has no usage strings
and cannot display a prompt, so access is denied silently with no error surface.
An HTTP POST has no TCC surface, needs no GUI session, and cannot be broken by
an OS upgrade.

``push`` never raises. Every routine that calls it is unattended, and a phone
that is off is not a reason to fail a scheduled job. Failures come back as a
:class:`PushResult` for the caller to record.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from onigiri import config

ALLOWED_SCHEMES: frozenset[str] = frozenset({"http", "https"})
DEFAULT_TIMEOUT = 10.0

#: The injectable HTTP call. Invoked as ``opener(request, timeout=timeout)``.
Opener = Callable[..., Any]


@dataclass(frozen=True, slots=True)
class PushResult:
    """Outcome of one push. ``ok`` is the only thing a caller must branch on."""

    ok: bool
    status: int | None = None
    error: str | None = None


def _ascii(text: str) -> str:
    """Header-safe text. http.client encodes headers as latin-1 and raises otherwise."""
    return text.encode("ascii", "replace").decode("ascii")


def _build_request(
    text: str, settings: config.Settings, title: str | None
) -> urllib.request.Request:
    url = f"{settings.ntfy_server.rstrip('/')}/{settings.ntfy_topic}"
    headers = {"Content-Type": "text/plain; charset=utf-8"}
    if not settings.ntfy_cache:
        # ntfy caches messages on its server for 12 hours by default. The brief
        # is already persisted as a note, so there is nothing to gain by leaving
        # a copy on someone else's disk.
        headers["Cache"] = "no"
    if title:
        headers["Title"] = _ascii(title)
    return urllib.request.Request(
        url, data=text.encode("utf-8"), headers=headers, method="POST"
    )


def push(
    text: str,
    *,
    settings: config.Settings,
    title: str | None = None,
    opener: Opener = urllib.request.urlopen,
    timeout: float = DEFAULT_TIMEOUT,
) -> PushResult:
    """POST ``text`` to the configured ntfy topic.

    Args:
        text: Message body, sent as UTF-8.
        settings: Provides the server and topic. A topic is never defaulted.
        title: Optional ntfy ``Title`` header, coerced to ASCII.
        opener: HTTP call, injected so tests never touch the network.
        timeout: Socket timeout in seconds.

    Returns:
        A :class:`PushResult`. This function does not raise.
    """
    if not settings.ntfy_topic:
        return PushResult(
            ok=False,
            error=f"no ntfy topic configured; set [ntfy].topic in {config.config_path()}",
        )
    scheme = settings.ntfy_server.split(":", 1)[0].lower()
    if scheme not in ALLOWED_SCHEMES:
        return PushResult(
            ok=False,
            error=f"refusing ntfy server scheme {scheme!r}; must be http or https",
        )

    try:
        request = _build_request(text, settings, title)
        with opener(request, timeout=timeout) as response:
            return PushResult(ok=True, status=getattr(response, "status", None))
    except urllib.error.HTTPError as exc:
        return PushResult(ok=False, status=exc.code, error=f"ntfy returned {exc.code}")
    except Exception as exc:  # noqa: BLE001
        # URLError, TimeoutError, and socket errors are all OSError subclasses;
        # urlopen raises ValueError on a URL it cannot parse. But request
        # construction can also raise things that are neither (e.g.
        # http.client.InvalidURL on a control character in the topic), and the
        # caller must not depend on a never-raises contract holding for one
        # narrow tuple of exception types. This runs from an unattended
        # launchd job: a malformed config value must come back as a recorded
        # failure, never a traceback nobody reads.
        return PushResult(ok=False, error=f"{type(exc).__name__}: {exc}")
