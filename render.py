"""Render plain text as a multipage PDF in the user's handwriting.

Usage:
    python render.py --text "Hello world." --user amaya
    python render.py --input samples/notes.txt --user amaya --output output/notes.pdf --seed 7

Reads glyphs/<user>/glyph_metadata.json (which glyph image is which character,
and where its baseline is) and glyphs/<user>/style.json (measured letter and
word spacing). Never builds glyph file names by hand.

How a page is made
  1. Each character gets a random handwritten sample (never the same one twice
     in a row) with a small random rotation, scale and baseline shift.
  2. Letters are placed left to right with the measured letter gap, words with
     the measured word gap, wrapping at the right margin.
  3. Each glyph is positioned so its recorded baseline row lands on the ruled
     line, so descenders hang below the line instead of being bottom-aligned.
  4. The ruled paper is drawn as vector lines; the handwriting is a separate
     transparent image layer on top. reportlab writes the PDF.

Units: layout is done in pixels at EXTRACT_DPI (4 px per point). Glyph pixels
come from glyph_metadata.json (pixels_per_point), page sizes from config in
points; px_to_pdf_y() is the one place pixel rows turn into PDF heights.

Unsupported characters: letters and digits need handwritten samples. Other
ASCII symbols and punctuation are drawn with a fallback font (see config).
Typographic quotes and dashes become ASCII; any other character becomes "?"
with a warning. Each newline in the input starts a new line; blank lines leave
a blank ruled line; runs of spaces count as one word gap.

Compact layout (--compact, or layout="compact"): tables written as "a | b | c" rows are kept in columns inside
a ruled box (long cells wrap, a table that runs onto a second page repeats its heading row), blank lines after
headings are dropped, short groups of lines are kept together on one page, and the ruled lines sit a little
closer (see blocks.py). With --inline-tables each table row becomes one line where it fits:
"Segment 1 (0-6 s): 0 -> 1.6 m/s - Acceleration". The default layout does none of this and is unchanged.

Images (graphs, diagrams, photos): a line like  [image: graph.png | size=large | align=center]  in the input
puts that picture at that spot. Pictures take whole ruled lines, keep their shape, are never cropped, and are
embedded in the PDF as separate, losslessly stored images (see images.py), not merged into the handwriting layer.
"""

import argparse
import functools
import json
import math
import os
import random
import re
import string
import sys

import pymupdf
from PIL import Image, ImageDraw, ImageFont
from reportlab import rl_config
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

import blocks
import config
import images as pictures          # (a parameter below is called `images`, so the module gets another name here)
from extract import ExtractError


# ---------------------------------------------------------------------------
# Loading the handwriting set
# ---------------------------------------------------------------------------

def load_glyph_library(glyph_dir):
    """Load every glyph image listed in glyph_metadata.json.

    Returns {"pixels_per_point": float, "samples": {char: [glyph, ...]}} where each
    glyph is {"char", "sample", "image" (RGBA), "baseline_row"} and baseline_row is
    the row of the printed baseline measured down from the image top.
    """
    path = glyph_dir / config.GLYPH_METADATA_NAME
    if not glyph_dir.is_dir():
        raise ExtractError(f"No glyph folder {glyph_dir}. Run extract.py for this user first.")
    try:
        with open(path, encoding="utf-8") as f:
            metadata = json.load(f)
    except FileNotFoundError:
        raise ExtractError(f"{path} not found. Run extract.py for this user first.")
    except json.JSONDecodeError as error:
        raise ExtractError(f"{path} is not valid JSON: {error}")

    try:
        pixels_per_point = float(metadata["meta"]["pixels_per_point"])
        records = metadata["glyphs"]
    except (KeyError, TypeError, ValueError):
        raise ExtractError(f"{path} is missing meta.pixels_per_point or the glyphs list")
    if pixels_per_point <= 0 or not records:
        raise ExtractError(f"{path} has no usable glyphs")

    samples = {}
    for record in records:
        try:
            char, name = record["char"], record["file"]
            baseline_row = float(record["baseline_from_top_px"])
            size = (record["image_size_px"]["width"], record["image_size_px"]["height"])
        except (KeyError, TypeError, ValueError):
            raise ExtractError(f"{path}: glyph record {record!r} is missing required fields")
        image_path = glyph_dir / name  # the manifest, not the character, decides the file name
        try:
            image = Image.open(image_path).convert("RGBA")
        except (FileNotFoundError, OSError):
            raise ExtractError(f"Glyph image {image_path} listed in the metadata cannot be read")
        if image.size != size:
            raise ExtractError(f"{image_path} is {image.size} but the metadata says {size}")
        samples.setdefault(char, []).append(
            {"char": char, "sample": record.get("sample"), "image": image, "baseline_row": baseline_row})
    return {"pixels_per_point": pixels_per_point, "samples": samples}


def load_style(glyph_dir):
    """Read letter and word gaps (points) from style.json, clamped to config limits.

    Returns {"letter_gap_pt", "word_gap_pt", "warnings"}. Missing or unusable
    measurements are errors: arbitrary spacing is never substituted.
    """
    path = glyph_dir / config.STYLE_NAME
    try:
        with open(path, encoding="utf-8") as f:
            style = json.load(f)
    except FileNotFoundError:
        raise ExtractError(f"{path} not found. Run spacing.py for this user first.")
    except json.JSONDecodeError as error:
        raise ExtractError(f"{path} is not valid JSON: {error}")

    warnings = []
    values = {}
    for key, field, limits in (("letter_gap_pt", ("letter_spacing", "estimate_pt"), config.LETTER_GAP_LIMITS_PT),
                               ("word_gap_pt", ("word_spacing", "mean_pt"), config.WORD_GAP_LIMITS_PT)):
        try:
            value = style[field[0]][field[1]]
            quality = style[field[0]].get("quality")
        except (KeyError, TypeError, AttributeError):
            raise ExtractError(f"{path} is missing {field[0]}.{field[1]}")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or quality == "insufficient":
            raise ExtractError(f"{path}: {field[0]}.{field[1]} is not a usable measurement "
                               f"(value {value!r}, quality {quality!r}). Re-run spacing.py with a better sample.")
        clamped = min(max(float(value), limits[0]), limits[1])
        if clamped != value:
            warnings.append(f"{field[0]} {value} pt is outside the allowed {limits[0]}-{limits[1]} pt; using {clamped} pt.")
        values[key] = clamped
    values["warnings"] = warnings
    return values


