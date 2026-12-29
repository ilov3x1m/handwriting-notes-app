"""Paints the picture of the start screen and engraves it: Stealth over hills of ruled paper, under a cookie moon.

    python mascot/engrave.py        # after a change here or to rest.svg: writes scene.webp (colour) and scene_ink.webp

The engraving is made of level lines only, like an old print: a line is thick where the painting is dark, and it bends
over the shapes. Both pictures have the same size, so that the app can show one through the other (style.css, .lens).
"""

from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
WIDTH, HEIGHT, FINER = 1500, 1300, 2          # size of the pictures, and how much finer they are drawn first
PITCH = 8.0                                   # distance between two lines, in pixels of the finished picture
DOUGH, CREAM, INK, BISCUIT, CARAMEL = (239, 227, 207), (255, 251, 243), (42, 31, 24), (222, 184, 130), (160, 110, 62)
random = np.random.default_rng(8)


def noise(across, down):
    """Soft random hills between 0 and 1."""
    small = Image.fromarray((random.random((down, across)) * 255).astype(np.uint8))
    soft = small.resize((WIDTH // 5, HEIGHT // 5), Image.BICUBIC).filter(ImageFilter.GaussianBlur(WIDTH / 5 / across / 2.2))
    values = np.asarray(soft.resize((WIDTH * FINER, HEIGHT * FINER), Image.BICUBIC), np.float32)
    return (values - values.min()) / (values.max() - values.min())


def smooth(low, high, value):
    t = np.clip((value - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


def paint(canvas, colour, amount):
    """Lay a colour over the canvas; amount says how much of it, for every pixel."""
    canvas += (np.array(colour, np.float32) - canvas) * np.clip(amount, 0, 1)[..., None]


def drawing(name, size, angle, centre):
    """One of Stealth's drawings, turned and put on the canvas. Returns its colours and where it is."""
    with pymupdf.open(HERE / f"{name}.svg") as document:
        scale = size * FINER / document[0].rect.width
        pixels = document[0].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=True)
    picture = Image.frombytes("RGBa", (pixels.width, pixels.height), pixels.samples).convert("RGBA")
    picture = picture.rotate(angle, Image.BICUBIC, expand=True)
    layer = Image.new("RGBA", (WIDTH * FINER, HEIGHT * FINER))
    layer.paste(picture, (round(centre[0] * FINER - picture.width / 2), round(centre[1] * FINER - picture.height / 2)))
    layer = np.asarray(layer, np.float32)
    return layer[..., :3], layer[..., 3] / 255


def written_trail(tail):
    """What Stealth writes: a vapour trail with loops like handwriting, swinging down from its tail to the left."""
    layer = Image.new("L", (WIDTH * FINER, HEIGHT * FINER))
    pen = ImageDraw.Draw(layer)
    for step in range(12000):
        t = step / 12000                                                                             # 0 at the far end, 1 at the jet
        bend, end = (tail[0] - 40, 1130), (300, 1100)
        x = (1 - t) ** 2 * end[0] + 2 * t * (1 - t) * bend[0] + t ** 2 * tail[0]
        y = (1 - t) ** 2 * end[1] + 2 * t * (1 - t) * bend[1] + t ** 2 * tail[1]
        turn, size = t * 2 * np.pi * 19, (15 + 17 * abs(np.sin(t * 23)) ** 2) * smooth(1, .88, t)     # tall and small letters
        x, y, r = x + size * .9 * np.cos(turn), y - size * np.sin(turn), (2.8 + 1.7 * np.sin(turn)) * FINER
        pen.ellipse([x * FINER - r, y * FINER - r, x * FINER + r, y * FINER + r], fill=255)
    return np.asarray(layer, np.float32) / 255


def scene():
    """The painting, and how far the engraver's lines are pushed up at every pixel."""
    y, x = np.mgrid[0:HEIGHT * FINER, 0:WIDTH * FINER].astype(np.float32) / FINER
    canvas = np.empty((HEIGHT * FINER, WIDTH * FINER, 3), np.float32)
    canvas[:] = DOUGH
    clouds, wisps, drift = noise(4, 7), noise(9, 26), noise(5, 5)
    push = 46 * (drift - .5) + 12 * (noise(14, 10) - .5)

    # evening sky: darker towards the top, with clouds
    paint(canvas, CARAMEL, (.16 + .62 * smooth(.4, .72, clouds * .55 + wisps * .45)) * smooth(980, 60, y))

    # the moon is a cookie
    mx, my, mr = 372, 430, 132
    away = np.hypot(x - mx, y - my)
    paint(canvas, CREAM, .95 * smooth(mr * 2.3, mr, away))
    cookie = smooth(mr + 1, mr - 1, away)
    paint(canvas, BISCUIT, cookie)
    paint(canvas, CARAMEL, cookie * .8 * smooth(-40, 150, (x - mx) * .7 + (y - my) * .8))
    paint(canvas, CREAM, cookie * .55 * smooth(-20, -120, (x - mx) * .7 + (y - my) * .8))
    for cx, cy, cr in ((-62, -48, 19), (22, -76, 14), (66, -18, 20), (-14, -6, 17), (-78, 34, 13), (-24, 62, 20), (44, 56, 15), (8, 104, 11), (96, 34, 11), (-40, -100, 10)):
        paint(canvas, INK, smooth(cr + 1, cr - 1, np.hypot(x - mx - cx, (y - my - cy) * 1.18)))
    push += 16 * np.sqrt(np.clip(1 - (away / mr) ** 2, 0, 1))

    # hills of ruled paper, the nearest last
    for number, (top, swing, length, shift, shade) in enumerate(((790, 46, 760, 120, .46), (885, 60, 980, 640, .34), (1010, 34, 1250, 300, .2))):
        ridge = top + swing * np.sin((x + shift) * 2 * np.pi / length) + 16 * np.sin((x + shift) * 2 * np.pi / 310)
        hill = smooth(-1, 1, y - ridge)
        paint(canvas, CREAM, hill)
        paint(canvas, CARAMEL, hill * (shade * smooth(150, 0, y - ridge) + .5 * smooth(40, 330, y - ridge) * (.5 + .5 * wisps)))
        push += hill * (ridge - top) * .55

    # a few sheets that the wind took
    for px, py, side, angle in ((1290, 250, 118, 24), (1130, 120, 74, -16), (1385, 520, 88, -34), (640, 180, 58, 38)):
        turn = np.radians(angle)
        across, down = (x - px) * np.cos(turn) + (y - py) * np.sin(turn), -(x - px) * np.sin(turn) + (y - py) * np.cos(turn)
        bent = down + side * .16 * np.sin(across / side * 2.6)
        sheet = smooth(side * .72 + 1, side * .72 - 1, abs(across)) * smooth(side + 1, side - 1, abs(bent))
        frame = smooth(side * .72 + 5, side * .72 + 2, abs(across)) * smooth(side + 5, side + 2, abs(bent))
        paint(canvas, INK, frame)
        paint(canvas, CREAM, sheet)
        written = (abs((bent + side * .8) % (side * .3) - side * .15 - 3 * np.sin(across * 1.1)) < 3) & (abs(across) < side * .52) & (abs(bent) < side * .78)
        paint(canvas, INK, sheet * written * .9)
        paint(canvas, CARAMEL, sheet * .35 * smooth(-side, side * 1.3, bent))

    # Stealth on its way up; the moon lights its left wing
    lean, size, centre = -18, 1000, (950, 500)
    turn = np.radians(-lean)
    colours, jet = drawing("rest", size, lean, centre)
    across = ((x - centre[0]) * np.cos(turn) + (y - centre[1]) * np.sin(turn)) / (size * .42)          # -1 to 1 from wing to wing
    paint(canvas, INK, .6 * smooth(1.15, .1, ((x - 1010) / 330) ** 2 + ((y - 1090) / 26) ** 2))       # its shadow on the paper
    glow = Image.fromarray((jet * 255).astype(np.uint8)).resize((150, 130)).resize((WIDTH * FINER, HEIGHT * FINER), Image.BICUBIC)
    paint(canvas, CREAM, .8 * smooth(.02, .5, np.asarray(glow, np.float32) / 255))
    tail = (centre[0] - np.sin(turn) * size * .27, centre[1] + np.cos(turn) * size * .27)
    paint(canvas, INK, written_trail(tail) * (1 - jet))
    canvas += (colours - canvas) * jet[..., None]
    light = smooth(.25, -1, across) + .5 * smooth(.3, 0, abs(across - .62))
    paint(canvas, CREAM, jet * .7 * np.clip(light, 0, 1) * (colours.mean(axis=2) < 90))               # not on its eyes
    push = push * (1 - jet) + jet * 40 * across ** 2
    return np.clip(canvas, 0, 255), push


def engrave(canvas, push):
    """Where the ink goes: 1 in a line, 0 between two lines."""
    y, x = np.mgrid[0:HEIGHT * FINER, 0:WIDTH * FINER].astype(np.float32) / FINER
    light = (canvas @ np.array([.299, .587, .114], np.float32)) / 255
    paper = np.array(DOUGH) @ np.array([.299, .587, .114]) / 255
    dark = np.clip((paper + .03 - light) / (paper - .13), 0, 1) ** .8 * 1.06
    dark *= smooth(-60, 330, x + 40 * np.sin(y / 90))                                                # thinner and thinner towards the words
    middle = abs(((y + push) / PITCH) % 1 - .5) * 2                                                  # 0 in the middle of a line
    return np.clip((dark - middle) * PITCH * FINER / 2 + .5, 0, 1) * smooth(.01, .2, dark)


def save(ink, canvas):
    Image.fromarray(canvas.astype(np.uint8)).reduce(FINER).save(HERE / "scene.webp", quality=78, method=6)
    alpha = Image.fromarray((ink * 255).astype(np.uint8)).reduce(FINER)
    picture = Image.new("RGBA", alpha.size, INK)
    picture.putalpha(alpha.quantize(16).convert("L"))
    picture.save(HERE / "scene_ink.webp", quality=60, alpha_quality=60, method=6)


if __name__ == "__main__":
    painting, bend = scene()
    save(engrave(painting, bend), painting)
