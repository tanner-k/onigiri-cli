"""The packaged icon keeps its silhouette at every macOS representation size."""

from pathlib import Path
import runpy

import pytest

Image = pytest.importorskip("PIL.Image", reason="requires the desktop-build group")
ROOT = Path(__file__).resolve().parents[1]


def test_app_icon_has_transparent_margin_and_rounded_corners(tmp_path):
    destination = tmp_path / "Onigiri.icns"
    runpy.run_path(str(ROOT / "packaging/macos/icon.py"))["build_icon"](destination)
    with Image.open(destination) as icon:
        for representation in icon.info["sizes"]:
            icon.size = representation[:2]
            icon.load(scale=representation[2])
            alpha = icon.convert("RGBA").getchannel("A")
            width, height = alpha.size
            left, top, right, bottom = alpha.getbbox()
            assert left > 0 and top > 0 and right < width and bottom < height
            assert alpha.getpixel((width // 12, height // 12)) < 8
            assert alpha.getpixel((width // 2, height // 10)) > 247
            assert alpha.getpixel((width // 2, height // 2)) == 255
    with Image.open(destination.with_suffix(".png")) as exported:
        assert exported.mode == "RGBA"
        assert exported.size == (1024, 1024)
        assert exported.getpixel((0, 0))[3] == 0


def test_sidebar_logo_is_a_transparent_mascot():
    with Image.open(ROOT / "src/onigiri/web/static/pocket-friend.png") as logo:
        assert logo.mode == "RGBA"
        alpha = logo.getchannel("A")
        assert alpha.getpixel((0, 0)) == 0
        assert alpha.getpixel((logo.width // 2, logo.height // 10)) < 8
        assert alpha.getpixel((logo.width // 2, logo.height // 2)) > 247
        visible = sum(alpha.histogram()[128:]) / (logo.width * logo.height)
        assert 0.2 < visible < 0.6, "the mascot must not include an opaque tile"
