"""Draws the app icon (the paper from icon.png, with a handwritten line) and saves it as a .icns file."""

import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

INK, RULE, PAPER, BACK = "#2C4A7C", "#9DB9F2", "#FFFFFF", "#FAF8F3"
SIZE, SCALE = 1024, 2


def curve(points, steps=60):
    """A smooth line through the points (Catmull-Rom)."""
    padded = [points[0], *points, points[-1]]
    for p0, p1, p2, p3 in zip(padded, padded[1:], padded[2:], padded[3:]):
        for step in range(steps):
            t = step / steps
            yield tuple(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3)
                        for a, b, c, d in zip(p0, p1, p2, p3))


def draw():
    s = SCALE
    image = Image.new("RGBA", (SIZE * s, SIZE * s), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    pen.rounded_rectangle([100 * s, 100 * s, 924 * s, 924 * s], 185 * s, fill=BACK, outline="#D8D3C6", width=3 * s)
    pen.rounded_rectangle([262 * s, 196 * s, 762 * s, 828 * s], 44 * s, fill=PAPER, outline=INK, width=26 * s)
    for y in (400, 540, 680):
        pen.line([(326 * s, y * s), (698 * s, y * s)], fill=RULE, width=12 * s)
    strokes = [[(336, 372), (376, 318), (404, 286), (396, 330), (378, 396), (412, 344), (446, 332), (444, 392), (478, 376), (512, 338),
                (536, 334), (512, 352), (512, 394), (548, 392), (584, 340), (590, 392), (626, 352), (650, 338), (646, 388), (690, 370)],
               [(336, 524), (372, 478), (394, 484), (384, 534), (424, 520), (452, 476), (468, 484), (462, 534), (500, 512), (540, 480), (560, 520), (590, 528)]]
    for stroke in strokes:
        for x, y in curve([(x * s, y * s) for x, y in stroke]):
            r = 10 * s
            pen.ellipse([x - r, y - r, x + r, y + r], fill=INK)
    return image.resize((SIZE, SIZE), Image.LANCZOS)


def main(target):
    icon = draw()
    with tempfile.TemporaryDirectory(suffix=".iconset") as folder:
        for points in (16, 32, 128, 256, 512):
            for factor, name in ((1, ""), (2, "@2x")):
                side = points * factor
                icon.resize((side, side), Image.LANCZOS).save(Path(folder) / f"icon_{points}x{points}{name}.png")
        subprocess.run(["iconutil", "-c", "icns", folder, "-o", str(target)], check=True)


if __name__ == "__main__":
    main(sys.argv[1])
