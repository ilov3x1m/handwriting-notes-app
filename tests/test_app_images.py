"""Tests for adding images in the app: the logic in app_core.py and the 'Add images' panel in app.py.

The panel is exercised with Streamlit's AppTest (no browser), the same way as test_app_ui.py. Pictures are
generated, never read from the person's files.
"""

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pymupdf
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app_core as core  # noqa: E402
import app_fixtures as fx  # noqa: E402
import config  # noqa: E402
import images as image_tools  # noqa: E402
from test_app_ui import AppCase, button, texts  # noqa: E402,F401  (AppCase builds a temporary project with profile 'sam')

NOTES, PROFILE = "Notes", "Handwriting"
TEXT = "\n".join(f"Line {n} of my lab notes." for n in range(1, 7))


def png(size=(1200, 600), color=(30, 120, 200), mode="RGB"):
    buffer = io.BytesIO()
    Image.new(mode, size, color).save(buffer, "PNG")
    return buffer.getvalue()


def graph_png():
    image = Image.new("RGB", (1500, 900), "white")
    draw = ImageDraw.Draw(image)
    draw.line([(100, 800), (100, 80), (1400, 800)], fill="black", width=5)
    draw.line([(100, 800), (700, 200), (1400, 300)], fill=(200, 30, 30), width=6)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Logic (no browser)
# ---------------------------------------------------------------------------

