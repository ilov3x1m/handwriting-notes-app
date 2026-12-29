"""Tests for Stealth, the little jet: its drawings (mascot/*.svg), the icon made from them, and its moods in the app."""

import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from unittest import mock

from PIL import Image, ImageChops, ImageStat

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_app_ui import PROFILE, AppCase, button  # noqa: E402
import app_core as core  # noqa: E402
import config  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent


def moods(at):
    """The moods of every Stealth on the screen, from top to bottom."""
    found = [re.search(r'class="mascot mascot-(\w+)" aria-hidden="true"', element.proto.body) for element in at.get("html")]
    return [match[1] for match in found if match]


class TestDrawings(unittest.TestCase):
    def test_every_drawing_is_a_plain_picture_of_the_same_size(self):
        for name in ("rest", "blink", "writing", "happy", "oops", "scribble", "icon"):
            root = ElementTree.parse(PROJECT / f"mascot/{name}.svg").getroot()
            self.assertEqual(root.get("viewBox"), "0 0 200 200" if name == "icon" else "0 0 25 25", name)
            shapes = {element.tag.split("}")[1] for element in root.iter() if isinstance(element.tag, str)}
            self.assertLessEqual(shapes, {"svg", "g", "path", "rect", "circle", "ellipse"}, name)

    def test_the_drawings_are_up_to_date_with_the_script_that_makes_them(self):
        sys.path.insert(0, str(PROJECT / "mascot"))
        self.addCleanup(sys.path.remove, str(PROJECT / "mascot"))
        import stealth
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(stealth, "HERE", Path(folder)):
            stealth.draw_all()
            made = {file.name: file.read_text(encoding="utf-8") for file in Path(folder).iterdir()}
        self.assertEqual(made, {file.name: file.read_text(encoding="utf-8") for file in (PROJECT / "mascot").glob("*.svg")},
                         "run: python mascot/stealth.py")

    def test_the_app_looks_the_same_on_a_computer_in_dark_mode(self):
        for name in ("style.css", "web/index.html"):
            self.assertNotIn("prefers-color-scheme", (PROJECT / name).read_text(encoding="utf-8"), name)
        self.assertNotIn("[theme.", (PROJECT / ".streamlit/config.toml").read_text(encoding="utf-8"))

    def test_the_icon_is_up_to_date_with_its_drawing(self):
        sys.path.insert(0, str(PROJECT / "mac"))
        self.addCleanup(sys.path.remove, str(PROJECT / "mac"))
        import make_icon
        with Image.open(PROJECT / "icon.png") as saved:
            difference = ImageChops.difference(saved.convert("RGBA"), make_icon.draw(make_icon.PNG_SIZE))
        self.assertLess(max(ImageStat.Stat(difference).mean), 1, "run: python mac/make_icon.py icon.png")

    def test_the_mac_app_does_not_wait_for_macos_to_draw_its_icon(self):
        """Asking macOS for the icon while starting stopped the app for minutes on a new Mac with an Intel chip."""
        code = [line.split("//")[0] for line in (PROJECT / "mac/HandwrittenNotes.swift").read_text(encoding="utf-8").splitlines()]
        self.assertFalse([line for line in code if "applicationIconImage" in line or ".icon(forFile" in line])

    def test_every_version_of_the_app_gets_the_drawings(self):
        sys.path.insert(0, str(PROJECT / "desktop"))
        self.addCleanup(sys.path.remove, str(PROJECT / "desktop"))
        import program_files
        self.assertIn("mascot", program_files.PROGRAM_FILES)

    def test_the_engraving_and_its_painting_cover_each_other(self):
        with Image.open(PROJECT / "mascot/scene.webp") as painting, Image.open(PROJECT / "mascot/scene_ink.webp") as lines:
            self.assertEqual(painting.size, lines.size)
            ink = lines.convert("RGBA").getchannel("A")
        share = ImageStat.Stat(ink).mean[0] / 255
        self.assertTrue(.1 < share < .6, f"{share:.0%} of the picture is ink")
        self.assertLess(sum((PROJECT / f"mascot/{name}.webp").stat().st_size for name in ("scene", "scene_ink")), 400_000)

    def test_streamlit_accepts_the_style_sheet(self):
        """Streamlit throws a whole style sheet away when it has something like a tag in it, even in a comment."""
        self.assertIsNone(re.search(r"<[\w/!]", (PROJECT / "style.css").read_text(encoding="utf-8")))

    def test_no_mask_stays_on_the_big_pictures(self):
        """A mask over the engraving or a page made everything on top of it slow; it may only be there while it moves."""
        for line in (PROJECT / "style.css").read_text(encoding="utf-8").splitlines():
            if "mask" in line and ("scene-ink" in line or "leaf_" in line):
                self.fail(line)

    def test_nothing_moves_for_ever(self):
        self.assertNotIn("infinite", (PROJECT / "style.css").read_text(encoding="utf-8"))


