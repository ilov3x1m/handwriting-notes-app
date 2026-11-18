"""Pictures, graphs and diagrams inside the handwritten pages.

This module knows about image FILES and SIZES; render.py knows about pages. It never touches a PDF.

  load_image(data)                 check and normalise an uploaded PNG / JPEG / WEBP
  new_placement(...)               the settings for one image in the document (size, alignment, margins, spot)
  resolve_size(...)                final width and height in points: the picture's shape is always kept
  describe(...)                    what the person is told about a placement (size on paper, resolution)
  pdf_image(...)                   the picture as it is embedded in the PDF (reduced only if far too sharp)
  extract_markers(text, base_dir)  command-line use: "[image: graph.png | size=large]" lines in a notes file

Rules that protect quality
  * The picture is never stretched: width and height always come from ONE scale factor.
  * Nothing is cropped. A picture too big for the page is scaled down, never cut.
  * Pixels are not recompressed with a lossy codec. The PDF stores them losslessly (a JPEG stays as sharp as
    it arrived). Only a picture sharper than config.IMAGE_MAX_DPI at its printed size is reduced, with LANCZOS.
  * Transparent PNG/WEBP keep their transparency (the paper shows through) unless a white background is asked for.
  * The file type comes from the file's contents, never from its name.
"""

import hashlib
import io
import math
import os
import re

import numpy as np
from PIL import Image, ImageOps

import config
from extract import ExtractError

ALIGNMENTS = ("left", "center", "right")
SIZES = tuple(config.IMAGE_SIZE_LABELS)            # small, medium, large, fit, custom
FORMAT_NAMES = {"PNG": "PNG", "JPEG": "JPEG", "WEBP": "WEBP"}


class ImageError(ExtractError):
    """A problem with an image, worded for the person who chose it."""


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def _to_eight_bit_rgb(image):
    """Modes Pillow cannot convert to RGB directly (16/32-bit greyscale, float) via NumPy."""
    data = np.asarray(image).astype("float64")
    if image.mode.startswith("I;16"):
        data = data / 257.0                      # 0..65535 -> 0..255
    data = np.clip(data, 0, 255).astype("uint8")
    return Image.fromarray(data, "L").convert("RGB")


def normalize_mode(image):
    """RGB or RGBA only. A picture whose alpha is fully opaque becomes plain RGB (smaller, no mask)."""
    if image.mode == "P" and "transparency" in image.info or image.mode in ("RGBA", "LA", "PA", "La", "RGBa"):
        image = image.convert("RGBA")
    elif image.mode in ("I;16", "I;16L", "I;16B", "I", "F"):
        image = _to_eight_bit_rgb(image)
    elif image.mode != "RGB":
        image = image.convert("RGB")             # L, 1, P, CMYK, YCbCr ...
    if image.mode == "RGBA" and image.getchannel("A").getextrema()[0] == 255:
        image = image.convert("RGB")
    return image


def load_image(data):
    """Validate and decode uploaded bytes. Returns a dict:

      {"image": PIL RGB/RGBA, "format": "PNG"|"JPEG"|"WEBP", "size": (w, h) pixels, "has_alpha": bool,
       "sha256": str, "notes": [str]}

    Raises ImageError for anything that is not a usable PNG, JPEG or WEBP.
    """
    if not data:
        raise ImageError("The image file is empty. Choose a different file.")
    if len(data) > config.IMAGE_MAX_BYTES:
        raise ImageError(f"The image is larger than {config.IMAGE_MAX_BYTES // (1024 * 1024)} MB. "
                         "Save it at a smaller size and try again.")
    notes = []
    try:
        picture = Image.open(io.BytesIO(data))
        if picture.format not in config.IMAGE_FORMATS:
            raise ImageError("This is not a PNG, JPEG or WEBP image (its contents are in another format). "
                             "Export or save it as PNG or JPG first.")
        width, height = picture.size
        if width < 1 or height < 1 or width * height > config.IMAGE_MAX_PIXELS:
            raise ImageError(f"The image is too large to use ({width} x {height} pixels). "
                             f"Keep it under {config.IMAGE_MAX_PIXELS // 1_000_000} megapixels.")
        source_format = picture.format
        if getattr(picture, "n_frames", 1) > 1:
            picture.seek(0)
            notes.append("The file has several frames; only the first one is used.")
        picture.load()                           # decodes now, so a truncated file fails here
        picture = ImageOps.exif_transpose(picture)   # honour a phone's "rotated" flag
        picture = normalize_mode(picture)
    except ImageError:
        raise
    except (OSError, ValueError, SyntaxError, MemoryError, Image.DecompressionBombError, EOFError):
        raise ImageError("This image could not be read. The file may be damaged or cut short; "
                         "try saving it again as PNG or JPG.")
    return {"image": picture, "format": source_format, "size": picture.size, "has_alpha": picture.mode == "RGBA",
            "sha256": hashlib.sha256(data).hexdigest(), "notes": notes}


