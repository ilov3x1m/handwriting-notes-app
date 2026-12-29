"""Draws the app icon from mascot/icon.svg: the .icns file of the Mac app, or icon.png for everything else.

    python mac/make_icon.py icon.png        # after a change to mascot/icon.svg
"""

import subprocess
import sys
import tempfile
from pathlib import Path

import pymupdf
from PIL import Image

DRAWING = Path(__file__).resolve().parent.parent / "mascot/icon.svg"
PNG_SIZE, MAC_SIZE = 512, 1024
MAC_EDGE = 100                       # a Mac icon keeps this much of its 1024 pixels free on every side


def draw(size):
    """The icon, filling a square of this many pixels. Drawn four times larger first, for smooth edges."""
    with pymupdf.open(DRAWING) as document:
        scale = 4 * size / document[0].rect.width
        pixels = document[0].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=True)
    # "RGBa": MuPDF has already mixed the see-through edge pixels with black; Pillow undoes that
    return Image.frombytes("RGBa", (pixels.width, pixels.height), pixels.samples).convert("RGBA").reduce(4)


def save_mac_icon(target):
    icon = Image.new("RGBA", (MAC_SIZE, MAC_SIZE), (0, 0, 0, 0))
    icon.paste(draw(MAC_SIZE - 2 * MAC_EDGE), (MAC_EDGE, MAC_EDGE))
    with tempfile.TemporaryDirectory(suffix=".iconset") as folder:
        for points in (16, 32, 128, 256, 512):
            for factor, name in ((1, ""), (2, "@2x")):
                side = points * factor
                icon.resize((side, side), Image.LANCZOS).save(Path(folder) / f"icon_{points}x{points}{name}.png")
        subprocess.run(["iconutil", "-c", "icns", folder, "-o", str(target)], check=True)


if __name__ == "__main__":
    if sys.argv[1].endswith(".png"):
        draw(PNG_SIZE).save(sys.argv[1], optimize=True)
    else:
        save_mac_icon(sys.argv[1])