class TestStealthInTheApp(AppCase):
    def write(self, at, text):
        at.text_area[0].set_value(text)
        return at.run()

    def test_the_engraving_is_on_the_start_screen_and_stealth_worries_about_a_broken_file(self):
        at = self.start()
        self.assertEqual(sum('class="scene" aria-hidden="true"' in element.proto.body for element in at.get("html")), 1)
        self.assertEqual(moods(at), [])
        self.assertEqual(moods(self.upload(at, "broken.pdf", b"not a pdf")), ["oops"])

    def test_everything_to_look_at_has_its_place_and_no_script_follows_the_mouse(self):
        at = self.start()
        page = "".join(element.proto.body for element in at.get("html"))
        style = (PROJECT / "style.css").read_text(encoding="utf-8")
        names = re.findall(r'class="sight ([\w-]+)"', page)
        self.assertEqual((sorted(names), names[-1]), (["cookie", "jet", "paper-left", "paper-right", "papers", "trail"], "jet"))
        for name in names[1:]:                                               # the first one has the ordinary place
            self.assertRegex(style, rf"\.sight\.{name} {{ --x: [\d.]+; --y: [\d.]+; --w: [\d.]+; --h: [\d.]+; }}")
        self.assertNotRegex(page + (PROJECT / "live_text.js").read_text(encoding="utf-8"), "pointermove|mousemove")

    def test_stealth_finishes_its_line_once_and_then_rests(self):
        at = self.start()
        button(at, "Write my own text").click().run()
        self.assertEqual(moods(at), ["rest", "rest"])                        # on the bar (hidden by style.css) and on the empty page
        self.assertEqual(moods(self.write(at, "Hello there")), ["done"])
        self.assertEqual(moods(at.run()), ["rest"])                          # nothing was written this time

    def test_there_is_one_mark_for_every_page(self):
        def marks():
            return [element.proto.body for element in at.get("html") if 'class="ticks"' in element.proto.body]
        at = self.start()
        button(at, "Write my own text").click().run()
        self.write(at, "Hello there")
        self.assertEqual(marks(), [])                                        # nothing to turn
        self.write(at, "Hello there\n" * 40)
        pages = at.number_input(key="preview_page").max
        self.assertEqual((marks()[0].count("<i"), marks()[0].index("class=here") < marks()[0].index("<i></i>")), (pages, True))
        with mock.patch.object(config, "APP_MAX_TICKS", pages - 1):
            self.assertEqual((at.run(), marks())[1], [])                     # too many to show

    def test_stealth_worries_when_the_pages_cannot_be_written(self):
        at = self.start()
        button(at, "Write my own text").click().run()
        self.write(at, "Hello there")
        with mock.patch.object(core, "generate_pdf", side_effect=RuntimeError("no ink")):
            self.assertEqual(moods(self.write(at, "Hello again")), ["oops"])
        button(at, "Try again").click().run()
        self.assertEqual(moods(at), ["done"])

    def test_stealth_is_happy_about_new_handwriting(self):
        at = self.start()
        at.radio(key="page").set_value(PROFILE).run()
        self.assertEqual(moods(at), [])
        at.session_state["created"] = {"name": "sam", "samples": 225, "expected": 225, "warnings": [],
                                       "style": {"word_spacing": {}, "letter_spacing": {}}}
        self.assertEqual(moods(at.run()), ["happy"])


if __name__ == "__main__":
    unittest.main()
