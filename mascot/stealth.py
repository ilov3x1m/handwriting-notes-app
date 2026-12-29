"""Draws Stealth, the little black jet: every mood as an SVG, and the app icon (icon.svg).

    python mascot/stealth.py                       # after a change here; then the two lines below
    python mascot/engrave.py                       # the picture of the start screen
    python mac/make_icon.py icon.png               # the icon

Every letter is one square of a 25 x 25 grid: K the jet, E an eye (white on the jet), P white, G grey; a dot is nothing.
"""

from pathlib import Path

HERE = Path(__file__).resolve().parent
GRID = 25
COLOURS = {"K": "#111111", "P": "#FFFFFF", "G": "#8A8A8A", "E": "#FFFFFF"}

REST = """
..........K..........
.........KKK.........
.........KKK.........
........KKKKK........
.......KKKKKKK.......
.......KEKKKEK.......
......KKEKKKEKK......
.....KKKKKKKKKKK.....
....KKKKKKKKKKKKK....
...KKKKKKKKKKKKKKK...
..KKKKKKKKKKKKKKKKK..
.KKKKKKKKKKKKKKKKKKK.
KKKKKK.KKKKKKK.KKKKKK
KKK.....KK.KK.....KKK
"""
BLINK = REST.replace(".......KEKKKEK.......", ".......KKKKKKK.......")
LOOK_UP = REST.replace(".......KKKKKKK.......\n.......KEKKKEK.......\n......KKEKKKEKK......",
                       ".......KEKKKEK.......\n.......KEKKKEK.......\n......KKKKKKKKK......")
HAPPY = """
..........K..........
.........KKK.........
.........KKK.........
........KKKKK........
.......KKKKKKK.......
.......KKKKKKK.......
......KKEKKKEKK......
.....KKEKEKEKEKK.....
....KKKKKKKKKKKKK....
...KKKKKKKKKKKKKKK...
..KKKKKKKKKKKKKKKKK..
.KKKKKKKKKKKKKKKKKKK.
KKKKKK.KKKKKKK.KKKKKK
KKK.....KK.KK.....KKK
........PP.PP........
.......GPP.PPG.......
........PG.GP........
.........P.P.........
.......G.....G.......
"""
OOPS = """
..........K..........
.........KKK.......G.
.........KKK.......G.
........KKKKK.....GGG
.......KKKKKKK....GGG
.......KKKKKKK.......
......KKEKKKEKK......
.....KKKKKKKKKKK.....
....KKKKKEEEKKKKK....
...KKKKKEKKKEKKKKK...
..KKKKKKKKKKKKKKKKK..
.KKKKKKKKKKKKKKKKKKK.
KKKKK..KKKKKKK..KKKKK
KK.KK...KK.KK...KK.KK
KK.................KK
K...................K
K...................K
"""
# What it writes: a vapour trail that curls like handwriting
TRAIL = """
....K....
....KK...
.....KK..
..KKKKKK.
.KK..KK..
.KKKKK...
...KK....
...KKKKK.
....KK.KK
.....KKKK
"""
TILE = "M45 0 H155 C179.85 0 200 20.15 200 45 V155 C200 179.85 179.85 200 155 200 H45 C20.15 200 0 179.85 0 155 V45 C0 20.15 20.15 0 45 0 Z"


def outline(cells):
    """The edge of a set of squares as one SVG path, so that no fine lines show between them."""
    edges = {}
    for x, y in cells:
        for (nx, ny), start, end in (((x, y - 1), (x, y), (x + 1, y)), ((x + 1, y), (x + 1, y), (x + 1, y + 1)),
                                     ((x, y + 1), (x + 1, y + 1), (x, y + 1)), ((x - 1, y), (x, y + 1), (x, y))):
            if (nx, ny) not in cells:
                edges.setdefault(start, []).append(end)
    path = []
    while edges:
        first = here = next(iter(edges))
        points = []
        while here in edges:
            points.append(here)
            following = edges[here].pop()
            if not edges[here]:
                del edges[here]
            here = following
        corners = [p for n, p in enumerate(points)
                   if (points[n - 1][0] == p[0]) != (p[0] == points[(n + 1) % len(points)][0])]
        path.append("M" + " L".join(f"{x} {y}" for x, y in corners) + " Z")
        assert here == first
    return " ".join(path)


def shapes(drawing, left, top):
    cells = {(left + x, top + y): letter for y, row in enumerate(drawing.split()) for x, letter in enumerate(row) if letter != "."}
    layers = {"K": {at for at, letter in cells.items() if letter in "KE"}}            # the jet goes on under its eyes
    layers.update({kind: {at for at, letter in cells.items() if letter == kind} for kind in "EPG"})
    return "".join(f'\n  <path d="{outline(at)}" fill="{COLOURS[kind]}"/>' for kind, at in layers.items() if at)


def save(name, drawing, left=2, top=6):
    (HERE / f"{name}.svg").write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {GRID} {GRID}" shape-rendering="crispEdges">'
                                      f"{shapes(drawing, left, top)}\n</svg>\n", encoding="utf-8")


def draw_all():
    save("rest", REST)
    save("blink", BLINK)
    save("writing", LOOK_UP, top=1)
    save("scribble", TRAIL, left=8, top=15)
    save("happy", HAPPY, top=4)
    save("oops", OOPS)
    (HERE / "icon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200">\n'
        "  <!-- The app icon, made by mascot/stealth.py. Then: python mac/make_icon.py icon.png -->\n"
        f'  <path d="{TILE}" fill="#F7EBD6"/>\n  <g transform="translate(21.25 47) scale(7.5)">{shapes(REST, 0, 0)}\n  </g>\n</svg>\n', encoding="utf-8")


if __name__ == "__main__":
    draw_all()