# ---------------------------------------------------------------------------
# Text preparation
# ---------------------------------------------------------------------------

def normalize_text(text, keep=""):
    """Replace typographic characters; anything else non-ASCII becomes "?".

    `keep` lists non-ASCII characters that must survive because the glyph set can draw them
    (the handwritten bullet). Returns (text, warnings).
    """
    for old, new in config.TYPOGRAPHIC_REPLACEMENTS.items():
        text = text.replace(old, new)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    odd = sorted({c for c in text if c != "\n" and c not in keep and not (c == " " or 32 < ord(c) < 127)})
    warnings = []
    if odd:
        warnings.append("Unsupported characters replaced with '?': " + " ".join(repr(c) for c in odd))
        text = "".join("?" if c in odd else c for c in text)
    return text, warnings


def split_paragraphs(text):
    """One entry per input line: a list of words, or [] for a blank line."""
    return [line.split() for line in text.split("\n")]


def split_indents(text):
    """Number of leading spaces of each input line (same length as split_paragraphs)."""
    return [len(line) - len(line.lstrip(" ")) for line in text.split("\n")]


# A list marker at the start of a line: "*", "-", "1.", "2)", "a." or "A)".
LIST_MARKER = re.compile(r"^(?:[*\u2022-]|\d{1,3}[.)]|[a-z][.)]|[A-Z]\))$")
BULLET = "\u2022"


def check_letters_available(text, library):
    """Letters and digits cannot be faked with a font: every one needs a sample."""
    missing = sorted({c for c in text if c.isalnum() and c not in library["samples"]})
    if missing:
        raise ExtractError("The glyph set has no handwriting sample for: " + " ".join(missing)
                           + ". Re-run extract.py with a complete template, or remove these characters.")


# ---------------------------------------------------------------------------
# Glyph images: fallback font, random transform
# ---------------------------------------------------------------------------

def load_fallback_font(size_px):
    for path in config.FALLBACK_FONT_PATHS:
        try:
            return ImageFont.truetype(path, size_px)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size_px)  # Pillow's built-in scalable font
    except TypeError:
        raise ExtractError("This Pillow version has no scalable built-in font. Set FALLBACK_FONT_PATHS in config.py.")


def make_fallback_glyph(char, font):
    """Draw one punctuation character as a glyph dict, baseline at the font's baseline."""
    stroke = config.FALLBACK_STROKE_PX
    left, top, right, bottom = font.getbbox(char, anchor="ls", stroke_width=stroke)
    pad = 2
    image = Image.new("L", (right - left + 2 * pad, bottom - top + 2 * pad), 0)
    ImageDraw.Draw(image).text((-left + pad, -top + pad), char, fill=255, font=font, anchor="ls",
                               stroke_width=stroke, stroke_fill=255)
    rgba = Image.merge("RGBA", (Image.new("L", image.size, 0),) * 3 + (image,))
    return {"char": char, "sample": None, "image": rgba, "baseline_row": float(-top + pad)}


@functools.lru_cache(maxsize=4)
def ink_table(threshold):
    """Lookup table that turns alpha values into ink (255) or no ink (0)."""
    return [255 if a >= threshold else 0 for a in range(256)]


def ink_box(image):
    """Bounding box (left, top, right, bottom) of the visible ink in an RGBA image or an alpha ("L") mask."""
    alpha = image if image.mode == "L" else image.getchannel("A")
    return alpha.point(ink_table(config.GLYPH_INK_ALPHA)).getbbox()


def black_ink(alpha):
    """An RGBA image of black ink with this alpha mask."""
    image = Image.new("RGBA", alpha.size, (0, 0, 0, 0))
    image.putalpha(alpha)
    return image


