"""Package the approved Pocket Friend artwork as the native macOS icon."""

from pathlib import Path

from PIL import Image, ImageDraw


def build_icon(destination: Path) -> None:
    source = Path(__file__).with_name("pocket-friend.png")  # full art; web/static has a small copy
    # Keep the native tile geometry deterministic; the sidebar uses the cutout.
    image = Image.new("RGBA", (2048, 2048), "#f3f7f0")
    with Image.open(source) as artwork:
        image.alpha_composite(
            artwork.convert("RGBA").resize((1848, 1848), Image.Resampling.LANCZOS),
            (100, 100),
        )
    mask = Image.new("L", image.size)
    ImageDraw.Draw(mask).rounded_rectangle((100, 100, 1948, 1948), radius=430, fill=255)
    image.putalpha(mask)
    image = image.resize((1024, 1024), Image.Resampling.LANCZOS)
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination.with_suffix(".png"))
    image.save(destination, format="ICNS")
    with Image.open(destination) as check:
        assert check.size == (1024, 1024), "invalid app icon"
        assert check.convert("RGBA").getpixel((0, 0))[3] == 0, "opaque icon corners"


if __name__ == "__main__":
    build_icon(Path(__file__).resolve().parents[2] / "build" / "Onigiri.icns")
