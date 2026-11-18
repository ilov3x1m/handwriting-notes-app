"""Tests for images.py and for pictures inside the handwritten pages (render.py).

Run from the project root:

    python -m unittest discover -s tests -v

Every picture here is generated: flat colours, a graph with axes and small labels, transparent PNGs, JPEGs with
a rotation flag, and so on. The handwriting is the synthetic solid-block profile from app_fixtures, so where a
line of text sits is exactly predictable and "the picture does not overlap the text" can be checked as geometry.
"""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app_fixtures as fx  # noqa: E402
import config  # noqa: E402
import images  # noqa: E402
import render  # noqa: E402

_tmp = tempfile.TemporaryDirectory()
PROFILE = fx.make_profile(_tmp.name, "sam")
PX = config.EXTRACT_DPI / 72
TEXT_WIDTH = config.PAGE_WIDTH - config.MARGIN_LEFT - config.MARGIN_RIGHT


def encode(image, fmt="PNG", **options):
    buffer = io.BytesIO()
    image.save(buffer, fmt, **options)
    return buffer.getvalue()


def flat(size=(400, 200), color=(30, 120, 200), mode="RGB", fmt="PNG", **options):
    return encode(Image.new(mode, size, color), fmt, **options)


def graph(size=(1600, 1000)):
    """A velocity-time style graph: grid, axes, tick labels in a small font, a red line."""
    image = Image.new("RGB", size, "white")
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(size=max(10, size[0] // 60))
    left, bottom, right, top = size[0] // 10, size[1] * 0.86, size[0] * 0.94, size[1] // 10
    for i in range(11):
        x = left + (right - left) * i / 10
        draw.line([(x, bottom), (x, top)], fill=(205, 205, 205), width=max(1, size[0] // 800))
        draw.text((x, bottom + 8), str(2 * i), fill="black", font=font, anchor="mt")
    for j in range(9):
        y = bottom - (bottom - top) * j / 8
        draw.line([(left, y), (right, y)], fill=(205, 205, 205), width=max(1, size[0] // 800))
        draw.text((left - 8, y), str(5 * j), fill="black", font=font, anchor="rm")
    draw.line([(left, bottom), (left, top)], fill="black", width=max(2, size[0] // 400))
    draw.line([(left, bottom), (right, bottom)], fill="black", width=max(2, size[0] // 400))
    draw.line([(left, bottom), (left + (right - left) * 0.5, top + 40), (right, top + 200)], fill=(200, 30, 30),
              width=max(3, size[0] // 300))
    return image


def placement(data, **options):
    entry = images.new_placement(**options)
    entry["data"] = data
    return entry


def lay_out(text, placements=None, seed=1):
    pages, ctx, warnings, _ = render.render_text(text, PROFILE, seed, placements)
    return pages, ctx, warnings


def make_pdf(text, placements=None, seed=1):
    pages, ctx, warnings, _ = render.render_text(text, PROFILE, seed, placements)
    path = Path(tempfile.mkdtemp(dir=_tmp.name)) / "out.pdf"
    render.write_pdf(pages, ctx, path)
    return path, pages, ctx, warnings


def text_boxes(pages):
    """[(page_number, (left, top, right, bottom))] for every handwritten character, in pixels."""
    boxes = []
    for number, page in enumerate(pages):
        for line in page["lines"]:
            for x_left, item in line["items"]:
                left, top = render.paste_position(x_left, line["baseline"], item)
                boxes.append((number, (left, top, left + item["image"].width, top + item["image"].height)))
    return boxes


def picture_boxes(pages):
    return [(number, (p["x"], p["y"], p["x"] + p["w"], p["y"] + p["h"]), p)
            for number, page in enumerate(pages) for p in page["images"]]


def overlaps(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


SHARP = flat((1400, 700))          # sharp enough at every preset size, so no quality warning is expected

LINES = "\n".join(f"Line {n} of the lab notes." for n in range(1, 9))


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

class TestLoadImage(unittest.TestCase):
    def test_png_jpeg_and_webp_are_accepted_and_recognised_by_content(self):
        for fmt, name in (("PNG", "PNG"), ("JPEG", "JPEG"), ("WEBP", "WEBP")):
            with self.subTest(fmt=fmt):
                loaded = images.load_image(flat(fmt=fmt))
                self.assertEqual(loaded["format"], name)
                self.assertEqual(loaded["size"], (400, 200))
                self.assertFalse(loaded["has_alpha"])

    def test_pixels_are_kept_exactly_for_lossless_formats(self):
        original = graph((800, 500))
        for fmt in ("PNG", "WEBP"):
            with self.subTest(fmt=fmt):
                data = encode(original, fmt, **({"lossless": True} if fmt == "WEBP" else {}))
                self.assertEqual(images.load_image(data)["image"].tobytes(), original.tobytes())

    def test_a_transparent_png_keeps_its_transparency(self):
        image = Image.new("RGBA", (50, 50), (255, 0, 0, 0))
        image.putpixel((10, 10), (0, 0, 0, 255))
        loaded = images.load_image(encode(image))
        self.assertTrue(loaded["has_alpha"])
        self.assertEqual(loaded["image"].mode, "RGBA")
        self.assertEqual(loaded["image"].getpixel((0, 0))[3], 0)
        self.assertEqual(loaded["image"].getpixel((10, 10)), (0, 0, 0, 255))

    def test_a_png_with_no_actual_transparency_becomes_plain_rgb(self):
        loaded = images.load_image(flat(mode="RGBA", color=(1, 2, 3, 255)))
        self.assertEqual(loaded["image"].mode, "RGB")
        self.assertFalse(loaded["has_alpha"])

    def test_palette_png_with_a_transparent_colour_is_transparent(self):
        palette = Image.new("P", (20, 20), 0)
        palette.putpalette([255, 255, 255, 0, 0, 0])
        palette.info["transparency"] = 0
        loaded = images.load_image(encode(palette, transparency=0))
        self.assertTrue(loaded["has_alpha"])
        self.assertEqual(loaded["image"].getpixel((0, 0))[3], 0)

    def test_greyscale_cmyk_and_16_bit_pictures_become_rgb(self):
        sixteen = Image.new("I;16", (10, 10), 65535)
        for name, image in (("L", Image.new("L", (10, 10), 128)), ("CMYK", Image.new("CMYK", (10, 10), (0, 0, 0, 0))),
                            ("1", Image.new("1", (10, 10), 1)), ("I;16", sixteen)):
            with self.subTest(mode=name):
                fmt = "JPEG" if name in ("CMYK",) else "PNG"
                loaded = images.load_image(encode(image, fmt))
                self.assertEqual(loaded["image"].mode, "RGB")
        self.assertEqual(images.load_image(encode(sixteen))["image"].getpixel((0, 0)), (255, 255, 255))

    def test_a_phones_rotation_flag_is_honoured(self):
        photo = Image.new("RGB", (300, 100), (10, 200, 10))
        exif = photo.getexif()
        exif[0x0112] = 6                                  # "rotate 90 degrees": the picture is really 100 x 300
        loaded = images.load_image(encode(photo, "JPEG", exif=exif))
        self.assertEqual(loaded["size"], (100, 300))

    def test_an_animated_picture_uses_its_first_frame_and_says_so(self):
        frames = [Image.new("RGB", (30, 30), c) for c in ((255, 0, 0), (0, 255, 0))]
        buffer = io.BytesIO()
        frames[0].save(buffer, "WEBP", save_all=True, append_images=frames[1:], duration=100, lossless=True)
        loaded = images.load_image(buffer.getvalue())
        self.assertEqual(loaded["image"].getpixel((0, 0)), (255, 0, 0))
        self.assertTrue(any("first" in n for n in loaded["notes"]))

    def test_things_that_are_not_usable_pictures_are_refused_with_a_clear_message(self):
        cases = {
            "empty": (b"", "empty"),
            "text": (b"this is not a picture at all", "could not be read"),
            "gif": (flat(fmt="GIF"), "PNG, JPEG or WEBP"),
            "bmp": (flat(fmt="BMP"), "PNG, JPEG or WEBP"),
            "pdf": (fx.make_pdf_bytes(1), "could not be read"),
            "cut short": (flat((300, 300), fmt="PNG")[:200], "could not be read"),
        }
        for name, (data, fragment) in cases.items():
            with self.subTest(name):
                with self.assertRaises(images.ImageError) as caught:
                    images.load_image(data)
                self.assertIn(fragment, str(caught.exception))

    def test_a_picture_in_one_format_named_as_another_is_judged_by_its_contents(self):
        self.assertEqual(images.load_image(flat(fmt="PNG"))["format"], "PNG")      # a ".jpg" name would not matter

    def test_huge_pictures_are_refused_not_decoded(self):
        with mock.patch.object(config, "IMAGE_MAX_PIXELS", 1000):
            with self.assertRaisesRegex(images.ImageError, "too large"):
                images.load_image(flat((100, 100)))
        with mock.patch.object(config, "IMAGE_MAX_BYTES", 100):
            with self.assertRaisesRegex(images.ImageError, "larger than"):
                images.load_image(flat((100, 100)))

    def test_image_error_is_an_extract_error_so_existing_handlers_catch_it(self):
        self.assertTrue(issubclass(images.ImageError, render.ExtractError))


# ---------------------------------------------------------------------------
# Sizes
# ---------------------------------------------------------------------------

class TestSizing(unittest.TestCase):
    def size(self, pixels=(400, 200), max_height=500, **options):
        return images.resolve_size(pixels, images.new_placement(**options), TEXT_WIDTH, max_height)

    def test_presets_are_fractions_of_the_space_between_the_margins(self):
        for name, fraction in config.IMAGE_SIZE_PRESETS.items():
            with self.subTest(name):
                self.assertAlmostEqual(self.size(size=name)["width_pt"], TEXT_WIDTH * fraction)
        self.assertLess(self.size(size="small")["width_pt"], self.size(size="medium")["width_pt"])
        self.assertLess(self.size(size="medium")["width_pt"], self.size(size="large")["width_pt"])
        self.assertLess(self.size(size="large")["width_pt"], self.size(size="fit")["width_pt"])

    def test_fit_to_page_width_never_passes_the_margins_even_with_side_margins(self):
        self.assertAlmostEqual(self.size(size="fit")["width_pt"], TEXT_WIDTH)
        self.assertAlmostEqual(self.size(size="fit", side_margin_pt=20)["width_pt"], TEXT_WIDTH - 40)

    def test_the_shape_is_always_kept_whatever_the_settings(self):
        for pixels in ((400, 200), (200, 400), (1000, 1000), (3, 900), (900, 3), (1, 1)):
            for options in ({"size": "small"}, {"size": "fit"}, {"size": "custom", "width_pct": 33},
                            {"size": "custom", "width_pct": 90, "max_height_pct": 20}, {"size": "large", "side_margin_pt": 50}):
                with self.subTest(pixels=pixels, **options):
                    result = self.size(pixels, **options)
                    self.assertAlmostEqual(result["width_pt"] / result["height_pt"], pixels[0] / pixels[1], places=9)

    def test_a_custom_width_and_a_largest_height_only_ever_make_it_smaller(self):
        wide = self.size((400, 400), size="custom", width_pct=100)
        capped = self.size((400, 400), size="custom", width_pct=100, max_height_pct=30)
        self.assertAlmostEqual(capped["height_pt"], 500 * 0.30)
        self.assertLess(capped["width_pt"], wide["width_pt"])
        self.assertAlmostEqual(capped["width_pt"], capped["height_pt"])

    def test_a_very_tall_picture_is_scaled_down_to_the_page_height_and_not_cropped(self):
        result = self.size((100, 4000), size="fit", max_height=500)
        self.assertAlmostEqual(result["height_pt"], 500)
        self.assertEqual(result["limited"], "the page height")
        self.assertAlmostEqual(result["width_pt"] / result["height_pt"], 100 / 4000)

    def test_low_resolution_is_reported_but_the_picture_is_not_forced_bigger(self):
        small = self.size((120, 80), size="large")
        self.assertLess(small["dpi"], config.IMAGE_MIN_DPI)
        self.assertTrue(any("dots per inch" in w for w in small["warnings"]))
        sharp = self.size((3000, 2000), size="large")
        self.assertEqual(sharp["warnings"], [])
        self.assertGreater(sharp["dpi"], config.IMAGE_MIN_DPI)

    def test_describe_gives_printed_size_lines_and_resolution(self):
        loaded = images.load_image(flat((1200, 600)))
        info = images.describe(loaded, images.new_placement(size="medium"))
        self.assertAlmostEqual(info["width_in"] * 72, info["width_pt"])
        self.assertAlmostEqual(info["width_mm"], info["width_in"] * 25.4)
        self.assertGreaterEqual(info["lines"], 1)
        self.assertAlmostEqual(info["dpi"], 1200 / (info["width_pt"] / 72))
        self.assertEqual(info["pixels"], (1200, 600))

    def test_settings_are_checked_and_kept_in_range(self):
        for bad in ({"size": "huge"}, {"align": "middle"}, {"width_pct": "wide"}, {"width_pct": float("nan")}):
            with self.subTest(bad):
                with self.assertRaises(images.ImageError):
                    images.new_placement(**bad)
        clamped = images.new_placement(width_pct=500, max_height_pct=-4, side_margin_pt=9999, space_above=99,
                                       space_below=-2, after_line=-5)
        self.assertEqual((clamped["width_pct"], clamped["max_height_pct"]), (100, 10))
        self.assertEqual(clamped["side_margin_pt"], config.IMAGE_MAX_SIDE_MARGIN_PT)
        self.assertEqual((clamped["space_above"], clamped["space_below"], clamped["after_line"]),
                         (config.IMAGE_MAX_SPACE_LINES, 0, 0))


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

class TestLayoutWithImages(unittest.TestCase):
    def test_text_only_documents_are_laid_out_exactly_as_before(self):
        plain, _, _ = lay_out(LINES)
        same, _, _ = lay_out(LINES, [])
        self.assertEqual(len(plain), len(same))
        self.assertEqual([[(x, i["char"]) for x, i in l["items"]] for p in plain for l in p["lines"]],
                         [[(x, i["char"]) for x, i in l["items"]] for p in same for l in p["lines"]])
        self.assertTrue(all(p["images"] == [] for p in plain))

    def test_an_image_between_paragraphs_has_text_above_and_below_it_and_overlaps_nothing(self):
        pages, ctx, warnings = lay_out(LINES, [placement(SHARP, after_line=4, size="medium")])
        (page_no, box, placed), = picture_boxes(pages)
        above = [b for n, b in text_boxes(pages) if n == page_no and b[3] <= box[1] + 1e-6]
        below = [b for n, b in text_boxes(pages) if n == page_no and b[1] >= box[3] - 1e-6]
        self.assertTrue(above and below, "text should sit both above and below the image")
        for _, text_box in text_boxes(pages):
            self.assertFalse(overlaps(text_box, box), (text_box, box))
        self.assertEqual(placed["block"]["placement"]["after_line"], 4)
        self.assertEqual(warnings, [])

    def test_reading_order_follows_after_line(self):
        for after in (0, 1, 4, 8):
            with self.subTest(after=after):
                pages, ctx, _ = lay_out(LINES, [placement(flat((300, 100)), after_line=after, size="small")])
                (page_no, box, _), = picture_boxes(pages)
                tops = sorted({round(line["baseline"]) for p in pages for line in p["lines"]})
                lines_above = sum(1 for p in pages[:page_no + 1] for line in p["lines"]
                                  if p is not pages[page_no] or line["baseline"] < box[1])
                lines_before = sum(1 for p in pages[:page_no] for line in p["lines"]) + \
                    sum(1 for line in pages[page_no]["lines"] if line["baseline"] < box[1])
                self.assertEqual(lines_before, after)

    def test_after_line_beyond_the_text_means_the_very_end(self):
        pages, _, _ = lay_out(LINES, [placement(flat(), after_line=999, size="small")])
        (page_no, box, _), = picture_boxes(pages)
        last = max(line["baseline"] for line in pages[page_no]["lines"])
        self.assertGreater(box[1], last)

    def test_several_images_in_one_document_all_appear_in_order_without_overlap(self):
        spec = [placement(flat((400, 200), (200, 0, 0)), after_line=2, size="small", name="a"),
                placement(flat((200, 400), (0, 200, 0)), after_line=5, size="medium", align="right", name="b"),
                placement(flat((600, 200), (0, 0, 200)), after_line=5, size="large", align="left", name="c")]
        pages, ctx, warnings = lay_out(LINES, spec)
        found = picture_boxes(pages)
        self.assertEqual([p["block"]["placement"]["name"] for _, _, p in found], ["a", "b", "c"])
        self.assertEqual(ctx["images_placed"], 3)
        ordered = [(n, b[1]) for n, b, _ in found]
        self.assertEqual(ordered, sorted(ordered))
        for i, (n1, b1, _) in enumerate(found):
            for n2, b2, _ in found[i + 1:]:
                if n1 == n2:
                    self.assertFalse(overlaps(b1, b2))
            for n, text_box in text_boxes(pages):
                if n == n1:
                    self.assertFalse(overlaps(text_box, b1))

    def test_images_with_the_same_spot_keep_the_order_they_were_given(self):
        spec = [placement(flat((100, 100)), after_line=3, size="small", name=str(i)) for i in range(3)]
        pages, _, _ = lay_out(LINES, spec)
        self.assertEqual([p["block"]["placement"]["name"] for _, _, p in picture_boxes(pages)], ["0", "1", "2"])

    def test_alignment_left_centre_right_and_side_margin(self):
        left_edge, right_edge = [], []
        for align in ("left", "center", "right"):
            pages, ctx, _ = lay_out(LINES, [placement(flat(), after_line=2, size="small", align=align)])
            (_, box, placed), = picture_boxes(pages)
            left_edge.append(box[0])
            right_edge.append(box[2])
            self.assertGreaterEqual(box[0], ctx["left"] - 1e-6)
            self.assertLessEqual(box[2], ctx["right"] + 1e-6)
        self.assertAlmostEqual(left_edge[0], ctx["left"])
        self.assertAlmostEqual(right_edge[2], ctx["right"])
        self.assertAlmostEqual((left_edge[1] + right_edge[1]) / 2, (ctx["left"] + ctx["right"]) / 2)
        pages, ctx, _ = lay_out(LINES, [placement(flat(), after_line=2, size="small", align="left", side_margin_pt=30)])
        self.assertAlmostEqual(picture_boxes(pages)[0][1][0], ctx["left"] + 30 * PX)
        pages, ctx, _ = lay_out(LINES, [placement(flat(), after_line=2, size="small", align="right", side_margin_pt=30)])
        self.assertAlmostEqual(picture_boxes(pages)[0][1][2], ctx["right"] - 30 * PX)

    def test_images_never_pass_the_margins_even_when_fit_to_width_with_a_big_margin(self):
        pages, ctx, _ = lay_out(LINES, [placement(flat((4000, 100)), after_line=1, size="fit", side_margin_pt=60, align="right")])
        _, box, _ = picture_boxes(pages)[0]
        self.assertGreaterEqual(box[0], ctx["left"] - 1e-6)
        self.assertLessEqual(box[2], ctx["right"] + 1e-6)

    def test_blank_lines_above_and_below_push_the_text_away(self):
        def rows(**options):
            pages, ctx, _ = lay_out(LINES, [placement(flat((300, 60)), after_line=3, size="small", **options)])
            (page_no, box, _), = picture_boxes(pages)
            before = max(line["baseline"] for line in pages[page_no]["lines"] if line["baseline"] < box[1])
            after = min(line["baseline"] for line in pages[page_no]["lines"] if line["baseline"] > box[3])
            return box, before, after, ctx["pitch"]
        box0, before0, after0, pitch = rows()
        box1, before1, after1, _ = rows(space_above=1, space_below=2)
        self.assertAlmostEqual(box1[1] - box0[1], pitch)
        self.assertAlmostEqual(after1 - after0, pitch * 3)

    def test_an_image_that_does_not_fit_under_the_text_starts_a_new_page_and_says_so(self):
        text = "\n".join(["A line."] * 11)                  # fills most of page 1
        pages, ctx, warnings = lay_out(text, [placement(flat((400, 400)), after_line=11, size="fit", name="figure.png")])
        (page_no, box, _), = picture_boxes(pages)
        self.assertEqual(page_no, 1)
        self.assertTrue(any("figure.png" in w and "new page" in w for w in warnings), warnings)

    def test_an_image_that_fits_stays_on_the_same_page_as_the_text(self):
        pages, _, warnings = lay_out("A short line.\nAnother.", [placement(SHARP, after_line=1, size="medium")])
        self.assertEqual(len(pages), 1)
        self.assertEqual(warnings, [])

    def test_an_image_taller_than_a_page_is_scaled_to_fit_a_page_and_not_cropped(self):
        pages, ctx, warnings = lay_out("Intro line.", [placement(flat((200, 6000)), after_line=1, size="fit", name="tall.png")])
        (page_no, box, placed), = picture_boxes(pages)
        self.assertAlmostEqual((box[2] - box[0]) / (box[3] - box[1]), 200 / 6000)
        self.assertGreaterEqual(box[1], ctx["content_top"] - 1e-6)
        self.assertLessEqual(box[3], ctx["baselines"][-1] + 1e-6)
        self.assertTrue(any("tall.png" in w and "scaled down" in w for w in warnings), warnings)

    def test_every_image_stays_inside_the_page_and_the_writing_area_across_many_pages(self):
        text = "\n".join(f"Row {n}" for n in range(60))
        spec = [placement(flat((500, 300)), after_line=n, size=size, align=align)
                for n, size, align in ((0, "small", "left"), (7, "large", "center"), (15, "fit", "right"), (30, "medium", "left"),
                                       (45, "large", "right"), (60, "small", "center"))]
        pages, ctx, _ = lay_out(text, spec)
        self.assertGreater(len(pages), 3)
        self.assertEqual(sum(len(p["images"]) for p in pages), 6)
        page_w, page_h = ctx["page_size"]
        for n, box, _ in picture_boxes(pages):
            self.assertGreaterEqual(box[0], ctx["left"] - 1e-6)
            self.assertLessEqual(box[2], ctx["right"] + 1e-6)
            self.assertGreaterEqual(box[1], ctx["content_top"] - 1e-6)
            self.assertLessEqual(box[3], ctx["baselines"][-1] + 1e-6)
            self.assertTrue(0 <= box[0] and box[2] <= page_w and 0 <= box[1] and box[3] <= page_h)
        for n, text_box in text_boxes(pages):
            for m, box, _ in picture_boxes(pages):
                if n == m:
                    self.assertFalse(overlaps(text_box, box))

    def test_an_image_exactly_as_tall_as_the_room_left_fits_without_a_new_page(self):
        pages, ctx, _ = lay_out("One line.", [placement(flat((100, 100)), after_line=1, size="custom", width_pct=10)])
        free = images.text_area_pt()[1]
        top, bottom = render.image_band(ctx, 1, len(ctx["baselines"]) - 1)
        room_pt = (bottom - top) / PX - 2 * config.IMAGE_PAD_PT
        height_pct = room_pt / free * 100
        spec = placement(flat((100, 100)), after_line=1, size="custom", width_pct=100, max_height_pct=height_pct)
        pages, _, warnings = lay_out("One line.", [spec])
        self.assertEqual(len(pages), 1, warnings)

    def test_a_document_that_is_only_an_image_after_one_line_of_text_works(self):
        pages, _, _ = lay_out("x", [placement(flat(), after_line=1, size="fit")])
        self.assertEqual(len(pages), 1)
        self.assertEqual(len(pages[0]["images"]), 1)

    def test_the_image_top_clears_the_descenders_of_the_line_above(self):
        pages, ctx, _ = lay_out("gypsy jqp\ngypsy", [placement(flat((300, 60)), after_line=1, size="small")])
        _, box, _ = picture_boxes(pages)[0]
        for n, text_box in text_boxes(pages):
            if text_box[1] < box[1]:
                self.assertLessEqual(text_box[3], box[1] + 1e-6)


    # --- the line that introduces a picture stays with it ---------------------------------------------------------

    FILLER = "\n".join(["A line."] * 11)             # fills 11 of the 14 ruled lines on a page

    def chars(self, pages):
        return "".join(item["char"] for page in pages for line in page["lines"] for _, item in line["items"])

    def test_the_short_line_above_a_picture_moves_to_the_next_page_with_it(self):
        text = self.FILLER + "\nFigure 1 shows the graph:"
        pages, ctx, warnings = lay_out(text, [placement(SHARP, after_line=12, size="fit")])
        (page_no, box, _), = picture_boxes(pages)
        self.assertEqual(page_no, 1)
        first_line = pages[1]["lines"][0]
        self.assertEqual("".join(i["char"] for _, i in first_line["items"]), "Figure1showsthegraph:")
        self.assertEqual(first_line["baseline"], ctx["baselines"][0])               # the caption heads the new page
        self.assertLess(first_line["baseline"], box[1])                              # and the picture sits under it
        self.assertNotIn("Figure", "".join(i["char"] for l in pages[0]["lines"] for _, i in l["items"]))
        self.assertTrue(any("together with the line that introduces it" in w for w in warnings), warnings)
        self.assertEqual(self.chars(pages), "".join(self.chars(lay_out(text)[0])))   # nothing lost, nothing reordered

    def test_the_moved_line_keeps_its_own_handwriting(self):
        text = self.FILLER + "\nFigure 1 shows the graph:"
        before, _, _ = lay_out(text)
        after, _, _ = lay_out(text, [placement(SHARP, after_line=12, size="fit")])
        moved = after[1]["lines"][0]
        original = before[1]["lines"][0] if len(before) > 1 else before[0]["lines"][11]
        self.assertEqual([(x, id(i["image"].tobytes()) and i["image"].tobytes()) for x, i in moved["items"]],
                         [(x, i["image"].tobytes()) for x, i in original["items"]])

    def test_a_long_paragraph_above_the_picture_is_not_dragged_along(self):
        long_lead = " ".join(["words"] * 40)                                   # wraps onto many lines
        text = "A line.\n" * 3 + long_lead
        pages, _, warnings = lay_out(text, [placement(SHARP, after_line=4, size="fit")])
        (page_no, _, _), = picture_boxes(pages)
        self.assertEqual(page_no, 1)
        self.assertTrue(any("words" in "".join(i["char"] for _, i in l["items"]) for l in pages[0]["lines"]))
        self.assertFalse(any("together with" in w for w in warnings), warnings)

    def test_a_blank_line_between_the_text_and_the_picture_keeps_them_apart(self):
        text = self.FILLER + "\nFigure 1 shows the graph:\n"
        pages, _, warnings = lay_out(text, [placement(SHARP, after_line=13, size="fit")])
        self.assertTrue(any("Figure" in "".join(i["char"] for _, i in l["items"]) for l in pages[0]["lines"]))
        self.assertFalse(any("together with" in w for w in warnings), warnings)

    def test_the_line_is_left_where_it_is_when_it_and_the_picture_cannot_share_a_page(self):
        text = self.FILLER + "\nFigure 1 shows the graph:"
        tall = placement(flat((300, 4000)), after_line=12, size="fit")           # fills a whole page by itself
        pages, _, warnings = lay_out(text, [tall])
        self.assertTrue(any("Figure" in "".join(i["char"] for _, i in l["items"]) for l in pages[0]["lines"]))
        self.assertEqual(picture_boxes(pages)[0][0], 1)
        self.assertFalse(any("together with" in w for w in warnings), warnings)

    def test_a_page_is_never_emptied_by_taking_its_only_line(self):
        pages, _, _ = lay_out("Figure 1:", [placement(flat((300, 4000)), after_line=1, size="fit")])
        self.assertEqual(len(pages[0]["lines"]), 1)                              # still where it was written

    def test_a_picture_that_fits_leaves_the_line_above_it_alone(self):
        pages, _, warnings = lay_out("Figure 1 shows the graph:", [placement(SHARP, after_line=1, size="medium")])
        self.assertEqual(len(pages), 1)
        self.assertEqual(warnings, [])

    def test_moving_the_line_never_creates_an_overlap_and_the_pdf_still_renders(self):
        text = self.FILLER + "\nFigure 1 shows the graph:\nThe line rises, then falls."
        path, pages, ctx, _ = make_pdf(text, [placement(SHARP, after_line=12, size="large")])
        for n, text_box in text_boxes(pages):
            for m, box, _ in picture_boxes(pages):
                if n == m:
                    self.assertFalse(overlaps(text_box, box))
        with pymupdf.open(path) as document:
            self.assertEqual(document.page_count, len(pages))

# ---------------------------------------------------------------------------
# The PDF
# ---------------------------------------------------------------------------

def page_images(document, page_number=0):
    page = document[page_number]
    return page, page.get_image_info(xrefs=True)


class TestPdfWithImages(unittest.TestCase):
    def test_the_handwriting_layer_and_each_picture_are_separate_images_so_pages_are_not_rasterised(self):
        path, pages, ctx, _ = make_pdf("Text only.")
        with pymupdf.open(path) as document:
            self.assertEqual(len(page_images(document)[1]), 1)                 # just the handwriting layer
        path, pages, ctx, _ = make_pdf(LINES, [placement(flat(), after_line=3, size="medium")])
        with pymupdf.open(path) as document:
            page, info = page_images(document)
            self.assertEqual(len(info), 2)                                     # handwriting layer + the picture
            self.assertGreater(len(page.get_drawings()), 8)                    # ruled lines are still vector drawings

    def test_the_picture_lands_where_layout_put_it_with_its_own_shape(self):
        path, pages, ctx, _ = make_pdf(LINES, [placement(flat((800, 300)), after_line=3, size="large", align="right")])
        (_, box, placed), = picture_boxes(pages)
        with pymupdf.open(path) as document:
            page, info = page_images(document)
            rect = next(pymupdf.Rect(i["bbox"]) for i in info if i["width"] == 800)
        self.assertAlmostEqual(rect.x0, box[0] / PX, places=1)
        self.assertAlmostEqual(rect.x1, box[2] / PX, places=1)
        self.assertAlmostEqual(rect.y0, box[1] / PX, places=1)
        self.assertAlmostEqual(rect.y1, box[3] / PX, places=1)
        self.assertAlmostEqual(rect.width / rect.height, 800 / 300, places=2)

    def test_a_sharp_graph_is_embedded_with_every_pixel_intact(self):
        original = graph((1200, 800))
        path, _, _, _ = make_pdf(LINES, [placement(encode(original), after_line=2, size="large")])
        with pymupdf.open(path) as document:
            page, info = page_images(document)
            xref = next(i["xref"] for i in info if i["width"] == 1200)
            embedded = Image.open(io.BytesIO(document.extract_image(xref)["image"])).convert("RGB")
        self.assertEqual(embedded.size, original.size)
        self.assertEqual(embedded.tobytes(), original.tobytes())

    def test_a_jpeg_is_not_recompressed_into_something_worse(self):
        photo = graph((900, 600))
        data = encode(photo, "JPEG", quality=95)
        source = Image.open(io.BytesIO(data)).convert("RGB")
        path, _, _, _ = make_pdf(LINES, [placement(data, after_line=2, size="large")])
        with pymupdf.open(path) as document:
            page, info = page_images(document)
            xref = next(i["xref"] for i in info if i["width"] == 900)
            embedded = Image.open(io.BytesIO(document.extract_image(xref)["image"])).convert("RGB")
        self.assertEqual(embedded.tobytes(), source.tobytes())

    def test_graph_labels_stay_readable_in_the_rendered_page(self):
        """The printed page, rendered at 300 dpi, still matches the original graph closely (no soft or lost labels)."""
        original = graph((1500, 1000))
        path, pages, ctx, _ = make_pdf(LINES, [placement(encode(original), after_line=2, size="fit")])
        (_, box, _), = picture_boxes(pages)
        with pymupdf.open(path) as document:
            pixmap = document[0].get_pixmap(matrix=pymupdf.Matrix(300 / 72, 300 / 72))
        scale = 300 / 72 / PX
        crop = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples).crop(
            (round(box[0] * scale), round(box[1] * scale), round(box[2] * scale), round(box[3] * scale)))
        reference = original.resize(crop.size, Image.LANCZOS)
        difference = np.abs(np.asarray(crop, dtype=int) - np.asarray(reference, dtype=int)).mean()
        self.assertLess(difference, 6.0)                                        # mean error per channel, out of 255
        self.assertGreaterEqual(images.describe(images.load_image(encode(original)), images.new_placement(size="fit"))["dpi"],
                                config.IMAGE_MIN_DPI)

    def test_a_picture_far_sharper_than_needed_is_reduced_a_picture_that_is_not_is_left_alone(self):
        layer = round(config.PAGE_WIDTH * PX)                                  # the page's handwriting layer is also an image
        path, pages, ctx, _ = make_pdf(LINES, [placement(flat((6000, 3000)), after_line=2, size="small")])
        (_, box, _), = picture_boxes(pages)
        wanted = -(-((box[2] - box[0]) / PX) // 1) / 72 * config.IMAGE_MAX_DPI
        with pymupdf.open(path) as document:
            width = next(i["width"] for i in page_images(document)[1] if i["width"] != layer)
        self.assertLess(width, 6000)
        self.assertLessEqual(abs(width - wanted), 2 + wanted * 0.02)           # reduced to about 300 dpi, no further
        path, _, _, _ = make_pdf(LINES, [placement(flat((300, 150)), after_line=2, size="small")])
        with pymupdf.open(path) as document:
            self.assertIn(300, [i["width"] for i in page_images(document)[1]])  # unchanged: it is not sharper than needed

    def test_a_transparent_png_stays_transparent_in_the_pdf(self):
        image = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
        ImageDraw.Draw(image).rectangle((50, 50, 250, 150), outline=(200, 0, 0, 255), width=6)
        path, pages, ctx, _ = make_pdf(LINES, [placement(encode(image), after_line=2, size="large")])
        with pymupdf.open(path) as document:
            page, info = page_images(document)
            record = next(i for i in info if i["width"] == 300)
            self.assertGreater(document.extract_image(record["xref"])["smask"], 0)      # alpha kept as a soft mask
            (_, box, _), = picture_boxes(pages)
            scale = 144 / 72 / PX
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2))
        cx, cy = round((box[0] + box[2]) / 2 * scale), round((box[1] + box[3]) / 2 * scale)
        centre = pixmap.pixel(cx, cy)
        self.assertGreaterEqual(min(centre[:3]), 245)                  # the transparent middle shows the pale paper
        left = pixmap.pixel(round((box[0] + (box[2] - box[0]) * 50 / 300) * scale) + 1, cy)
        self.assertGreater(left[0], left[1] + 100)                     # the red outline is there

    def test_white_background_covers_the_paper_and_the_default_does_not(self):
        image = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
        for white in (False, True):
            path, pages, ctx, _ = make_pdf(LINES, [placement(encode(image), after_line=2, size="large", white_background=white)])
            with pymupdf.open(path) as document:
                (_, box, _), = picture_boxes(pages)
                pixmap = document[0].get_pixmap(matrix=pymupdf.Matrix(2, 2))
            scale = 2 / PX
            pixel = pixmap.pixel(round((box[0] + box[2]) / 2 * scale), round((box[1] + box[3]) / 2 * scale))
            if white:
                self.assertEqual(pixel[:3], (255, 255, 255))
            else:
                self.assertLess(max(pixel[:3]), 255)                  # the paper (0.99 grey) shows through

    def test_the_same_seed_gives_the_same_pdf_bytes_with_pictures(self):
        spec = [placement(encode(graph((600, 400))), after_line=2, size="large")]
        a, b = make_pdf(LINES, spec)[0].read_bytes(), make_pdf(LINES, spec)[0].read_bytes()
        self.assertEqual(a, b)

    def test_multi_page_documents_keep_every_page_the_right_size_with_pictures_on_several_pages(self):
        text = "\n".join(f"Line {n}" for n in range(45))
        spec = [placement(flat((400, 300)), after_line=n, size="medium") for n in (3, 20, 40)]
        path, pages, ctx, _ = make_pdf(text, spec)
        with pymupdf.open(path) as document:
            self.assertEqual(document.page_count, len(pages))
            self.assertGreater(document.page_count, 2)
            self.assertEqual({(round(p.rect.width), round(p.rect.height)) for p in document},
                             {(round(config.PAGE_WIDTH), round(config.PAGE_HEIGHT))})
            self.assertEqual(sum(len(page_images(document, n)[1]) - 1 for n in range(document.page_count)), 3)


# ---------------------------------------------------------------------------
# Command line: [image: ...] lines
# ---------------------------------------------------------------------------

class TestMarkers(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir=_tmp.name))
        (self.folder / "graph one.png").write_bytes(flat((800, 400)))
        (self.folder / "fig.jpg").write_bytes(flat((600, 300), fmt="JPEG"))

    def test_markers_become_placements_at_the_right_spot_and_leave_the_text_clean(self):
        text = "First.\nSecond.\n[image: graph one.png | size=large | align=left | below=1]\nThird.\n[image: fig.jpg]"
        clean, found = images.extract_markers(text, self.folder)
        self.assertEqual(clean, "First.\nSecond.\nThird.")
        self.assertEqual([(p["after_line"], p["name"]) for p in found], [(2, "graph one.png"), (3, "fig.jpg")])
        self.assertEqual((found[0]["size"], found[0]["align"], found[0]["space_below"]), ("large", "left", 1))
        self.assertEqual(found[1]["size"], config.IMAGE_DEFAULT_SIZE)

    def test_width_or_height_options_mean_a_custom_size(self):
        _, found = images.extract_markers("[image: fig.jpg | width=40 | height=50 | margin=10 | background=white]", self.folder)
        self.assertEqual((found[0]["size"], found[0]["width_pct"], found[0]["max_height_pct"]), ("custom", 40, 50))
        self.assertTrue(found[0]["white_background"])

    def test_bad_markers_say_what_is_wrong(self):
        for text, fragment in (("[image: nope.png]", "not found"), ("[image: fig.jpg | colour=red]", "Unknown image option"),
                               ("[image: fig.jpg | size=giant]", "Unknown image size"), ("[image: fig.jpg | background=blue]", "background"),
                               ("[image: ]", "needs a file name")):
            with self.subTest(text):
                with self.assertRaisesRegex(images.ImageError, fragment):
                    images.extract_markers(text, self.folder)

    def test_a_line_that_merely_mentions_an_image_is_ordinary_text(self):
        clean, found = images.extract_markers("See [image: not a marker] in the middle", self.folder)
        self.assertEqual((clean, found), ("See [image: not a marker] in the middle", []))

    def test_the_command_line_renders_a_notes_file_with_a_marker(self):
        notes = self.folder / "lab.txt"
        notes.write_text("Lab report\nThe graph is below.\n[image: graph one.png | size=large]\nThat is all.\n")
        output = self.folder / "lab.pdf"
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(config, "GLYPHS_DIR", PROFILE.parent), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = render.main(["--input", str(notes), "--user", "sam", "--output", str(output), "--seed", "3"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("1 image(s)", out.getvalue())
        with pymupdf.open(output) as document:
            self.assertEqual(len(page_images(document)[1]), 2)

    def test_a_missing_picture_is_an_error_message_not_a_crash(self):
        notes = self.folder / "bad.txt"
        notes.write_text("Hello\n[image: missing.png]\n")
        err = io.StringIO()
        with mock.patch.object(config, "GLYPHS_DIR", PROFILE.parent), contextlib.redirect_stderr(err):
            code = render.main(["--input", str(notes), "--user", "sam", "--output", str(self.folder / "o.pdf")])
        self.assertEqual(code, 1)
        self.assertIn("missing.png", err.getvalue())

    def test_a_text_file_without_markers_renders_exactly_as_before(self):
        notes = self.folder / "plain.txt"
        notes.write_text("Just words.\nAnd more words.\n")
        first, second = self.folder / "a.pdf", self.folder / "b.pdf"
        with mock.patch.object(config, "GLYPHS_DIR", PROFILE.parent), contextlib.redirect_stdout(io.StringIO()):
            render.main(["--input", str(notes), "--user", "sam", "--output", str(first), "--seed", "4"])
        pages, ctx, _, _ = render.render_text(notes.read_text(), PROFILE, 4)
        render.write_pdf(pages, ctx, second)
        self.assertEqual(first.read_bytes(), second.read_bytes())


if __name__ == "__main__":
    unittest.main()
