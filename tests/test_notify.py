import dataclasses
import http.client
import urllib.error
from typing import Any

from onigiri import config, notify

SETTINGS = config.Settings(
    ntfy_server="https://ntfy.example.invalid",
    ntfy_topic="topic-under-test",
)


class _FakeResponse:
    """Minimal stand-in for an http.client.HTTPResponse context manager."""

    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


class _Opener:
    """Records the request instead of sending it. No socket is ever opened."""

    def __init__(self, status: int = 200, raises: Exception | None = None) -> None:
        self.status = status
        self.raises = raises
        self.calls = 0
        self.request: Any = None
        self.timeout: float | None = None

    def __call__(self, request: Any, timeout: float | None = None) -> _FakeResponse:
        self.calls += 1
        self.request = request
        self.timeout = timeout
        if self.raises is not None:
            raise self.raises
        return _FakeResponse(self.status)


def test_posts_to_server_slash_topic() -> None:
    opener = _Opener()
    result = notify.push("morning", settings=SETTINGS, opener=opener)
    assert result == notify.PushResult(ok=True, status=200, error=None)
    assert opener.request.full_url == "https://ntfy.example.invalid/topic-under-test"
    assert opener.request.get_method() == "POST"
    assert opener.request.data == b"morning"


def test_trailing_slash_on_server_does_not_double_up() -> None:
    opener = _Opener()
    settings = config.Settings(
        ntfy_server="https://ntfy.example.invalid/", ntfy_topic="t"
    )
    notify.push("x", settings=settings, opener=opener)
    assert opener.request.full_url == "https://ntfy.example.invalid/t"


def test_body_is_utf8() -> None:
    opener = _Opener()
    notify.push("café — naïve", settings=SETTINGS, opener=opener)
    assert opener.request.data == "café — naïve".encode("utf-8")
    # urllib capitalizes header names: "Content-Type" is stored as "Content-type".
    assert opener.request.headers["Content-type"] == "text/plain; charset=utf-8"


def test_cache_no_is_sent_by_default() -> None:
    opener = _Opener()
    notify.push("x", settings=SETTINGS, opener=opener)
    assert opener.request.headers["Cache"] == "no"


def test_cache_header_absent_when_caching_is_opted_into() -> None:
    opener = _Opener()
    settings = config.Settings(
        ntfy_server="https://ntfy.example.invalid",
        ntfy_topic="t",
        ntfy_cache=True,
    )
    notify.push("x", settings=settings, opener=opener)
    assert "Cache" not in opener.request.headers


def test_title_is_sent_and_forced_to_ascii() -> None:
    # http.client encodes headers as latin-1 and raises on anything else.
    # "never raises" has to survive a non-ASCII title.
    opener = _Opener()
    notify.push("x", settings=SETTINGS, title="Brief — café", opener=opener)
    header = opener.request.headers["Title"]
    assert header.encode("ascii")  # does not raise
    assert header.startswith("Brief")


def test_no_title_means_no_title_header() -> None:
    opener = _Opener()
    notify.push("x", settings=SETTINGS, opener=opener)
    assert "Title" not in opener.request.headers


def test_timeout_is_passed_through() -> None:
    opener = _Opener()
    notify.push("x", settings=SETTINGS, opener=opener, timeout=2.5)
    assert opener.timeout == 2.5


def test_missing_topic_never_opens_a_connection() -> None:
    opener = _Opener()
    result = notify.push("x", settings=config.Settings(), opener=opener)
    assert result.ok is False
    assert result.error is not None
    assert "topic" in result.error
    assert opener.calls == 0


def test_non_http_scheme_is_refused_without_opening_it() -> None:
    # config.toml is a trust boundary: a file:// server would make urlopen
    # read a local file instead of pushing anything.
    opener = _Opener()
    settings = config.Settings(ntfy_server="file:///etc/passwd", ntfy_topic="t")
    result = notify.push("x", settings=settings, opener=opener)
    assert result.ok is False
    assert result.error is not None
    assert "scheme" in result.error
    assert opener.calls == 0


def test_network_failure_returns_a_result_instead_of_raising() -> None:
    opener = _Opener(raises=urllib.error.URLError("no route to host"))
    result = notify.push("x", settings=SETTINGS, opener=opener)
    assert result.ok is False
    assert result.status is None
    assert result.error is not None
    assert "no route to host" in result.error


def test_http_error_keeps_the_status_code() -> None:
    opener = _Opener(
        raises=urllib.error.HTTPError(
            url="https://ntfy.example.invalid/t",
            code=503,
            msg="Service Unavailable",
            hdrs=None,  # type: ignore[arg-type]
            fp=None,
        )
    )
    result = notify.push("x", settings=SETTINGS, opener=opener)
    assert result.ok is False
    assert result.status == 503
    assert result.error is not None
    assert "503" in result.error


def test_timeout_is_a_result_not_a_crash() -> None:
    opener = _Opener(raises=TimeoutError("timed out"))
    result = notify.push("x", settings=SETTINGS, opener=opener)
    assert result.ok is False
    assert result.error is not None


def test_topic_with_control_character_returns_a_result_instead_of_raising() -> None:
    # A stray newline pasted into config.toml survives Request() construction
    # unscathed (urllib does not validate the path), but the real http.client
    # raises InvalidURL from inside putrequest() when the request is actually
    # sent -- i.e. from inside the opener call. InvalidURL is an HTTPException,
    # which is neither an OSError nor a ValueError, so the fake opener stands
    # in for that real failure here.
    opener = _Opener(raises=http.client.InvalidURL("URL can't contain control characters"))
    settings = config.Settings(
        ntfy_server="https://ntfy.example.invalid", ntfy_topic="topic\nwith-newline"
    )
    result = notify.push("x", settings=settings, opener=opener)
    assert result.ok is False
    assert result.error is not None
    assert opener.calls == 1


def test_malformed_ipv6_server_returns_a_result_instead_of_raising() -> None:
    # Passes the scheme guard but the Request constructor raises ValueError
    # on the unbalanced IPv6 literal before any opener call is made.
    opener = _Opener()
    settings = config.Settings(ntfy_server="https://[::1", ntfy_topic="t")
    result = notify.push("x", settings=settings, opener=opener)
    assert result.ok is False
    assert result.error is not None
    assert opener.calls == 0


def test_push_result_is_frozen() -> None:
    import pytest

    result = notify.PushResult(ok=True)
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.ok = False  # type: ignore[misc]
