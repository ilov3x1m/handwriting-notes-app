"""Tests for writing any text: characters without handwriting, empty table cells, own text, the Mac app's data folder."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PIL import Image
from pptx import Presentation
from pptx.util import Inches
from streamlit.testing.v1 import AppTest

import app_core as core
import app_fixtures as fx
import blocks
import config
import render
import slides

PROJECT = Path(__file__).resolve().parent.parent


class TestPlainCharacters(unittest.TestCase):
    def check(self, cases):
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(slides.clean_text(text), (expected, set()))

    def test_numbers_keep_their_value(self):
        self.check({"1½ cups": "1 1/2 cups", "½ cup": "1/2 cup", "2⅔": "2 2/3",
                    "9.8 m/s²": "9.8 m/s^2", "10⁻³": "10^-3", "x² + y²": "x^2 + y^2", "(a+b)²": "(a+b)^2", "CO₂": "CO2"})

    def test_symbols_and_greek_letters_are_spelled_out(self):
        self.check({"±5 ≈ 6": "+/-5 ~ 6", "5 µm": "5 um", "5 μm": "5 um", "μ = 3": "mu = 3", "Δv/Δt": "Delta v/Delta t",
                    "2πr": "2pi r", "αβ": "alpha beta", "5′": "5'"})

    def test_look_alike_hyphens_and_invisible_characters(self):
        self.check({"non\u2011breaking": "non-breaking", "a\u2010b": "a-b", "zero\u200bwidth": "zerowidth",
                    "soft\u00adhyphen": "softhyphen", "\ufeffstart": "start"})

    def test_letters_with_no_simple_form(self):
        self.check({"straße": "strasse", "Ærø": "AEro", "cœur": "coeur", "Łódź": "Lodz"})

    def test_what_cannot_be_written_is_still_reported(self):
        self.assertEqual(slides.clean_text("snow ☃"), ("snow ?", {"☃"}))
        self.assertEqual(slides.clean_text("λόγος")[0].count("?"), 5)        # a Greek word is not a formula

    def test_line_breaks_and_indents_survive(self):
        text = "Title\n\n   * item é\n"
        self.assertEqual(slides.plain_characters(text)[0], "Title\n\n   * item e\n")


class TestTableRows(unittest.TestCase):
    def notes(self, rows, merge=None):
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        slide.shapes.title.text = "Results"
        table = slide.shapes.add_table(len(rows), len(rows[0]), Inches(1), Inches(2), Inches(6), Inches(2)).table
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
        if merge:
            table.cell(*merge[0]).merge(table.cell(*merge[1]))
        data = io.BytesIO()
        deck.save(data)
        with tempfile.TemporaryDirectory() as folder:
            return core.extract_notes(folder, "t.pptx", data.getvalue())["notes_text"]

    def test_an_empty_cell_does_not_shift_the_values_after_it(self):
        notes = self.notes([["Name", "Mass", "Speed"], ["Cart A", "", "3"], ["Cart B", "2", "4"]])
        self.assertIn("Cart A | - | 3", notes)
        self.assertTrue(blocks.has_tables(notes))

    def test_blank_rows_are_dropped_and_merged_rows_keep_only_their_text(self):
        notes = self.notes([["Name", "Mass"], ["", ""], ["Both", ""]], merge=((2, 0), (2, 1)))
        self.assertNotIn("- | -", notes)
        self.assertNotIn("Both | -", notes)


class TestWriting(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        fx.make_profile(self.root / "glyphs", "demo")
        for patch in (mock.patch.object(config, "BASE_DIR", self.root), mock.patch.object(config, "GLYPHS_DIR", self.root / "glyphs"),
                      mock.patch.object(config, "APP_WORKSPACE_ROOT", self.root / "jobs")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_typed_accents_are_written_as_plain_letters_and_explained(self):
        verdict = core.check_text("café → 5²", "demo")
        self.assertTrue(verdict["ok"])
        self.assertIn("² as ^2, é as e, → as ->", verdict["warnings"][0])
        with mock.patch.object(render, "render_text", wraps=render.render_text) as spy:
            core.generate_pdf(core.new_workspace(), "demo", "café", 1)
        self.assertEqual(spy.call_args.args[0], "cafe")

    def test_plain_text_is_passed_on_exactly_and_without_warnings(self):
        text = "Title\n\n   * a - b (c) 100%\n"
        self.assertEqual(core.writable_text(text), (text, []))

    def test_a_job_folder_that_vanished_is_made_again(self):
        workspace = core.new_workspace()
        shutil.rmtree(workspace)
        self.assertEqual(core.generate_pdf(workspace, "demo", "Hello", 1)["page_count"], 1)

    def test_soft_pen_edges_keep_their_darkness(self):
        item = {"alpha": Image.new("L", (4, 4), 128), "dy": 0, "baseline_row": 0}
        page = {"lines": [{"baseline": 2, "items": [(3, item)]}]}
        self.assertEqual(render.compose_page(page, {"page_size": (20, 20)}).getchannel("A").getpixel((4, 3)), 128)

    def test_a_picture_is_decoded_and_previewed_once(self):
        data = io.BytesIO()
        Image.new("RGB", (30, 20), "red").save(data, "PNG")
        core._decoded.clear()
        with mock.patch.object(core.image_tools, "load_image", wraps=core.image_tools.load_image) as load, \
                mock.patch.object(core.image_tools, "preview_png", wraps=core.image_tools.preview_png) as preview:
            for _ in range(3):
                core.picture_preview(core.check_image_upload("a.png", data.getvalue()))
        self.assertEqual((load.call_count, preview.call_count), (1, 1))


class TestOwnTextScreen(unittest.TestCase):
    def setUp(self):
        TestWriting.setUp(self)
        self.at = AppTest.from_file(str(PROJECT / "app.py"), default_timeout=120).run()

    def press(self, label):
        next(b for b in self.at.button if b.label == label).click()
        self.at.run()
        self.assertEqual(len(self.at.exception), 0, [e.value for e in self.at.exception])

    def test_text_can_be_written_without_a_file(self):
        self.press("Write my own text")
        self.assertEqual(len(self.at.error), 0)                              # an empty page is not an error
        self.at.text_area[0].set_value("Dear diary, hello.").run()
        self.assertEqual(self.at.session_state["result"]["page_count"], 1)
        self.assertEqual(self.at.session_state["result"]["characters"], len("Deardiary,hello."))

    def test_choosing_a_file_never_discards_own_text_without_asking(self):
        self.press("Write my own text")
        self.at.text_area[0].set_value("My own words").run()
        self.at.file_uploader[0].upload("deck.pptx", fx.make_pptx_bytes())
        self.at.run()
        self.assertEqual(self.at.text_area[0].value, "My own words")
        self.press("Replace my text")
        self.assertIn("Main Topic", self.at.text_area[0].value)

    def test_own_text_cannot_replace_a_document_that_was_just_read(self):
        self.at.file_uploader[0].upload("deck.pptx", fx.make_pptx_bytes())
        self.at.run()
        self.assertNotIn("Write my own text", [b.label for b in self.at.button])
        self.assertIn("Main Topic", self.at.text_area[0].value)

    def test_page_buttons_stop_at_both_ends(self):
        self.press("Write my own text")
        self.at.text_area[0].set_value("word\n" * 40).run()
        disabled = {b.label: b.disabled for b in self.at.button}
        self.assertEqual((disabled["Previous page"], disabled["Next page"]), (True, False))


class TestMacAppContents(unittest.TestCase):
    def test_every_program_file_is_copied_into_the_mac_app(self):
        sys.path.insert(0, str(PROJECT / "mac"))
        self.addCleanup(sys.path.remove, str(PROJECT / "mac"))
        import build_app
        needed = {p.name for pattern in ("*.py", "*.css", "*.js") for p in PROJECT.glob(pattern)} - {"preview.py"}      # a developer tool
        self.assertEqual(needed - set(build_app.SOURCES), set())
        for name in build_app.SOURCES:
            self.assertTrue((PROJECT / name).exists(), name)


class TestDataFolder(unittest.TestCase):
    """The Mac app keeps the person's files outside the program (HANDWRITING_DATA_DIR)."""

    def test_personal_files_go_to_the_data_folder_and_program_files_do_not(self):
        with tempfile.TemporaryDirectory() as folder:
            code = "import config, json; print(json.dumps([str(p) for p in (config.GLYPHS_DIR, config.OUTPUT_DIR, config.TEMPLATE_PDF)]))"
            run = subprocess.run([sys.executable, "-c", code], cwd=PROJECT, env={**os.environ, "HANDWRITING_DATA_DIR": folder},
                                 capture_output=True, text=True, check=True)
        glyphs, output, template = json.loads(run.stdout)
        self.assertEqual((glyphs, output), (os.path.join(folder, "glyphs"), os.path.join(folder, "output")))
        self.assertEqual(template, str(PROJECT / "template.pdf"))

    def test_last_profile_is_remembered_only_with_a_data_folder(self):
        self.assertIsNone(config.DATA_DIR)
        self.assertEqual(core.default_profile(["zoe", "amaya"]), "amaya")
        with tempfile.TemporaryDirectory(suffix=" with space") as folder, mock.patch.object(config, "DATA_DIR", Path(folder)):
            core.remember_profile("zoe")
            self.assertEqual(core.default_profile(["amaya", "zoe"]), "zoe")
            self.assertEqual(core.default_profile(["amaya"]), "amaya")       # that profile is gone
            self.assertEqual(core.scrub_paths(f"{folder}/glyphs/zoe/a.png is damaged"), "glyphs/zoe/a.png is damaged")
            core.preferences_path().write_text("not json")
            self.assertEqual(core.default_profile(["amaya", "zoe"]), "amaya")


if __name__ == "__main__":
    unittest.main()
