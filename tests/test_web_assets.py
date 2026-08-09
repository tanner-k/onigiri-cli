"""The app must work offline, so every asset it references is committed."""

from __future__ import annotations

from pathlib import Path

import pytest

VENDOR = Path(__file__).parent.parent / "src" / "onigiri" / "web" / "static" / "vendor"

REQUIRED = (
    "sortable.min.js",
    "marked.min.js",
    "vega.min.js",
    "vega-lite.min.js",
    "vega-embed.min.js",
)


@pytest.mark.parametrize("name", REQUIRED)
def test_the_vendored_file_is_present_and_not_a_stub(name: str) -> None:
    path = VENDOR / name
    assert path.is_file(), f"{name} is not vendored"
    assert path.stat().st_size > 2000, f"{name} looks like an error page"


@pytest.mark.parametrize("name", REQUIRED)
def test_every_vendored_file_is_recorded_in_licenses(name: str) -> None:
    # Onigiri is MIT. Vega is BSD-3 and requires its notice retained.
    assert name in (VENDOR / "LICENSES").read_text(encoding="utf-8")


def test_no_vendored_file_phones_home() -> None:
    # Plotly was disqualified for hard-fetching a CDN at render time. Nothing
    # here may reintroduce that.
    for name in REQUIRED:
        text = (VENDOR / name).read_text(encoding="utf-8", errors="ignore")
        assert "cdn.plot.ly" not in text
