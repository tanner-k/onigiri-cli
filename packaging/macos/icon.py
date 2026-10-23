"""Draw Onigiri's original app icon at build time."""

from pathlib import Path

from PIL import Image, ImageDraw


def build_icon(destination: Path) -> None:
    # Draw at 2x and downsample so the rice and seaweed stay crisp at Dock sizes.
    image = Image.new("RGBA", (2048, 2048))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((100, 100, 1948, 1948), radius=430, fill="#183f3b")
    draw.rounded_rectangle((150, 130, 1898, 1908), radius=400, fill="#20534b")
    rice = [(1024, 400), (1630, 1370), (1570, 1570), (478, 1570), (418, 1370)]
    draw.polygon(rice, fill="#fbf8ec")
    draw.line(rice + [rice[0]], fill="#fbf8ec", width=130, joint="curve")
    draw.ellipse((959, 335, 1089, 465), fill="#fbf8ec")
    draw.rounded_rectangle((790, 1100, 1258, 1635), radius=64, fill="#102f2c")
    for x, y in [(780, 920), (1030, 730), (1240, 940), (620, 1270), (1400, 1290)]:
        draw.ellipse((x, y, x + 28, y + 54), fill="#e7e1cf")
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.resize((1024, 1024), Image.Resampling.LANCZOS).save(destination, format="ICNS")
    with Image.open(destination) as check:
        assert check.size == (1024, 1024), "invalid app icon"


if __name__ == "__main__":
    build_icon(Path(__file__).resolve().parents[2] / "build" / "Onigiri.icns")