# ---------------------------------------------------------------------------
# Placement settings
# ---------------------------------------------------------------------------

def new_placement(name="image", after_line=0, size=None, width_pct=60, max_height_pct=100, align="center",
                  side_margin_pt=0, space_above=0, space_below=0, white_background=False):
    """The settings of one image. `after_line` = how many text lines come before it (0 = at the very top)."""
    return clean_placement({"name": name, "after_line": after_line, "size": size or config.IMAGE_DEFAULT_SIZE,
                            "width_pct": width_pct, "max_height_pct": max_height_pct, "align": align,
                            "side_margin_pt": side_margin_pt, "space_above": space_above,
                            "space_below": space_below, "white_background": white_background})


def _number(value, low, high, label):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ImageError(f"{label} must be a number.")
    if math.isnan(number):
        raise ImageError(f"{label} must be a number.")
    return min(max(number, low), high)


def clean_placement(placement):
    """A validated copy with every value inside its allowed range. Unknown names raise ImageError."""
    size = placement.get("size", config.IMAGE_DEFAULT_SIZE)
    if size not in SIZES:
        raise ImageError(f"Unknown image size '{size}'. Choose one of: " + ", ".join(SIZES) + ".")
    align = placement.get("align", "center")
    if align not in ALIGNMENTS:
        raise ImageError(f"Unknown alignment '{align}'. Choose left, center or right.")
    cleaned = dict(placement)
    cleaned.update(
        name=str(placement.get("name") or "image")[:80],
        after_line=int(_number(placement.get("after_line", 0), 0, 10 ** 6, "The image position")),
        size=size, align=align,
        width_pct=round(_number(placement.get("width_pct", 60), 10, 100, "The image width")),
        max_height_pct=round(_number(placement.get("max_height_pct", 100), 10, 100, "The maximum image height")),
        side_margin_pt=round(_number(placement.get("side_margin_pt", 0), 0, config.IMAGE_MAX_SIDE_MARGIN_PT, "The side margin")),
        space_above=int(_number(placement.get("space_above", 0), 0, config.IMAGE_MAX_SPACE_LINES, "The space above")),
        space_below=int(_number(placement.get("space_below", 0), 0, config.IMAGE_MAX_SPACE_LINES, "The space below")),
        white_background=bool(placement.get("white_background", False)))
    return cleaned


def text_area_pt():
    """(width, height) in points between the margins; the biggest an image can be before line fitting."""
    return (config.PAGE_WIDTH - config.MARGIN_LEFT - config.MARGIN_RIGHT,
            config.PAGE_HEIGHT - config.MARGIN_TOP - config.MARGIN_BOTTOM)


def resolve_size(pixel_size, placement, text_width_pt, max_height_pt):
    """Final size on the page, in points.

    The width comes from the preset (a fraction of the space between the margins, minus the image's side
    margins) or from the custom width. The height always follows from the picture's own shape; "maximum height"
    only ever makes the whole picture smaller. Nothing is cropped and nothing is ever stretched.

    Returns {"width_pt", "height_pt", "dpi", "limited": str|None, "warnings": [str]}. `limited` says what held
    the picture back ("the page width" / "the page height") when it is smaller than the settings asked for.
    """
    placement = clean_placement(placement)
    pixel_w, pixel_h = pixel_size
    available = max(10.0, text_width_pt - 2 * placement["side_margin_pt"])
    fraction = (placement["width_pct"] / 100 if placement["size"] == "custom"
                else config.IMAGE_SIZE_PRESETS[placement["size"]])
    width = available * fraction
    height = width * pixel_h / pixel_w
    if placement["max_height_pct"] < 100:
        cap = max_height_pt * placement["max_height_pct"] / 100
        if height > cap:
            height, width = cap, cap * pixel_w / pixel_h
    limited = None
    if height > max_height_pt:
        height, width = max_height_pt, max_height_pt * pixel_w / pixel_h
        limited = "the page height"
    dpi = pixel_w / (width / 72)
    warnings = []
    if dpi < config.IMAGE_MIN_DPI:
        warnings.append(f"'{placement['name']}' has only about {dpi:.0f} dots per inch at this size, so small labels "
                        "may look soft. Use a larger or sharper image, or a smaller size.")
    return {"width_pt": width, "height_pt": height, "dpi": dpi, "limited": limited, "warnings": warnings}


