"""Package the approved Pocket Friend artwork as the native macOS icon."""

from pathlib import Path

from PIL import Image


def build_icon(destination: Path) -> None:
    source = Path(__file__).resolve().parents[2] / "src/onigiri/web/static/pocket-friend.png"
    destination.parent.mkdir(parents=True, exist_ok=True)
    # ICNS encodes the standard Dock sizes from the same approved source.
    with Image.open(source) as artwork:
        artwork.save(destination, format="ICNS")
    with Image.open(destination) as check:
        assert check.size == (1024, 1024), "invalid app icon"


if __name__ == "__main__":
    build_icon(Path(__file__).resolve().parents[2] / "build" / "Onigiri.icns")