class TestImageLogic(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        glyphs = self.root / "glyphs"
        fx.make_profile(glyphs, "demo")
        for patch in (mock.patch.object(config, "GLYPHS_DIR", glyphs), mock.patch.object(config, "BASE_DIR", self.root),
                      mock.patch.object(config, "APP_WORKSPACE_ROOT", self.root / "jobs")):
            patch.start()
            self.addCleanup(patch.stop)
        self.workspace = core.new_workspace()

    def entry(self, entry_id=1, data=None, after=2, **settings):
        return core.make_image_entry(entry_id, "graph.png", data or graph_png(), after, **settings)

    def test_an_entry_carries_its_settings_name_bytes_and_checksum(self):
        entry = self.entry(after=3, size="large", align="right")
        self.assertEqual((entry["id"], entry["name"], entry["after_line"], entry["size"], entry["align"]),
                         (1, "graph.png", 3, "large", "right"))
        self.assertEqual(len(entry["sha256"]), 64)
        self.assertTrue(entry["data"].startswith(b"\x89PNG"))

    def test_bad_uploads_are_refused_with_a_message_a_person_can_act_on(self):
        for name, data, fragment in (("a.png", b"", "empty"), ("a.png", b"just words", "could not be read"),
                                     ("a.gif", png(), "not supported"), ("a.pdf", fx.make_pdf_bytes(1), "not supported"),
                                     ("", png(), "Choose a picture")):
            with self.subTest(name=name, fragment=fragment):
                with self.assertRaises(core.UploadError) as caught:
                    core.make_image_entry(1, name, data, 0)
                self.assertIn(fragment, caught.exception.message)

    def test_a_non_picture_renamed_to_png_is_still_refused(self):
        with self.assertRaisesRegex(core.UploadError, "could not be read"):
            core.check_image_upload("totally_real.png", fx.make_pdf_bytes(1))

    def test_replacing_a_picture_keeps_the_settings_and_changes_the_bytes_and_name(self):
        entry = self.entry(size="small", align="left", side_margin_pt=10)
        other = png((800, 800), (9, 9, 9))
        replaced = core.replace_image_data(entry, "Other Picture.png", other)
        self.assertEqual((replaced["size"], replaced["align"], replaced["side_margin_pt"], replaced["after_line"]),
                         ("small", "left", 10, 2))
        self.assertEqual((replaced["name"], replaced["data"]), ("Other Picture.png", other))
        self.assertNotEqual(replaced["sha256"], entry["sha256"])

    def test_the_total_size_of_all_pictures_is_limited(self):
        with mock.patch.object(config, "APP_MAX_IMAGES_TOTAL_MB", 1):
            first = self.entry(1, data=png((500, 500)))
            core.check_image_budget([first], 100)                                    # plenty of room
            with self.assertRaisesRegex(core.UploadError, "together"):
                core.check_image_budget([first], 2 * 1024 * 1024)
            core.check_image_budget([first], 900 * 1024, replacing=first)           # replacing frees the old one's share

    def test_the_report_gives_printed_size_lines_and_resolution(self):
        info = core.image_report(self.entry(size="large"))
        self.assertAlmostEqual(info["width_pt"], image_tools.text_area_pt()[0] * 0.75)
        self.assertGreaterEqual(info["lines"], 1)
        self.assertEqual(info["pixels"], (1500, 900))
        self.assertEqual(info["format"], "PNG")

    def test_a_small_picture_is_flagged_as_low_resolution(self):
        self.assertTrue(core.image_report(self.entry(data=png((150, 100)), size="large"))["warnings"])

    def test_choices_list_the_top_and_each_line_with_a_snippet(self):
        choices = core.anchor_choices("First line\n\n   Third   line has a very long tail that goes on and on past the limit")
        self.assertEqual([n for n, _ in choices], [0, 1, 2, 3])
        self.assertEqual(choices[0][1], "At the very top")
        self.assertEqual(choices[1][1], "After line 1: First line")
        self.assertEqual(choices[2][1], "After line 2 (blank)")
        self.assertTrue(choices[3][1].endswith("…"))
        self.assertLess(len(choices[3][1]), 70)

    def test_images_beyond_a_shortened_text_move_to_the_end(self):
        entries = [self.entry(1, after=9), self.entry(2, after=2)]
        self.assertEqual(core.clamp_anchors(entries, "a\nb\nc"), 1)
        self.assertEqual([e["after_line"] for e in entries], [3, 2])
        self.assertEqual(core.clamp_anchors(entries, "a\nb\nc"), 0)

    def test_the_fingerprint_is_unchanged_without_pictures_and_changes_with_any_picture_detail(self):
        self.assertEqual(core.document_fingerprint(TEXT), core.text_fingerprint(TEXT))
        self.assertEqual(core.document_fingerprint(TEXT, []), core.text_fingerprint(TEXT))
        base = self.entry()
        seen = {core.document_fingerprint(TEXT, [base])}
        for change in ({"size": "large"}, {"align": "left"}, {"after_line": 4}, {"side_margin_pt": 20}, {"space_below": 1},
                       {"white_background": True}, {"max_height_pct": 50}):
            with self.subTest(change):
                seen.add(core.document_fingerprint(TEXT, [dict(base, **change)]))
        seen.add(core.document_fingerprint(TEXT, [core.replace_image_data(base, "x.png", png())]))
        seen.add(core.document_fingerprint(TEXT, [base, dict(base, id=2)]))
        self.assertEqual(len(seen), 10)
        self.assertEqual(core.document_fingerprint(TEXT, [base]), core.document_fingerprint(TEXT, [dict(base, name="renamed.png")]))

    def test_generate_pdf_with_a_picture_puts_it_in_the_pdf_and_reports_it(self):
        result = core.generate_pdf(self.workspace, "demo", TEXT, 5, [self.entry(after=3, size="large")])
        self.assertEqual(result["images"], 1)
        self.assertEqual(result["text_hash"], core.document_fingerprint(TEXT, [self.entry(after=3, size="large")]))
        with pymupdf.open(stream=result["pdf"], filetype="pdf") as document:
            self.assertEqual(len(document[0].get_image_info()), 2)         # handwriting layer + the picture

    def test_generate_pdf_without_pictures_is_exactly_what_it_was(self):
        plain = core.generate_pdf(self.workspace, "demo", TEXT, 5)
        self.assertEqual(plain["images"], 0)
        self.assertEqual(plain["text_hash"], core.text_fingerprint(TEXT))
        self.assertEqual(core.generate_pdf(self.workspace, "demo", TEXT, 5, [])["pdf"], plain["pdf"])
        self.assertEqual(core.generate_pdf(self.workspace, "demo", TEXT, 5, None)["pdf"], plain["pdf"])

    def test_two_pictures_two_pages_and_the_same_seed_gives_the_same_bytes(self):
        text = "\n".join(f"Row {n}" for n in range(30))
        pictures = [self.entry(1, after=2, size="large"), self.entry(2, after=25, size="medium", align="left")]
        a = core.generate_pdf(self.workspace, "demo", text, 3, pictures)
        b = core.generate_pdf(self.workspace, "demo", text, 3, pictures)
        self.assertEqual((a["images"], a["pdf"]), (2, b["pdf"]) and (2, a["pdf"]))
        self.assertEqual(a["pdf"], b["pdf"])
        self.assertGreater(a["page_count"], 1)

    def test_a_damaged_picture_inside_generation_becomes_a_friendly_error_not_a_crash(self):
        entry = self.entry()
        entry["data"] = b"corrupted after it was accepted"
        with self.assertRaises(core.AppError) as caught:
            core.generate_pdf(self.workspace, "demo", TEXT, 1, [entry])
        self.assertEqual(caught.exception.step, "Rendering handwritten pages")


# ---------------------------------------------------------------------------
# The panel
# ---------------------------------------------------------------------------

class ImagePanelCase(AppCase):
    def pos(self, at, base="img1_pos"):
        """The 'Where it goes' drop-down. Its key ends in a fingerprint of the labels (see app.position_widget)."""
        return next(s for s in at.selectbox if s.key.startswith(base + "_"))

    def uploader(self, at):
        return at.file_uploader(key=f"image_upload_{at.session_state['image_uploader_n']}")

    def add(self, at, data=None, name="graph.png"):
        self.uploader(at).upload(name, data or graph_png())
        at.run()
        button(at, "Insert picture").click()
        return at.run()

    def ready(self, text=TEXT):
        at = self.extract()
        at.text_area[0].set_value(text)
        return at.run()


class TestPanelBasics(ImagePanelCase):
    def test_the_picture_section_appears_only_once_a_document_is_loaded(self):
        at = self.start()
        self.assertEqual([u.key.rstrip("0123456789") for u in at.file_uploader], ["upload_"])
        at = self.extract()
        self.assertEqual([u.key.rstrip("0123456789") for u in at.file_uploader], ["upload_", "image_upload_"])
        self.assertEqual([t.label for t in at.tabs], ["Text", "Pictures"])

    def test_the_existing_controls_keep_their_positions(self):
        at = self.ready()
        self.assertEqual(at.text_area[0].key, "notes_text")
        self.assertEqual(at.number_input[0].key, "seed")
        self.assertTrue(at.file_uploader[0].key.startswith("upload_"))
        self.assertEqual(at.selectbox[0].key, "profile_choice")

    def test_nothing_is_offered_to_insert_until_a_picture_is_chosen(self):
        at = self.ready()
        self.assertFalse(any(b.label == "Insert picture" for b in at.button))
        self.assertEqual(at.session_state["images"], [])

    def test_choosing_a_picture_shows_a_preview_and_the_spot_before_it_is_inserted(self):
        at = self.ready()
        self.uploader(at).upload("graph.png", graph_png())
        at.run()
        self.assertEqual(len(at.error), 0, texts(at.error))
        self.assertEqual(len(at.image), 2)                                   # the picture, beside the page
        self.assertEqual(self.pos(at, "new_image_after").value, 6)       # defaults to after the last line
        self.assertTrue(any(b.label == "Insert picture" for b in at.button))
        self.assertEqual(at.session_state["images"], [])                     # not part of the document yet

    def test_inserting_adds_one_picture_with_default_settings_and_empties_the_uploader(self):
        at = self.ready()
        before = at.session_state["image_uploader_n"]
        at = self.add(at)
        (entry,) = at.session_state["images"]
        self.assertEqual((entry["name"], entry["size"], entry["align"], entry["after_line"]),
                         ("graph.png", "medium", "center", 6))
        self.assertEqual(self.uploader(at).value, None)
        self.assertEqual(at.session_state["image_uploader_n"], before + 1)
        self.assertEqual(len(at.exception), 0, texts(at.exception))

    def test_the_picture_card_has_every_control(self):
        at = self.add(self.ready())
        self.assertEqual(self.pos(at).value, 6)
        self.assertEqual(at.radio(key="img1_size").options, ["Small", "Medium", "Large", "Fit to page width", "Custom"])
        self.assertEqual(at.radio(key="img1_align").options, ["Left", "Center", "Right"])
        self.assertEqual([at.slider(key=f"img1_{k}").label for k in ("margin", "above", "below")],
                         ["Side margin (points)", "Blank lines above", "Blank lines below"])
        self.assertFalse(at.checkbox(key="img1_white").value)
        self.assertTrue(any(b.label == "Remove" for b in at.button))
        caption = " ".join(c.value for c in at.caption)
        self.assertIn("inches", caption)
        self.assertIn("ruled line", caption)
        self.assertIn("1500 x 900 pixels", caption)

    def test_size_presets_change_the_description_and_custom_shows_the_width_sliders(self):
        at = self.add(self.ready())
        sizes = {}
        for name in ("small", "medium", "large", "fit"):
            at.radio(key="img1_size").set_value(name)
            at.run()
            self.assertEqual(at.session_state["images"][0]["size"], name)
            sizes[name] = next(c.value for c in at.caption if "inches" in c.value)
        self.assertEqual(len(set(sizes.values())), 4)                        # four different sizes on paper
        self.assertEqual([s.key for s in at.slider if "width" in s.key or "maxh" in s.key], [])
        at.radio(key="img1_size").set_value("custom")
        at.run()
        self.assertEqual({s.key for s in at.slider if s.key.endswith(("width", "maxh"))}, {"img1_width", "img1_maxh"})
        at.slider(key="img1_width").set_value(35)
        at.run()
        self.assertEqual(at.session_state["images"][0]["width_pct"], 35)

    def test_position_alignment_margin_spacing_and_background_are_saved_in_the_picture(self):
        at = self.add(self.ready())
        self.pos(at).set_value(2)
        at.radio(key="img1_align").set_value("right")
        at.slider(key="img1_margin").set_value(14)
        at.slider(key="img1_above").set_value(1)
        at.slider(key="img1_below").set_value(2)
        at.checkbox(key="img1_white").check()
        at.run()
        entry = at.session_state["images"][0]
        self.assertEqual((entry["after_line"], entry["align"], entry["side_margin_pt"], entry["space_above"],
                          entry["space_below"], entry["white_background"]), (2, "right", 14, 1, 2, True))

    def test_editing_a_line_refreshes_the_drop_down_and_keeps_the_chosen_spot(self):
        """Browser check found the closed drop-down kept showing the old label after the line's text changed."""
        at = self.add(self.ready())
        self.pos(at).set_value(4)
        at.run()
        before = self.pos(at).key
        at.text_area[0].set_value(TEXT.replace("Line 4", "Figure 1 shows the graph. Line 4"))
        at.run()
        after = self.pos(at)
        self.assertNotEqual(after.key, before)                       # a fresh widget, so the label is redrawn
        self.assertEqual(after.value, 4)                             # same spot
        self.assertTrue(after.options[4].startswith("After line 4: Figure 1 shows the graph."), after.options)
        self.assertEqual(sum(1 for s in at.selectbox if s.key.startswith("img1_pos_")), 1)   # no leftovers
        self.assertEqual(len(at.exception), 0, texts(at.exception))

    def test_the_card_header_names_the_spot_chosen_this_run(self):
        at = self.add(self.ready())
        self.pos(at).set_value(2)
        at.run()
        header = next(e.label for e in at.expander if e.label.startswith("graph.png"))
        self.assertTrue(header.endswith("After line 2"), header)

    def test_the_spot_choices_name_each_line(self):
        at = self.add(self.ready())
        labels = [o for o in self.pos(at).options]
        self.assertEqual(len(labels), 7)
        self.assertEqual(labels[0], "At the very top")
        self.assertTrue(labels[2].startswith("After line 2: Line 2 of my lab notes."), labels)

    def test_a_low_resolution_picture_shows_a_quality_warning(self):
        at = self.add(self.ready(), data=png((120, 80)))
        self.assertTrue(any("dots per inch" in w.value for w in at.warning), texts(at.warning))

    def test_a_bad_picture_is_explained_and_not_added(self):
        for name, data in (("notes.png", b"this is not a picture"), ("renamed.jpg", fx.make_pdf_bytes(1)), ("empty.png", b"")):
            with self.subTest(name):
                at = self.ready()
                self.uploader(at).upload(name, data)
                at.run()
                self.assertTrue(any("could not be used" in e.value for e in at.error), texts(at.error))
                self.assertFalse(any(b.label == "Insert picture" for b in at.button))
                self.assertEqual(at.session_state["images"], [])

    def test_several_pictures_each_get_their_own_card_and_ids(self):
        at = self.ready()
        for _ in range(3):
            at = self.add(at)
        self.assertEqual([e["id"] for e in at.session_state["images"]], [1, 2, 3])
        self.assertEqual([r.key for r in at.radio if r.key.startswith("img") and r.key.endswith("_size")],
                         ["img1_size", "img2_size", "img3_size"])

    def test_pictures_past_the_total_size_limit_are_refused_with_a_message(self):
        with mock.patch.object(config, "APP_MAX_IMAGES_TOTAL_MB", 0):
            at = self.ready()
            self.uploader(at).upload("graph.png", graph_png())
            at.run()
            button(at, "Insert picture").click()
            at.run()
            self.assertEqual(at.session_state["images"], [])
            self.assertTrue(any("together" in e.value for e in at.error), texts(at.error))

    def test_the_picture_limit_is_enforced(self):
        with mock.patch.object(config, "APP_MAX_IMAGES", 2):
            at = self.ready()
            at = self.add(self.add(at))
            self.assertTrue(any("most pictures" in i.value for i in at.info), texts(at.info))
            self.assertFalse(any(u.key.startswith("image_upload") for u in at.file_uploader))   # no more can be added


class TestPanelEditing(ImagePanelCase):
    def test_removing_a_picture_removes_its_card_and_its_widget_state(self):
        at = self.add(self.add(self.ready()))
        next(b for b in at.button if b.key == "img1_remove").click()
        at.run()
        self.assertEqual([e["id"] for e in at.session_state["images"]], [2])
        self.assertNotIn("img1_size", at.session_state)
        self.assertEqual(len(at.exception), 0, texts(at.exception))

    def test_replacing_a_picture_keeps_its_settings(self):
        at = self.add(self.ready())
        at.radio(key="img1_size").set_value("large")
        at.radio(key="img1_align").set_value("left")
        at.run()
        before = at.session_state["images"][0]["sha256"]
        at.file_uploader(key="img1_replace0").upload("second graph.png", png((900, 900), (200, 10, 10)))
        at.run()
        entry = at.session_state["images"][0]
        self.assertNotEqual(entry["sha256"], before)
        self.assertEqual((entry["name"], entry["size"], entry["align"]), ("second graph.png", "large", "left"))
        self.assertEqual(len(at.exception), 0, texts(at.exception))

    def test_replacing_with_a_bad_file_keeps_the_old_picture(self):
        at = self.add(self.ready())
        before = at.session_state["images"][0]["sha256"]
        at.file_uploader(key="img1_replace0").upload("broken.png", b"nope")
        at.run()
        self.assertEqual(at.session_state["images"][0]["sha256"], before)
        self.assertTrue(any("could not be used" in e.value for e in at.error), texts(at.error))

    def test_shortening_the_text_moves_pictures_to_the_end_and_says_so(self):
        at = self.add(self.ready())
        self.pos(at).set_value(3)
        at.run()
        at.text_area[0].set_value("Only one line left")
        at.run()
        self.assertEqual(at.session_state["images"][0]["after_line"], 1)
        self.assertTrue(any("moved to the end" in i.value for i in at.info), texts(at.info))
        self.assertEqual(len(at.exception), 0, texts(at.exception))


class TestPanelAndGeneration(ImagePanelCase):
    def test_generating_includes_the_picture_where_it_was_placed(self):
        at = self.add(self.ready())
        self.pos(at).set_value(3)
        at.radio(key="img1_size").set_value("large")
        at.run()
        self.assertEqual(len(at.exception), 0, texts(at.exception))
        result = at.session_state["result"]
        self.assertEqual(result["images"], 1)
        self.assertTrue(any("1 picture" in c.value for c in at.caption), texts(at.caption))
        with pymupdf.open(stream=result["pdf"], filetype="pdf") as document:
            page = document[0]
            layer = round(config.PAGE_WIDTH * config.EXTRACT_DPI / 72)               # the handwriting layer is also an image
            (picture,) = [i for i in page.get_image_info() if i["width"] != layer]
        expected = core.generate_pdf(core.new_workspace(), "sam", TEXT, at.session_state["seed"], at.session_state["images"])["pdf"]
        self.assertEqual(result["pdf"], expected)
        self.assertAlmostEqual(picture["width"] / picture["height"], 1500 / 900, places=2)      # shape kept

    def test_changing_a_picture_writes_the_pages_again(self):
        at = self.add(self.ready())
        before = at.session_state["result"]["pdf"]
        at.radio(key="img1_size").set_value("large")
        at.run()
        self.assertNotEqual(at.session_state["result"]["pdf"], before)
        self.assert_download_matches(at)

    def test_pictures_count_as_work_that_is_not_thrown_away_without_asking(self):
        at = self.add(self.extract())                                        # the text itself is not edited
        self.upload(at, "other.pptx", fx.make_pptx_bytes(title="Second Deck"))
        self.assertEqual(len(at.session_state["images"]), 1)
        button(at, "Replace my text").click()
        at.run()
        self.assertEqual(at.session_state["images"], [])
        self.assertIn("Second Deck", at.text_area[0].value)

    def test_removing_the_picture_gives_back_the_text_only_pdf(self):
        at = self.ready()
        text_only = core.generate_pdf(core.new_workspace(), "sam", TEXT, config.APP_DEFAULT_SEED)["pdf"]
        at = self.add(at)
        self.assertNotEqual(at.session_state["result"]["pdf"], text_only)
        next(b for b in at.button if b.key == "img1_remove").click()
        at.run()
        self.assertEqual(at.session_state["result"]["pdf"], text_only)
        self.assertEqual(at.session_state["result"]["images"], 0)

    def test_a_document_with_only_text_still_generates_exactly_as_before(self):
        at = self.ready()
        self.assertEqual(at.session_state["result"]["text_hash"], core.text_fingerprint(TEXT))
        self.assertEqual(at.session_state["result"]["images"], 0)
        self.assertFalse(any("picture" in c.value for c in at.caption), texts(at.caption))

    def test_a_multi_page_document_with_pictures_previews_every_page(self):
        long_text = "\n".join(f"A line of handwritten text number {n}." for n in range(60))
        at = self.ready(long_text)
        at = self.add(at)
        self.pos(at).set_value(5)
        at.run()
        at = self.add(at)
        result = at.session_state["result"]
        self.assertGreater(result["page_count"], 2)
        self.assertEqual(result["images"], 2)
        for page in range(result["page_count"]):
            self.assertTrue(core.render_preview(result["pdf"], page).startswith(b"\x89PNG"))


class TestPanelSurvivesNavigation(ImagePanelCase):
    def test_pictures_and_their_settings_survive_visiting_the_profile_screen(self):
        at = self.add(self.ready())
        at.radio(key="img1_size").set_value("large")
        at.radio(key="img1_align").set_value("right")
        self.pos(at).set_value(2)
        at.run()
        at.radio(key="page").set_value(PROFILE)
        at.run()
        self.assertEqual(len(at.exception), 0, texts(at.exception))
        self.assertEqual(len(at.session_state["images"]), 1)
        at.radio(key="page").set_value(NOTES)
        at.run()
        self.assertEqual(len(at.exception), 0, texts(at.exception))
        self.assertEqual((at.radio(key="img1_size").value, at.radio(key="img1_align").value, self.pos(at).value),
                         ("large", "right", 2))
        entry = at.session_state["images"][0]
        self.assertEqual((entry["size"], entry["align"], entry["after_line"]), ("large", "right", 2))

    def test_a_custom_size_survives_visiting_the_other_screen_twice(self):
        at = self.add(self.ready())
        at.radio(key="img1_size").set_value("custom").run()
        for width in (35, 80):
            at.slider(key="img1_width").set_value(width).run()
            for page in (PROFILE, NOTES):
                at.radio(key="page").set_value(page).run()
            self.assertEqual((at.slider(key="img1_width").value, at.session_state["images"][0]["width_pct"]), (width, width))

    def test_a_different_slide_file_keeps_the_pictures_the_person_added(self):
        at = self.add(self.ready("Short text"))
        self.assertEqual(len(at.session_state["images"]), 1)
        at.text_area[0].set_value("Text I edited by hand")                   # an edit: re-extracting asks first
        at.run()
        self.assertEqual(len(at.session_state["images"]), 1)


if __name__ == "__main__":
    unittest.main()