def normalize_baselines(library):
    """Choose, for every glyph, the image row that should sit on the ruled line.

    The recorded baseline is the printed guide, and the writer did not rest letters
    on it consistently, so using it directly makes the text bob up and down. Instead:
      * ordinary letters and digits have a target of 0: their lowest ink sits on the line;
      * descender letters (config.DESCENDER_CHARS) have a target depth below the line,
        learned from this writer's own samples that visibly hang below the guide
        (their median), capped at DESCENDER_MAX_FRACTION of the glyph's height. The
        recorded guide cannot tell us a descender's depth for samples drawn above it.
    The ink then lands at  target + BASELINE_KEEP_FRACTION * (sample's own deviation
    from target)  so a little of each sample's natural lean survives.

    Each glyph gets baseline_row (used for placement), recorded_baseline_row (the
    original, untouched), ink_top/ink_bottom and landing_px. Returns a list of warnings.
    """
    warnings = []
    px_per_pt = library["pixels_per_point"]
    groups = library["samples"]
    for group in groups.values():
        for glyph in group:
            top, bottom = ink_box(glyph["image"])[1::2]
            glyph["recorded_baseline_row"] = glyph["baseline_row"]
            glyph["ink_top"], glyph["ink_bottom"] = top, bottom
            glyph["hang_px"] = bottom - glyph["recorded_baseline_row"]  # + = ink ends below the guide
    if not config.BASELINE_NORMALIZE:
        for group in groups.values():
            for glyph in group:
                glyph["landing_px"] = glyph["hang_px"]
        return warnings
    # Punctuation is not "ink on the line": commas hang, quotes float. Its recorded guide-relative
    # placement is kept as written (see below), so it takes no part in the letter statistics.

    hanging = [g["hang_px"] for char in config.DESCENDER_CHARS for g in groups.get(char, [])
               if g["hang_px"] >= config.DESCENDER_MIN_HANG_PT * px_per_pt]
    depth = sorted(hanging)[len(hanging) // 2] if hanging else None
    needed = [c for c in config.DESCENDER_CHARS if c in groups]
    if depth is None and needed:
        warnings.append("No descender sample visibly hangs below the guide, so descender depth is unknown; "
                        "descender letters keep their recorded baseline.")

    for char, group in groups.items():
        for glyph in group:
            if char in config.PUNCTUATION_CHARS:
                glyph["landing_px"] = glyph["hang_px"]            # baseline_row stays the recorded guide row
                continue
            if char in config.DESCENDER_CHARS:
                if depth is None:
                    glyph["landing_px"] = glyph["hang_px"]  # nothing better is known
                    glyph["baseline_row"] = glyph["recorded_baseline_row"]
                    continue
                target = min(depth, config.DESCENDER_MAX_FRACTION * (glyph["ink_bottom"] - glyph["ink_top"]))
            else:
                target = 0.0
            glyph["landing_px"] = target + config.BASELINE_KEEP_FRACTION * (glyph["hang_px"] - target)
            glyph["baseline_row"] = glyph["ink_bottom"] - glyph["landing_px"]
    return warnings


def transform_glyph(glyph, rng, base_scale, jitter=True):
    """Scale, rotate and trim one glyph occurrence.

    Rotation is about the point on the baseline under the glyph's centre, so the
    glyph tilts in place on the line. The image is trimmed to its visible ink and
    baseline_row is updated for the trim, so layout can rely on both.

    Handwriting is always black, so only the alpha mask is resized and rotated: the same result as working on
    all four RGBA channels, for a quarter of the work.
    """
    if jitter:
        scale = base_scale * (1 + rng.uniform(-config.SCALE_JITTER, config.SCALE_JITTER))
        angle = rng.uniform(-config.ROTATION_MAX_DEG, config.ROTATION_MAX_DEG)
        dy = rng.uniform(-config.BASELINE_JITTER_PX, config.BASELINE_JITTER_PX)
    else:
        scale, angle, dy = base_scale, 0.0, 0.0

    if "alpha" not in glyph:
        glyph["alpha"] = glyph["image"].getchannel("A")
    source = glyph["alpha"]
    width, height = max(1, round(source.width * scale)), max(1, round(source.height * scale))
    scaled = source.resize((width, height), Image.LANCZOS)  # one scale for both axes: shape is kept
    baseline = glyph["baseline_row"] * height / source.height

    # Transparent border big enough that the rotation can never push ink off the canvas.
    pivot = (width / 2, baseline)
    reach = max(math.hypot(x - pivot[0], y - pivot[1]) for x in (0, width) for y in (0, height))
    margin = math.ceil(reach * math.radians(config.ROTATION_MAX_DEG)) + 2
    canvas_image = Image.new("L", (width + 2 * margin, height + 2 * margin), 0)
    canvas_image.paste(scaled, (margin, margin))
    if angle:
        canvas_image = canvas_image.rotate(angle, resample=Image.BICUBIC, center=(pivot[0] + margin, pivot[1] + margin))

    box = ink_box(canvas_image) or (0, 0, canvas_image.width, canvas_image.height)
    alpha = canvas_image.crop(box)
    return {"char": glyph["char"], "sample": glyph["sample"], "image": black_ink(alpha), "alpha": alpha,
            "baseline_row": margin + baseline - box[1], "dy": dy, "angle": angle, "scale": scale}


# ---------------------------------------------------------------------------
# Layout context
# ---------------------------------------------------------------------------

def build_context(library, style, seed=None, compact=False):
    """Everything layout needs: page geometry in pixels, gaps, random source, extents.

    `compact` uses the tighter ruled-line spacing (config.RENDER_COMPACT_LINE_PITCH_PT), but never closer than
    the writer's tallest-plus-deepest glyphs need."""
    px = config.EXTRACT_DPI / 72  # render pixels per point
    glyph_px = px * config.RENDER_GLYPH_SCALE / library["pixels_per_point"]
    rng = random.Random(seed)

    # Fallback glyphs are sized so their cap height matches the writer's capitals.
    capitals = [g["baseline_row"] * glyph_px for c, group in library["samples"].items() if c.isupper() for g in group]
    cap_height_px = sorted(capitals)[len(capitals) // 2] if capitals else 14 * px
    font = load_fallback_font(max(8, round(cap_height_px / config.FALLBACK_CAP_HEIGHT_RATIO)))
    fallback = {c: make_fallback_glyph(c, font) for c in string.punctuation if c not in library["samples"]}

    # Worst-case extent above/below the baseline, including scale, rotation and jitter.
    handwritten = [g for group in library["samples"].values() for g in group]
    scaled_up = glyph_px * (1 + config.SCALE_JITTER)
    above = below = reach = 0
    for glyphs, factor in ((handwritten, scaled_up), (list(fallback.values()), 1.0)):
        if not glyphs:
            continue
        above = max(above, max(g["baseline_row"] for g in glyphs) * factor)
        below = max(below, max(g["image"].height - g["baseline_row"] for g in glyphs) * factor)
        reach = max(reach, max(math.hypot(g["image"].width, g["image"].height) for g in glyphs) * factor)
    allowance = math.ceil(reach * math.radians(config.ROTATION_MAX_DEG)) + config.BASELINE_JITTER_PX + 2
    above, below = math.ceil(above + allowance), max(0, math.ceil(below + allowance))

    page_w, page_h = round(config.PAGE_WIDTH * px), round(config.PAGE_HEIGHT * px)
    left, right = config.MARGIN_LEFT * px, (config.PAGE_WIDTH - config.MARGIN_RIGHT) * px
    pitch = config.RENDER_LINE_PITCH_PT * px
    if compact:
        pitch = min(pitch, max(config.RENDER_COMPACT_LINE_PITCH_PT * px, above + below + 1))
    first = config.MARGIN_TOP * px + above
    bottom_limit = (config.PAGE_HEIGHT - config.MARGIN_BOTTOM) * px
    baselines = []
    row = first
    while row + below <= bottom_limit:
        baselines.append(row)
        row += pitch
    if not baselines:
        raise ExtractError("No writing line fits between the page margins; reduce margins or glyph size in config.py")

    warnings = list(style["warnings"])
    if above + below > pitch:
        warnings.append(f"Tallest and deepest glyphs ({(above + below) / px:.0f} pt together) can exceed the "
                        f"{pitch / px:.0f} pt line pitch; neighbouring lines might touch.")
    widths = [g["image"].width for c, group in library["samples"].items() if c.isalnum() for g in group]
    average_advance = (sum(widths) / len(widths) if widths else 14 * px / glyph_px) * glyph_px
    return {
        "px": px, "glyph_px": glyph_px, "rng": rng, "library": library, "fallback": fallback,
        "page_size": (page_w, page_h), "left": left, "right": right, "baselines": baselines,
        "letter_gap": style["letter_gap_pt"] * px, "word_gap": style["word_gap_pt"] * px,
        "indent_px": config.RENDER_INDENT_PT_PER_SPACE * px, "bullet_gap": config.RENDER_BULLET_GAP_PT * px,
        "last_sample": {}, "warnings": warnings,
        # What image placement needs: line pitch, the top of the writing area, how far handwriting reaches
        # below / above its line (images keep clear of both), and how many images were placed.
        "pitch": pitch, "content_top": config.MARGIN_TOP * px, "reach_above": above, "reach_below": below,
        "images_placed": 0,
        # Compact layout: typical width of one handwritten character (for deciding whether a row fits).
        "compact": compact, "avg_advance": average_advance,
    }


# ---------------------------------------------------------------------------
# Building words and laying them out
# ---------------------------------------------------------------------------

def choose_sample(char, ctx):
    """Random sample of `char`, avoiding the one used for its previous occurrence."""
    group = ctx["library"]["samples"][char]
    last = ctx["last_sample"].get(char)
    options = [i for i in range(len(group)) if i != last] or [0]
    index = ctx["rng"].choice(options)
    ctx["last_sample"][char] = index
    return group[index]


def build_item(char, ctx):
    if char in ctx["library"]["samples"]:
        return transform_glyph(choose_sample(char, ctx), ctx["rng"], ctx["glyph_px"])
    # No jitter for punctuation: tiny marks look worse tilted, and it keeps them on the line.
    return transform_glyph(ctx["fallback"][char], ctx["rng"], 1.0, jitter=False)


def word_width(items, letter_gap):
    return sum(i["image"].width for i in items) + letter_gap * (len(items) - 1)


def image_band(ctx, first_row, last_row):
    """(top, bottom) pixel rows of the free space between ruled lines first_row..last_row (inclusive).

    The bottom is the last ruled line itself. The top keeps clear of the descenders of the line above
    (handwriting reaches ctx["reach_below"] below its line); on a page's first row it is the top margin.
    """
    top = max(ctx["baselines"][first_row] - ctx["pitch"] + ctx["reach_below"], ctx["content_top"])
    return top, ctx["baselines"][last_row]


def rows_needed(ctx, first_row, needed_px):
    """Fewest whole ruled lines, starting at first_row, whose free space is at least needed_px; None if the
    page does not have that many lines left."""
    for last_row in range(first_row, len(ctx["baselines"])):
        top, bottom = image_band(ctx, first_row, last_row)
        if bottom - top >= needed_px - 1e-6:
            return last_row - first_row + 1
    return None


def layout_text(paragraphs, ctx, indents=None):
    """Place every word. Returns a list of pages:
    {"lines": [{"baseline", "items": [(x_left, item)]}], "images": [{"x", "y", "w", "h", "block"}]}.

    Nothing is dropped: a full line wraps, a full page starts a new page, and a word wider
    than a line is broken between characters.

    `indents` (optional, one number of leading spaces per paragraph) indents a line. A line
    that starts with a list marker ("*", "-", "1.") gets a small fixed gap after the marker, and
    its wrapped lines hang under the text instead of under the marker.

    An entry of `paragraphs` may also be an image block (see make_image_block). It is placed where it
    falls in the text, takes whole ruled lines so handwriting can never overlap it, keeps its shape, and
    moves to the next page if it does not fit in what is left of this one.
    """
    pages = []
    # "recent" collects the lines of the text paragraph just laid out, so a picture that has to move to a new
    # page can take the short line that introduces it ("Figure 1 shows ...") along instead of stranding it.
    state = {"page": None, "line_index": -1, "line": None, "recent": None}
    indents = indents or [0] * len(paragraphs)
    max_indent = config.RENDER_MAX_INDENT_FRACTION * (ctx["right"] - ctx["left"])

    def new_page():
        state["page"] = {"lines": [], "images": [], "rules": [], "baselines": ctx["baselines"]}
        pages.append(state["page"])
        state["line_index"] = -1

    def lines_to_keep_with(needed_px, placement):
        """The short text paragraph directly above the picture, if it should travel with it to the next page.

        Only a paragraph of at most config.IMAGE_KEEP_WITH_LINES lines that sits directly above the picture (no
        blank line between), is wholly on this page, is not everything on the page, and leaves room for the picture
        under it on a fresh page.
        """
        recent, here = state["recent"], state["page"]["lines"]
        if not recent or len(recent) > config.IMAGE_KEEP_WITH_LINES or len(recent) >= len(here):
            return []
        if not all(a is b for a, b in zip(here[-len(recent):], recent)):
            return []
        first_row = len(recent) + placement["space_above"]
        if first_row >= len(ctx["baselines"]) or rows_needed(ctx, first_row, needed_px) is None:
            return []
        return list(recent)

    def place_image(block):
        placement, rows_total = block["placement"], len(ctx["baselines"])
        px, pad = ctx["px"], config.IMAGE_PAD_PT * ctx["px"]
        if state["page"] is None:
            new_page()
        full_top, full_bottom = image_band(ctx, 0, rows_total - 1)
        size = pictures.resolve_size(block["loaded"]["size"], placement, (ctx["right"] - ctx["left"]) / px,
                                     (full_bottom - full_top - 2 * pad) / px)
        width, height = size["width_pt"] * px, size["height_pt"] * px
        start = state["line_index"] + 1 + placement["space_above"]
        rows = rows_needed(ctx, start, height + 2 * pad) if start < rows_total else None
        if rows is None:
            carried = []
            if state["line_index"] >= 0:                 # not enough room under the text: next page
                carried = lines_to_keep_with(height + 2 * pad, placement)
                if carried:                              # the introducing line moves too, keeping its own look
                    del state["page"]["lines"][-len(carried):]
                new_page()
                for number, line in enumerate(carried):
                    line["baseline"] = ctx["baselines"][number]
                    state["page"]["lines"].append(line)
                state["line_index"] = len(carried) - 1
                ctx["warnings"].append(f"'{placement['name']}' did not fit under the text above it, so it starts on a new page"
                                       + (" together with the line that introduces it." if carried else "."))
            start = state["line_index"] + 1 + (placement["space_above"] if carried else 0)
            rows = rows_needed(ctx, start, height + 2 * pad)  # an empty page always has room: the size was limited to it
        top, bottom = image_band(ctx, start, start + rows - 1)
        y = top + (bottom - top - height) / 2
        margin = placement["side_margin_pt"] * px
        if placement["align"] == "left":
            x = ctx["left"] + margin
        elif placement["align"] == "right":
            x = ctx["right"] - margin - width
        else:
            x = (ctx["left"] + ctx["right"]) / 2 - width / 2
        state["page"]["images"].append({"x": x, "y": y, "w": width, "h": height, "block": block})
        ctx["images_placed"] += 1
        ctx["warnings"].extend(size["warnings"])
        if size["limited"]:
            ctx["warnings"].append(f"'{placement['name']}' was scaled down to fit {size['limited']}.")
        state["line_index"] = min(start + rows - 1 + placement["space_below"], rows_total)
        state["line"] = None

    def advance_line(blank=False):
        """Move to the next ruled line; returns False if a blank line was swallowed at a page bottom."""
        if state["page"] is None:
            new_page()
        nxt = state["line_index"] + 1
        if nxt >= len(ctx["baselines"]):
            if blank:
                state["line_index"] = len(ctx["baselines"])  # whitespace only; the next text starts a new page
                return False
            new_page()
            nxt = 0
        state["line_index"] = nxt
        state["line"] = {"baseline": ctx["baselines"][nxt], "items": []}
        state["page"]["lines"].append(state["line"])
        if state["recent"] is not None:
            state["recent"].append(state["line"])
        return True

    def place_text(words, indent):
        state["recent"] = []
        advance_line()
        line_start = ctx["left"] + min(indent * ctx["indent_px"], max_indent)
        wrap_start = line_start                      # where wrapped lines begin (moved right for bullets)
        has_marker = len(words) > 1 and LIST_MARKER.match(words[0]) is not None
        x, at_start = line_start, True
        for index, word in enumerate(words):
            if has_marker and index == 0 and word == "*" and BULLET in ctx["library"]["samples"]:
                word = BULLET       # a list-marker asterisk is drawn as the handwritten bullet
            items = [build_item(c, ctx) for c in word]
            width = word_width(items, ctx["letter_gap"])
            gap = ctx["bullet_gap"] if has_marker and index == 1 else ctx["word_gap"]
            if not at_start and x + gap + width > ctx["right"]:
                advance_line()
                x, at_start = wrap_start, True
            x += 0 if at_start else gap

            if width <= ctx["right"] - x:
                for item in items:
                    state["line"]["items"].append((x, item))
                    x += item["image"].width + ctx["letter_gap"]
            else:
                # One word wider than a whole line: break it between characters.
                for item in items:
                    if x + item["image"].width > ctx["right"] and x > wrap_start:
                        advance_line()
                        x = wrap_start
                    state["line"]["items"].append((x, item))
                    x += item["image"].width + ctx["letter_gap"]
            x -= ctx["letter_gap"]  # the gap after a word's last glyph is replaced by the word gap
            at_start = False
            if has_marker and index == 0:
                wrap_start = x + ctx["bullet_gap"]   # text after the marker starts here; wrapped lines align to it

    # ---- compact layout: tables, keep-together groups -------------------------------------------------------

    def lines_so_far():
        return sum(len(page["lines"]) for page in pages)

    def snapshot():
        """Everything a group needs to put back if its trial layout is rejected."""
        page = state["page"]
        return {"pages": len(pages), "page": page, "lines": len(page["lines"]) if page else 0,
                "images": len(page["images"]) if page else 0, "rules": len(page["rules"]) if page else 0,
                "line_index": state["line_index"], "line": state["line"],
                "recent": None if state["recent"] is None else list(state["recent"]),
                "rng": ctx["rng"].getstate(), "last": dict(ctx["last_sample"]),
                "warnings": len(ctx["warnings"]), "placed": ctx["images_placed"]}

    def restore(snap):
        del pages[snap["pages"]:]
        page = state["page"] = snap["page"]
        if page:
            del page["lines"][snap["lines"]:]
            del page["images"][snap["images"]:]
            del page["rules"][snap["rules"]:]
        state.update(line_index=snap["line_index"], line=snap["line"], recent=snap["recent"])
        ctx["rng"].setstate(snap["rng"])
        ctx["last_sample"].clear()
        ctx["last_sample"].update(snap["last"])
        del ctx["warnings"][snap["warnings"]:]
        ctx["images_placed"] = snap["placed"]

    def page_of(line):
        for page in reversed(pages[-3:]):
            if any(line is other for other in page["lines"]):
                return page
        return None

    def place_group(group, allow_move=True):
        """Lay a group out; if it was split across pages when it did not have to be, take it back and start it
        on a fresh page instead, unless that would leave too much of this page blank."""
        items, indents, mode = group["items"], group["indents"], group["mode"]
        snap, rows_before, pages_before = snapshot(), lines_so_far(), len(pages)
        had_content = state["page"] is not None and state["line_index"] >= 0
        free_rows = len(ctx["baselines"]) - (state["line_index"] + 1) if state["page"] is not None else len(ctx["baselines"])
        lead_page, body_first = None, None
        for number, (entry, indent) in enumerate(zip(items, indents)):
            if mode == "start" and number == len(items) - 1:
                lead_page = state["page"]
            place_entry(entry, indent)
            if mode == "start" and number == len(items) - 1 and state["recent"]:
                body_first = state["recent"][0]
        split = len(pages) > pages_before and pages_before > 0
        if mode == "start":
            split = (lead_page is not None and body_first is not None and page_of(body_first) is not lead_page)
        if not (allow_move and had_content and split):
            return
        used = lines_so_far() - rows_before
        fits_a_page = used <= len(ctx["baselines"]) or mode == "start"
        if fits_a_page and free_rows <= config.KEEP_MAX_WASTE_FRACTION * len(ctx["baselines"]):
            restore(snap)
            new_page()
            place_group(group, allow_move=False)

    def place_table(block):
        """Rows of cells in aligned columns, with a ruled box and column lines.

        Each column is as wide as its widest cell if the table fits the page; otherwise the columns share the
        width and long cells wrap inside their column (a row then takes several ruled lines, never split between
        pages). A table that runs onto another page breaks between rows and repeats its heading row there. A
        table that cannot fit even with every cell wrapped is written as plain lines."""
        rows, header = block["rows"], block["header"]
        columns, available = len(rows[0]), ctx["right"] - ctx["left"]
        word_gap, letter_gap, px = ctx["word_gap"], ctx["letter_gap"], ctx["px"]

        def plain_lines(reason):
            ctx["warnings"].append(reason)
            for row in rows:
                joined = []
                for number, cell in enumerate(row):
                    joined.extend(cell + (["|"] if number < columns - 1 else []))
                place_text(joined, 0)

        built = [[[[build_item(c, ctx) for c in word] for word in cell] for cell in row] for row in rows]
        word_w = [[[word_width(w, letter_gap) for w in cell] for cell in row] for row in built]
        narrowest = [max(max(row[c]) for row in word_w) for c in range(columns)]
        # A column wants the width of its widest DATA cell (a heading can wrap); never less than its widest word.
        body = word_w[1:] if header and len(word_w) > 1 else word_w
        natural = [max(narrowest[c], max(sum(row[c]) + word_gap * (len(row[c]) - 1) for row in body)) for c in range(columns)]
        data_rows = rows[1:] if header and len(rows) > 1 else rows
        numeric = [all(any(ch.isdigit() for ch in " ".join(row[c])) for row in data_rows) for c in range(columns)]
        gap, widths = None, None
        for candidate in (config.TABLE_COLUMN_GAP_PT * px, config.TABLE_MIN_COLUMN_GAP_PT * px):
            gap = candidate
            usable = available - gap * columns
            if sum(natural) <= usable:                   # everything fits as written
                widths = list(natural)
                break
        if widths is None:
            usable = available - gap * columns
            if sum(narrowest) > usable:
                return plain_lines("A table was too wide to keep in columns, so its rows are written as lines.")
            # Numbers keep their full width; text columns share what is left and wrap inside it.
            fixed = [natural[c] if numeric[c] else narrowest[c] for c in range(columns)]
            if sum(fixed) > usable:
                fixed = list(narrowest)
            flexible = [c for c in range(columns) if fixed[c] < natural[c]]
            spare = usable - sum(fixed)
            wants = {c: natural[c] - fixed[c] for c in flexible}
            widths = list(fixed)
            for c in flexible:
                widths[c] += min(wants[c], spare * wants[c] / sum(wants.values()))
        # Wrap every cell to its column.
        wrapped = []
        for r, row in enumerate(built):
            cells = []
            for c, cell in enumerate(row):
                lines, current, current_width = [], [], 0.0
                for number, word in enumerate(cell):
                    w = word_w[r][c][number]
                    if current and current_width + word_gap + w > widths[c] + 1e-6:
                        lines.append(current)
                        current, current_width = [], 0.0
                    current_width += (word_gap if current else 0) + w
                    current.append(word)
                lines.append(current)
                cells.append(lines)
            wrapped.append(cells)
        edge, starts, x = ctx["left"], [], ctx["left"] + gap / 2
        for c in range(columns):
            starts.append(x)
            x += widths[c] + gap
        box_right = edge + sum(widths) + gap * columns

        def write_row(r):
            """Write row r on the next ruled lines; returns (first, last) line indexes and the line objects."""
            count = max(len(lines) for lines in wrapped[r])
            used = []
            for number in range(count):
                advance_line()
                used.append((state["line_index"], state["line"]))
                for c, lines in enumerate(wrapped[r]):
                    if number >= len(lines):
                        continue
                    x = starts[c]
                    for index, word in enumerate(lines[number]):
                        x += word_gap if index else 0
                        for item in word:
                            state["line"]["items"].append((x, item))
                            x += item["image"].width + letter_gap
                        x -= letter_gap
            return used

        segments = []                                    # one per page the table appears on
        if state["page"] is None:
            new_page()                                   # a table can be the very first thing in a document
        for r in range(len(rows)):
            need = max(len(lines) for lines in wrapped[r])
            room = len(ctx["baselines"]) - (state["line_index"] + 1) if state["page"] is not None else len(ctx["baselines"])
            if state["page"] is not None and state["line_index"] >= 0 and need > room:
                new_page()                               # this row would be split between pages: start a new one
            current = segments[-1] if segments else None
            if current is None or current["page"] is not state["page"]:
                if current is not None and header and len(current["rows"]) == 1:
                    for _, line in current["lines"][0]:  # only the heading fitted: take it back, it would be stranded
                        for position, other in enumerate(current["page"]["lines"]):
                            if other is line:
                                del current["page"]["lines"][position]
                                break
                    segments.pop()
                current = {"page": state["page"], "rows": [], "lines": []}
                segments.append(current)
                if header and r > 0:                     # a continuation page repeats the heading row
                    used = write_row(0)
                    current["rows"].append((used[0][0], used[-1][0]))
                    current["lines"].append(used)
            used = write_row(r)
            current["rows"].append((used[0][0], used[-1][0]))
            current["lines"].append(used)
        state["recent"] = None

        for segment in segments:
            top = image_band(ctx, segment["rows"][0][0], segment["rows"][0][0])[0] + 1
            bottom = ctx["baselines"][segment["rows"][-1][1]]
            rules = segment["page"]["rules"]
            rules.extend([(edge, top, box_right, top), (edge, top, edge, bottom), (box_right, top, box_right, bottom)])
            for c in range(1, columns):
                x = starts[c] - gap / 2
                rules.append((x, top, x, bottom))
            for number, (_, last) in enumerate(segment["rows"]):
                y = ctx["baselines"][last]               # a rule under each row, on the ruled line it was written on
                heavy = header and number == 0
                rules.append((edge, y, box_right, y))
                if heavy:
                    rules.append((edge, y + 2, box_right, y + 2))

    def place_entry(entry, indent):
        if isinstance(entry, dict):
            kind = entry.get("kind")
            if kind == "table":
                place_table(entry)
            elif kind == "group":
                place_group(entry)
            else:                                        # an image block
                place_image(entry)
                state["recent"] = None
        elif not entry:
            state["recent"] = None                       # a blank line separates a paragraph from what follows
            advance_line(blank=True)
        else:
            place_text(entry, indent)

    for entry, indent in zip(paragraphs, indents):
        place_entry(entry, indent)
    return pages


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def paste_position(x_left, baseline, item):
    """Top-left pixel where an item's image is pasted so its baseline row sits on the line."""
    return round(x_left), round(baseline + item["dy"] - item["baseline_row"])


def compose_page(page, ctx):
    """Handwriting layer for one page: black ink on transparent (mode "LA"), writing only (no paper, no rules).

    Solid ink is painted through each glyph's mask. (Pasting an RGBA glyph through its own alpha, as this used
    to do, multiplied the alpha by itself and made every soft pen edge half as dark as it was written.)
    """
    ink = Image.new("L", ctx["page_size"], 0)
    for line in page["lines"]:
        for x_left, item in line["items"]:
            ink.paste(255, paste_position(x_left, line["baseline"], item), item["alpha"])
    return Image.merge("LA", (Image.new("L", ink.size, 0), ink))


def px_to_pdf_y(row_px, ctx):
    """Pixel row (down from the page top) -> PDF y (up from the page bottom), in points."""
    return config.PAGE_HEIGHT - row_px / ctx["px"]


def draw_rules(pdf, page, ctx):
    """The ruled box and column lines of tables, as vector lines (under the handwriting)."""
    if not page.get("rules"):
        return
    pdf.setStrokeGray(config.TABLE_RULE_GRAY)
    pdf.setLineWidth(config.TABLE_RULE_WIDTH)
    for x0, y0, x1, y1 in page["rules"]:
        pdf.line(x0 / ctx["px"], px_to_pdf_y(y0, ctx), x1 / ctx["px"], px_to_pdf_y(y1, ctx))
    pdf.setLineWidth(config.RULE_WIDTH)


def draw_images(pdf, page, ctx):
    """Put the page's pictures on the PDF as their own image objects, at their own resolution.

    Nothing is merged into the handwriting layer, so a graph's thin lines and small labels are never
    resampled together with the page. Transparency is kept (alpha becomes a PDF soft mask).
    """
    for placed in page.get("images", []):
        block, px = placed["block"], ctx["px"]
        x, width, height = placed["x"] / px, placed["w"] / px, placed["h"] / px
        y = px_to_pdf_y(placed["y"] + placed["h"], ctx)          # PDF y of the picture's bottom edge
        if block["placement"]["white_background"]:
            pdf.setFillGray(1)
            pdf.rect(x, y, width, height, stroke=0, fill=1)
        picture = pictures.pdf_image(block["loaded"], width)
        pdf.drawImage(ImageReader(picture), x, y, width, height, mask="auto" if picture.mode == "RGBA" else None)


def write_pdf(pages, ctx, path):
    """Write the multipage PDF: paper and ruled lines as vector graphics, images, then handwriting on top."""
    text_encoding = rl_config.useA85
    rl_config.useA85 = 0            # store image data as it is: text-encoding it is slow and makes the file 25% bigger
    try:
        _write_pdf(pages, ctx, path)
    finally:
        rl_config.useA85 = text_encoding


def _write_pdf(pages, ctx, path):
    # invariant=1 removes timestamps, so the same seed gives byte-identical files.
    pdf = canvas.Canvas(str(path), pagesize=(config.PAGE_WIDTH, config.PAGE_HEIGHT), invariant=1)
    pdf.setTitle("Handwritten notes")
    for page in pages:
        pdf.setFillGray(config.PAPER_GRAY)
        pdf.rect(0, 0, config.PAGE_WIDTH, config.PAGE_HEIGHT, stroke=0, fill=1)
        pdf.setStrokeGray(config.RULE_GRAY)
        pdf.setLineWidth(config.RULE_WIDTH)
        for baseline in page["baselines"]:
            y = px_to_pdf_y(baseline, ctx)
            pdf.line(0, y, config.PAGE_WIDTH, y)
        draw_rules(pdf, page, ctx)
        draw_images(pdf, page, ctx)
        pdf.drawImage(ImageReader(compose_page(page, ctx)), 0, 0, config.PAGE_WIDTH, config.PAGE_HEIGHT, mask="auto")
        pdf.showPage()
    pdf.save()


def write_previews(pdf_path, stem):
    """Rasterise the PDF to PNGs in output/preview/ for checking by eye."""
    config.PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    scale = config.PREVIEW_DPI / 72
    paths = []
    with pymupdf.open(pdf_path) as document:
        for number, page in enumerate(document, start=1):
            path = config.PREVIEW_DIR / f"render_{stem}_page{number}.png"
            page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).save(path)
            paths.append(path)
    return paths


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def make_image_block(placement):
    """An image block for layout_text from a placement dict that also carries the file bytes in "data"."""
    placement = pictures.clean_placement(placement)
    return {"kind": "image", "placement": placement, "loaded": pictures.load_image(placement.get("data"))}


def merge_images(paragraphs, indents, blocks):
    """Put image blocks between the lines of text they follow.

    `blocks` carry placement["after_line"] = how many text lines come before the image (0 = very top,
    more than the number of lines = the very end). Images with the same spot keep their given order.
    Returns the new (paragraphs, indents); the inputs are not changed.
    """
    merged, merged_indents = [], []
    waiting = sorted(enumerate(blocks), key=lambda pair: (pair[1]["placement"]["after_line"], pair[0]))
    index = 0
    for line_number in range(len(paragraphs) + 1):
        while index < len(waiting) and min(waiting[index][1]["placement"]["after_line"], len(paragraphs)) <= line_number:
            merged.append(waiting[index][1])
            merged_indents.append(0)
            index += 1
        if line_number < len(paragraphs):
            merged.append(paragraphs[line_number])
            merged_indents.append(indents[line_number])
    return merged, merged_indents


LAYOUTS = ("standard", "compact")
TABLE_STYLES = ("grid", "inline")


def estimated_width(text, ctx):
    """About how wide `text` will be when written, in pixels (no glyphs are built, so nothing random is used)."""
    words = text.split()
    return (sum(len(w) for w in words) * (ctx["avg_advance"] + ctx["letter_gap"])
            + max(0, len(words) - 1) * ctx["word_gap"])


def table_entries(entry, ctx, table_style):
    """Layout entries for one table: a table block, or (inline style) one line per row when every row fits a line.

    When the inline style was asked for but cannot be used, the table is kept and a note says why."""
    rows, header = entry["rows"], entry["header"]
    if table_style == "inline":
        if not header:
            ctx["warnings"].append("A table has no heading row to name its columns, so it was kept as a table "
                                   "instead of being written one row per line.")
        else:
            records = [blocks.inline_record(rows[0], row) for row in rows[1:]]
            limit = (ctx["right"] - ctx["left"]) * config.INLINE_FIT_FRACTION
            if records and all(estimated_width(record, ctx) <= limit for record in records):
                return [record.split() for record in records]
            ctx["warnings"].append("The rows of a table are too long to write on one line at this handwriting size, "
                                   "so it was kept as a table.")
    return [{"kind": "table", "rows": [[cell.split() for cell in row] for row in rows], "header": header}]


def compact_entries(text, ctx, table_style="grid"):
    """The text as layout entries for the compact layout: [(entry, indent, end)].

    `end` is how many source lines the entry covers (counted from the start), which is how an image's
    "after line N" finds its place. Entries are words, blank lines ([]), tables, or keep-together groups.
    """
    lines = text.split("\n")
    entries = blocks.group(blocks.compact(blocks.analyze(lines)))

    def convert(item):
        if item["kind"] == "table":
            return [(e, 0) for e in table_entries(item, ctx, table_style)]
        line = item["text"]
        return [(line.split(), len(line) - len(line.lstrip(" ")))]

    result = []
    for entry in entries:
        if entry["kind"] == "blank":
            result.append(([], 0, entry["last"] + 1))
        elif entry["kind"] == "group":
            items, indents, ends = [], [], []
            for item in entry["items"]:
                for converted, indent in convert(item):
                    items.append(converted)
                    indents.append(indent)
                    ends.append(item["last"] + 1)
            result.append(({"kind": "group", "items": items, "indents": indents, "ends": ends, "mode": entry["mode"]},
                           0, entry["last"] + 1))
        else:
            for converted, indent in convert(entry):
                result.append((converted, indent, entry["last"] + 1))
    return result


def merge_images_by_source(entries, image_blocks):
    """Put image blocks into compact entries by "after line N" (N counts source lines).

    An image whose spot is inside a keep-together group splits the group there, so it still lands between the
    same two lines of text. Returns (paragraphs, indents) for layout_text."""
    waiting = sorted(enumerate(image_blocks), key=lambda pair: (pair[1]["placement"]["after_line"], pair[0]))
    merged, indents, index = [], [], 0

    def add(entry, indent=0):
        merged.append(entry)
        indents.append(indent)

    def flush(upto):
        nonlocal index
        while index < len(waiting) and waiting[index][1]["placement"]["after_line"] <= upto:
            add(waiting[index][1])
            index += 1

    flush(0)
    for entry, indent, end in entries:
        if isinstance(entry, dict) and entry.get("kind") == "group" and index < len(waiting):
            cut = next((n for n, e in enumerate(entry["ends"][:-1])
                        if waiting[index][1]["placement"]["after_line"] <= e), None)
            if cut is not None:
                add({"kind": "group", "items": entry["items"][:cut + 1], "indents": entry["indents"][:cut + 1],
                     "ends": entry["ends"][:cut + 1], "mode": "all"})
                flush(entry["ends"][cut])
                for item, item_indent, item_end in zip(entry["items"][cut + 1:], entry["indents"][cut + 1:], entry["ends"][cut + 1:]):
                    add(item, item_indent)
                    flush(item_end)
                continue
        add(entry, indent)
        flush(end)
    flush(10 ** 9)
    return merged, indents


def render_text(text, glyph_dir, seed=None, images=None, layout="standard", table_style="grid"):
    """Whole pipeline up to (not including) the PDF. Returns (pages, ctx, warnings, normalized text).

    `images` (optional) is a list of placement dicts, each with its file bytes in "data" (see images.py).
    `layout` is "standard" (the default: every line is written as it is, nothing about the text is
    interpreted) or "compact" (see blocks.py: tables kept in columns, blank lines after headings dropped,
    short groups kept on one page, tighter ruled lines). `table_style` "inline" writes each table row as one line
    where it fits. Standard output is exactly what it was before these options existed.
    """
    if layout not in LAYOUTS:
        raise ExtractError(f"Unknown layout '{layout}'. Use one of: " + ", ".join(LAYOUTS) + ".")
    if table_style not in TABLE_STYLES:
        raise ExtractError(f"Unknown table style '{table_style}'. Use one of: " + ", ".join(TABLE_STYLES) + ".")
    if not text.strip():
        raise ExtractError("The text to render is empty.")
    library = load_glyph_library(glyph_dir)
    baseline_warnings = normalize_baselines(library)
    style = load_style(glyph_dir)
    text, warnings = normalize_text(text, keep=BULLET if BULLET in library["samples"] else "")
    check_letters_available(text, library)
    ctx = build_context(library, style, seed, compact=layout == "compact")
    if layout == "compact":
        blocks_to_place = [make_image_block(p) for p in images] if images else []
        paragraphs, indents = merge_images_by_source(compact_entries(text, ctx, table_style), blocks_to_place)
    else:
        paragraphs, indents = split_paragraphs(text), split_indents(text)
        if images:
            paragraphs, indents = merge_images(paragraphs, indents, [make_image_block(p) for p in images])
    pages = layout_text(paragraphs, ctx, indents)
    return pages, ctx, ctx["warnings"] + baseline_warnings + warnings, text


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Render plain text in your handwriting.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--text", help="text to render")
    source.add_argument("--input", help="UTF-8 text file to render")
    parser.add_argument("--user", required=True, help="glyph folder name, e.g. amaya")
    parser.add_argument("--output", help="output PDF (default: output/<name>_<user>.pdf)")
    parser.add_argument("--seed", type=int, help="random seed, for a reproducible result")
    parser.add_argument("--preview", action="store_true", help="also write PNG previews to output/preview/")
    parser.add_argument("--compact", action="store_true",
                        help="compact layout: tables in columns, tighter spacing, short groups kept on one page")
    parser.add_argument("--inline-tables", action="store_true",
                        help="with --compact: write each table row on one line when it fits")
    return parser.parse_args(argv)


def read_input(args):
    if args.text is not None:
        return args.text, "text"
    if not os.path.isfile(args.input):
        raise ExtractError(f"Input file not found: {args.input}")
    try:
        with open(args.input, encoding="utf-8") as f:
            return f.read(), os.path.splitext(os.path.basename(args.input))[0]
    except UnicodeDecodeError:
        raise ExtractError(f"{args.input} is not UTF-8 text")


def run(args):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.user):
        raise ExtractError("--user may only contain letters, digits, '_' and '-'")
    text, name = read_input(args)
    # "[image: graph.png | size=large]" lines put a picture there; paths are relative to the notes file.
    text, placements = pictures.extract_markers(text, os.path.dirname(os.path.abspath(args.input)) if args.input else ".")
    pages, ctx, warnings, _ = render_text(text, config.GLYPHS_DIR / args.user, args.seed, placements,
                                          layout="compact" if args.compact else "standard",
                                          table_style="inline" if args.inline_tables else "grid")

    output = args.output and os.path.abspath(args.output) or str(config.OUTPUT_DIR / f"{name}_{args.user}.pdf")
    os.makedirs(os.path.dirname(output), exist_ok=True)
    write_pdf(pages, ctx, output)

    for warning in warnings:
        print(f"WARNING: {warning}")
    extra = f" and {ctx['images_placed']} image(s)" if ctx["images_placed"] else ""
    print(f"Rendered {sum(len(l['items']) for p in pages for l in p['lines'])} characters{extra} "
          f"on {len(pages)} page(s), {config.PAGE_WIDTH:g} x {config.PAGE_HEIGHT:g} pt")
    print(f"PDF: {output}")
    if args.preview:
        for path in write_previews(output, os.path.splitext(os.path.basename(output))[0]):
            print(f"Preview: {path}")
    return 0


def main(argv=None):
    try:
        return run(parse_args(argv))
    except ExtractError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
