"""The app icon (a grape cluster): writes icon.svg and renders every PNG and the ICO
from the same shapes, so they stay in step. Edit the shapes below, then run:

    .venv/bin/python scripts/make_icons.py

It overwrites wine/static/icons/* and wine/static/favicon.ico. Coordinates are in a
100x100 box, as in the SVG's viewBox.
"""

from pathlib import Path

from PIL import Image, ImageDraw

STATIC = Path(__file__).resolve().parent.parent / "wine" / "static"

BG = "#4a6178"  # same slate blue as manifest.json's theme_color
FG = "#ffffff"
RADIUS = 22  # corner radius of the tile

# Grapes: rows of 4, 3, 2, 1, hex-packed with a small gap between berries.
R = 7.0
DX = 15.0
DY = 13.0
TOP = 41.0
grapes = []
for row, count in enumerate((4, 3, 2, 1)):
    y = TOP + row * DY
    x0 = 50 - (count - 1) * DX / 2
    grapes += [(x0 + i * DX, y) for i in range(count)]

# Stem (stroked) and leaf (filled), as cubic Béziers: start, then (c1, c2, end) segments.
STEM_W = 4.5
stem = [(50, 34), ((50, 28), (49, 22), (46, 16))]
leaf = [(50.5, 27), ((54, 17), (66, 14), (76, 17)), ((71, 26), (61, 31), (50.5, 27))]


def path_d(p):
    (sx, sy), *segs = p
    d = f"M{sx:g} {sy:g}"
    for c1, c2, e in segs:
        d += " C" + " ".join(f"{x:g} {y:g}" for x, y in (c1, c2, e))
    return d


def flatten(p, steps=40):
    pts = [p[0]]
    for c1, c2, e in p[1:]:
        a = pts[-1]
        for i in range(1, steps + 1):
            t = i / steps
            u = 1 - t
            pts.append(
                tuple(
                    u**3 * a[k] + 3 * u * u * t * c1[k] + 3 * u * t * t * c2[k] + t**3 * e[k]
                    for k in (0, 1)
                )
            )
    return pts


def svg():
    lines = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">']
    lines.append(f'<rect width="100" height="100" rx="{RADIUS}" fill="{BG}"/>')
    lines.append(
        f'<path d="{path_d(stem)}" fill="none" stroke="{FG}" '
        f'stroke-width="{STEM_W:g}" stroke-linecap="round"/>'
    )
    lines.append(f'<path d="{path_d(leaf)}" fill="{FG}"/>')
    for x, y in grapes:
        lines.append(f'<circle cx="{x:g}" cy="{y:g}" r="{R:g}" fill="{FG}"/>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render(size, *, rounded, scale=1.0):
    """rounded: transparent rounded corners; else a full-bleed square.
    scale shrinks the artwork about the centre (for the maskable safe zone)."""
    ss = 4
    big = size * ss
    k = big / 100

    def tx(pt):
        x, y = pt
        return ((50 + (x - 50) * scale) * k, (50 + (y - 50) * scale) * k)

    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if rounded:
        d.rounded_rectangle((0, 0, big - 1, big - 1), radius=RADIUS * k, fill=BG)
    else:
        d.rectangle((0, 0, big, big), fill=BG)

    sw = STEM_W * k * scale
    # A run of overlapping discs: smooth, with round caps (Pillow's wide lines notch).
    for cx, cy in (tx(p) for p in flatten(stem, steps=400)):
        d.ellipse((cx - sw / 2, cy - sw / 2, cx + sw / 2, cy + sw / 2), fill=FG)
    d.polygon([tx(p) for p in flatten(leaf)], fill=FG)
    r = R * k * scale
    for g in grapes:
        cx, cy = tx(g)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=FG)
    return im.resize((size, size), Image.Resampling.LANCZOS)


def main():
    out = STATIC / "icons"
    (out / "icon.svg").write_text(svg())
    render(180, rounded=False).save(out / "icon-180.png", optimize=True)  # iOS rounds it
    render(192, rounded=True).save(out / "icon-192.png", optimize=True)
    render(512, rounded=True).save(out / "icon-512.png", optimize=True)
    # Maskable: the launcher may crop to a circle of 80% diameter; keep art inside it.
    render(512, rounded=False, scale=0.8).save(out / "icon-maskable-512.png", optimize=True)
    ico = [render(s, rounded=True) for s in (16, 32, 48)]
    ico[-1].save(
        STATIC / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)], append_images=ico[:-1]
    )


if __name__ == "__main__":
    main()
