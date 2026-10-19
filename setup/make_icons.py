"""Render the PWA PNG icons (same design as clients/pwa/icons/icon.svg)."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "clients" / "pwa" / "icons"
BG, FG = (75, 94, 112), (242, 244, 246)
BARS = [(131, 214, 84), (187, 166, 180), (243, 120, 272), (299, 166, 180), (355, 214, 84)]


def draw(size: int, radius: float, scale_art: float = 1.0) -> Image.Image:
    k = 4  # supersample for smooth edges
    s = size * k
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=int(radius * s / 512), fill=BG)
    f = s / 512
    off = (1 - scale_art) * 256
    for x, y, h in BARS:
        x0, y0 = (off + x * scale_art) * f, (off + y * scale_art) * f
        w, hh = 34 * scale_art * f, h * scale_art * f
        d.rounded_rectangle([x0, y0, x0 + w, y0 + hh], radius=w / 2, fill=FG)
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    draw(192, 112).save(OUT / "icon-192.png")
    draw(512, 112).save(OUT / "icon-512.png")
    draw(512, 0, 0.8).save(OUT / "icon-maskable-512.png")       # full-bleed, art inside safe zone
    draw(180, 0).convert("RGB").save(OUT / "apple-touch-icon.png")  # iOS rounds corners itself
    print("icons written to", OUT)
