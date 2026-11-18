"""The compact-layout controls in the app (app.py): when they appear, what they default to, and what they do.

Uses Streamlit's AppTest like test_app_ui.py. The documents are generated: a PDF with a ruled table (see
test_pdf_tables.py) and the usual slide fixtures without one.
"""

import io
import os
import sys
import unittest

import pymupdf
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app_core as core  # noqa: E402
import app_fixtures as fx  # noqa: E402
import config  # noqa: E402
from test_app_ui import AppCase, button, texts  # noqa: E402,F401
from test_pdf_tables import table_pdf_bytes  # noqa: E402

NOTES, PROFILE = "Make handwritten notes", "Create a handwriting profile"


def png(size=(900, 450)):
    buffer = io.BytesIO()
    Image.new("RGB", size, (30, 120, 200)).save(buffer, "PNG")
    return buffer.getvalue()


class CompactCase(AppCase):
    def table_document(self):
        return self.extract("lab.pdf", table_pdf_bytes())

    def generate_now(self, at):
        button(at, "Generate handwritten PDF").click()
        return at.run()


class TestDefaults(CompactCase):
    def test_a_document_with_a_table_turns_compact_on_by_itself_and_says_how_to_turn_it_off(self):
        at = self.table_document()
        self.assertTrue(at.checkbox(key="compact_layout").value)
        self.assertEqual(at.checkbox(key="compact_layout").label, "Compact layout")
        self.assertFalse(at.checkbox(key="inline_tables").value)
        self.assertEqual(len(at.exception), 0, texts(at.exception))

    def test_a_document_without_a_table_keeps_the_default_layout_and_shows_no_table_options(self):
        at = self.extract()
        self.assertFalse(at.checkbox(key="compact_layout").value)
        self.assertNotIn("inline_tables", [c.key for c in at.checkbox])
        self.assertFalse(any("contains a table" in c.value for c in at.caption))

    def test_turning_compact_off_on_a_table_document_suggests_it_again(self):
        at = self.table_document()
        at.checkbox(key="compact_layout").uncheck()
        at.run()
        self.assertTrue(any("contains a table" in c.value for c in at.caption), texts(at.caption))
        self.assertNotIn("inline_tables", [c.key for c in at.checkbox])

    def test_the_existing_controls_keep_their_positions(self):
        at = self.table_document()
        self.assertEqual(at.text_area[0].key, "notes_text")
        self.assertEqual(at.number_input[0].key, "seed")
        self.assertEqual(at.file_uploader[0].key, "upload")
        self.assertEqual(at.selectbox[0].key, "profile_choice")


class TestGenerating(CompactCase):
    def test_the_compact_layout_is_used_when_ticked_and_the_default_when_not(self):
        at = self.table_document()
        at = self.generate_now(at)
        compact = at.session_state["result"]
        self.assertEqual(compact["layout"], "compact")
        at.checkbox(key="compact_layout").uncheck()
        at.run()
        at = self.generate_now(at)
        standard = at.session_state["result"]
        self.assertEqual(standard["layout"], "standard")
        self.assertNotEqual(compact["pdf"], standard["pdf"])
        self.assertLessEqual(compact["page_count"], standard["page_count"])
        self.assertEqual(len(at.exception), 0, texts(at.exception))

    def test_the_compact_pdf_has_the_table_drawn_as_ruling(self):
        at = self.generate_now(self.table_document())
        with pymupdf.open(stream=at.session_state["result"]["pdf"], filetype="pdf") as document:
            grey = [d for d in document[0].get_drawings() if d.get("color") and abs(d["color"][0] - config.TABLE_RULE_GRAY) < 0.01]
        self.assertGreaterEqual(len(grey), 8)

    def test_the_inline_option_changes_the_result_when_ticked(self):
        short = [["Run", "Time (s)", "Note"], ["1", "0-6", "fast"], ["2", "6-14", "slow"], ["3", "14-20", "stop"]]
        at = self.extract("short.pdf", table_pdf_bytes(short, column_x=(120, 220, 320, 0)))
        at = self.generate_now(at)
        grid = at.session_state["result"]["pdf"]
        at.checkbox(key="inline_tables").check()
        at.run()
        at = self.generate_now(at)
        self.assertNotEqual(at.session_state["result"]["pdf"], grid)

    def test_changing_the_layout_after_generating_marks_the_pdf_out_of_date(self):
        at = self.generate_now(self.table_document())
        self.assertTrue(any("Your notes are ready" in s.value for s in at.success), texts(at.success))
        at.checkbox(key="compact_layout").uncheck()
        at.run()
        self.assertTrue(any("has changed since this PDF was made" in w.value for w in at.warning), texts(at.warning))
        self.assertNotIn("Download handwritten PDF", [b.label for b in at.button])

    def test_a_document_without_a_table_generates_exactly_as_before(self):
        at = self.generate_now(self.extract())
        result = at.session_state["result"]
        self.assertEqual(result["layout"], "standard")
        self.assertEqual(result["text_hash"], core.text_fingerprint(at.text_area[0].value))

    def test_compact_works_together_with_a_picture(self):
        at = self.table_document()
        at.file_uploader(key="image_upload_0").upload("graph.png", png())
        at.run()
        button(at, "Insert image").click()
        at.run()
        at = self.generate_now(at)
        result = at.session_state["result"]
        self.assertEqual((result["layout"], result["images"]), ("compact", 1))
        self.assertEqual(len(at.exception), 0, texts(at.exception))


class TestSurvivesNavigation(CompactCase):
    def test_the_layout_choices_survive_a_visit_to_the_profile_screen(self):
        at = self.table_document()
        at.checkbox(key="inline_tables").check()
        at.run()
        at.radio(key="page").set_value(PROFILE)
        at.run()
        at.radio(key="page").set_value(NOTES)
        at.run()
        self.assertTrue(at.checkbox(key="compact_layout").value)
        self.assertTrue(at.checkbox(key="inline_tables").value)

    def test_a_choice_to_turn_compact_off_survives_too(self):
        at = self.table_document()
        at.checkbox(key="compact_layout").uncheck()
        at.run()
        at.radio(key="page").set_value(PROFILE)
        at.run()
        at.radio(key="page").set_value(NOTES)
        at.run()
        self.assertFalse(at.checkbox(key="compact_layout").value)


if __name__ == "__main__":
    unittest.main()