def describe(loaded, placement):
    """What to tell the person about a placement: printed size, ruled lines used, resolution, warnings."""
    text_width, text_height = text_area_pt()
    pad = 2 * config.IMAGE_PAD_PT
    resolved = resolve_size(loaded["size"], placement, text_width, text_height - pad)
    lines = max(1, math.ceil((resolved["height_pt"] + pad) / config.RENDER_LINE_PITCH_PT))
    return {"width_pt": resolved["width_pt"], "height_pt": resolved["height_pt"],
            "width_in": resolved["width_pt"] / 72, "height_in": resolved["height_pt"] / 72,
            "width_mm": resolved["width_pt"] / 72 * 25.4, "height_mm": resolved["height_pt"] / 72 * 25.4,
            "dpi": resolved["dpi"], "lines": lines, "limited": resolved["limited"],
            "warnings": resolved["warnings"], "pixels": loaded["size"], "format": loaded["format"],
            "has_alpha": loaded["has_alpha"]}


# ---------------------------------------------------------------------------
# For the PDF and for previews
# ---------------------------------------------------------------------------

def pdf_image(loaded, width_pt):
    """The picture as it goes into the PDF: unchanged unless it is sharper than IMAGE_MAX_DPI at `width_pt`.

    Reduction uses LANCZOS (Pillow premultiplies alpha first, so transparent edges stay clean).
    """
    image = loaded["image"]
    wanted = math.ceil(width_pt / 72 * config.IMAGE_MAX_DPI)
    if image.width > wanted:
        return image.resize((wanted, max(1, round(image.height * wanted / image.width))), Image.LANCZOS)
    return image


def preview_image(loaded, max_side=900):
    """A picture for the screen: reduced to `max_side` pixels, transparency shown over a light checkerboard."""
    image = loaded["image"].copy()
    if max(image.size) > max_side:
        image.thumbnail((max_side, max_side), Image.LANCZOS)
    if image.mode == "RGBA":
        cell = 12
        board = Image.new("RGB", image.size, (255, 255, 255))
        for top in range(0, image.height, cell):
            for left in range(0, image.width, cell):
                if (top // cell + left // cell) % 2:
                    board.paste((222, 222, 222), (left, top, min(left + cell, image.width), min(top + cell, image.height)))
        board.paste(image, (0, 0), image)
        image = board
    return image


def preview_png(loaded, max_side=900):
    buffer = io.BytesIO()
    preview_image(loaded, max_side).save(buffer, "PNG")
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Command-line markers:  [image: graph.png | size=large | align=left | width=60 | height=50 | margin=10 | above=1 | below=1 | background=white]
# ---------------------------------------------------------------------------

MARKER = re.compile(r"^\s*\[image:\s*(.+?)\s*\]\s*$", re.IGNORECASE)
_OPTION_KEYS = {"size": "size", "align": "align", "width": "width_pct", "height": "max_height_pct",
                "margin": "side_margin_pt", "above": "space_above", "below": "space_below"}


def parse_marker(body):
    """'graph.png | size=large | align=left' -> (path, options dict for new_placement).

    width= (percent of the space between the margins) or height= (percent of the page) without size= means
    size=custom.
    """
    parts = [part.strip() for part in body.split("|")]
    path, options = parts[0], {}
    if not path:
        raise ImageError("An [image: ...] line needs a file name, for example [image: graph.png | size=large].")
    for part in parts[1:]:
        key, _, value = part.partition("=")
        key, value = key.strip().lower(), value.strip()
        if key == "background":
            if value.lower() not in ("white", "paper"):
                raise ImageError("background= must be 'white' or 'paper'.")
            options["white_background"] = value.lower() == "white"
        elif key in _OPTION_KEYS:
            options[_OPTION_KEYS[key]] = value
        else:
            raise ImageError(f"Unknown image option '{key}'. Use size, align, width, height, margin, above, below or background.")
    if ("width_pct" in options or "max_height_pct" in options) and "size" not in options:
        options["size"] = "custom"
    return path, options


def extract_markers(text, base_dir="."):
    """Pull [image: ...] lines out of a notes file.

    Returns (text without those lines, [placement + "data"]). Each placement's `after_line` counts the text
    lines before the marker, so the image lands between the same paragraphs the marker sat between.
    """
    kept, placements = [], []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        match = MARKER.match(line)
        if not match:
            kept.append(line)
            continue
        path, options = parse_marker(match.group(1))
        full = path if os.path.isabs(path) else os.path.join(base_dir, path)
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError:
            raise ImageError(f"The image file '{path}' named in the notes was not found.")
        placement = new_placement(name=os.path.basename(path), after_line=len(kept), **options)
        placement["data"] = data
        placements.append(placement)
    return "\n".join(kept), placements
