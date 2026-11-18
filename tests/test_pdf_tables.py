"""Tests for reading tables out of text-based PDFs (slides_pdf.py) and the whole path from such a PDF to pages.

The PDFs are drawn here with PyMuPDF: a title, a heading, a table (with or without ruling lines, left-aligned
or centred, bold heading row or not), and ordinary prose. `lab_pdf_bytes` recreates the layout of the
"Locomotion Lab" summary without any private file.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app_fixtures as fx  # noqa: E402
import blocks  # noqa: E402
import config  # noqa: E402
import render  # noqa: E402
import slides  # noqa: E402

LAB_ROWS = [["Segment", "Time (s)", "Velocity (m/s)", "Motion"], ["1", "0-6", "0 -> 1.6", "Acceleration (+)"],
            ["2", "6-14", "1.6", "Constant velocity"], ["3", "14-20", "1.6 -> 0", "Deceleration (-)"]]
_tmp = tempfile.TemporaryDirectory()


def table_pdf_bytes(rows=LAB_ROWS, ruled=True, bold_header=True, centered=False, title="Lab - Written Work",
                    heading="Motion Summary", after=None, before=None, column_x=(120, 195, 270, 390)):
    """One US-Letter page: title, heading, optional prose before, the table, optional prose after."""
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((180, 80), title, fontsize=17, fontname="hebo")
    page.insert_text((64, 117), heading, fontsize=13, fontname="hebo")
    y = 150
    if before:
        page.insert_text((64, y), before, fontsize=10, fontname="helv")
        y += 28
    top, step = y, 30
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            font = "hebo" if (r == 0 and bold_header) else "helv"
            x = column_x[c]
            if centered:
                x = column_x[c] + 35 - pymupdf.get_text_length(cell, fontname=font, fontsize=10) / 2
            page.insert_text((x, top + step * r + 18), cell, fontsize=10, fontname=font)
    if ruled:
        bottom = top + step * len(rows)
        for r in range(len(rows) + 1):
            page.draw_line((110, top + step * r), (500, top + step * r))
        for x in (110, 500):
            page.draw_line((x, top), (x, bottom))
    if after:
        page.insert_text((64, top + step * len(rows) + 40), after, fontsize=10, fontname="helv")
    return document.tobytes()


def extract(data):
    path = Path(tempfile.mkdtemp(dir=_tmp.name)) / "doc.pdf"
    path.write_bytes(data)
    return slides.extract_document(str(path))


def elements(data):
    return extract(data)["slides"][0]["elements"]


def types(items):
    return [e["type"] for e in items]


class TestPdfTableDetection(unittest.TestCase):
    def test_a_ruled_table_with_a_bold_header_becomes_one_element_per_row(self):
        items = elements(table_pdf_bytes())
        self.assertEqual(types(items), ["title", "heading"] + ["table_row"] * 4)
        self.assertEqual([e["text"] for e in items[2:]], [" | ".join(r) for r in LAB_ROWS])
        self.assertEqual(items[2]["cells"], LAB_ROWS[0])
        self.assertEqual(items[2]["structure"], "inferred")

    def test_ruling_alone_is_enough_evidence(self):
        self.assertEqual(types(elements(table_pdf_bytes(bold_header=False, ruled=True)))[2:], ["table_row"] * 4)

    def test_a_bold_header_alone_is_enough_evidence(self):
        self.assertEqual(types(elements(table_pdf_bytes(bold_header=True, ruled=False)))[2:], ["table_row"] * 4)

    def test_centred_columns_are_found_as_well_as_left_aligned_ones(self):
        self.assertEqual(types(elements(table_pdf_bytes(centered=True)))[2:], ["table_row"] * 4)

    def test_text_that_is_only_laid_out_in_columns_stays_ordinary_text(self):
        # No ruling and no bold heading: indistinguishable from two columns of text, so it is NOT a table.
        self.assertNotIn("table_row", types(elements(table_pdf_bytes(bold_header=False, ruled=False))))

    def test_long_cells_are_prose_not_table_cells(self):
        prose = [["a short heading", "another short heading"]] + [[" ".join(["many"] * 12), " ".join(["words"] * 12)]] * 3
        self.assertNotIn("table_row", types(elements(table_pdf_bytes(prose, column_x=(70, 330, 0, 0)))))

    def test_two_rows_are_too_few_to_call_a_table(self):
        self.assertNotIn("table_row", types(elements(table_pdf_bytes(LAB_ROWS[:2]))))

    def test_a_table_sits_between_the_text_above_and_below_it_in_reading_order(self):
        items = elements(table_pdf_bytes(before="Read the table carefully.", after="Then answer the questions."))
        self.assertEqual(types(items), ["title", "heading", "paragraph"] + ["table_row"] * 4 + ["paragraph"])
        self.assertEqual(items[2]["text"], "Read the table carefully.")
        self.assertEqual(items[-1]["text"], "Then answer the questions.")

    def test_every_cell_of_the_page_is_still_extracted(self):
        everything = " ".join(e["text"] for e in elements(table_pdf_bytes()))
        for cell in (c for row in LAB_ROWS for c in row):
            self.assertIn(cell, everything)

    def test_the_notes_text_keeps_each_row_on_one_line(self):
        notes = slides.to_notes_text(extract(table_pdf_bytes()))
        self.assertIn("Segment | Time (s) | Velocity (m/s) | Motion", notes)
        self.assertIn("2 | 6-14 | 1.6 | Constant velocity", notes)
        self.assertTrue(blocks.has_tables(notes))

    def test_the_default_notes_text_is_still_one_blank_line_between_elements(self):
        notes = slides.to_notes_text(extract(table_pdf_bytes()))
        self.assertIn("Segment | Time (s) | Velocity (m/s) | Motion\n\n1 | 0-6", notes)

    def test_ordinary_slides_still_have_no_tables(self):
        self.assertNotIn("table_row", types(elements(fx.make_pdf_bytes(1))))


class TestFromPdfToPages(unittest.TestCase):
    """The lab: a PDF with a four-column table, written by hand, as the app would do it."""

    @classmethod
    def setUpClass(cls):
        cls.profile = fx.make_profile(_tmp.name, "labsam")
        cls.notes = slides.to_notes_text(extract(table_pdf_bytes()))

    def pages(self, text, layout):
        return render.render_text(text, self.profile, 3, layout=layout)[0]

    def test_the_table_is_far_shorter_than_when_every_cell_was_its_own_paragraph(self):
        flattened = "\n\n".join(["Lab - Written Work", "Motion Summary"] + [c for row in LAB_ROWS for c in row])
        before = len(self.pages(flattened, "standard"))
        after = len(self.pages(self.notes, "compact"))
        self.assertLessEqual(after, 1)
        self.assertGreater(before, after)

    def test_the_lab_fits_on_one_compact_page_and_the_table_is_ruled(self):
        pages = self.pages(self.notes, "compact")
        self.assertEqual(len(pages), 1)
        self.assertTrue(pages[0]["rules"])

    def test_the_default_layout_still_works_on_the_same_notes(self):
        self.assertGreaterEqual(len(self.pages(self.notes, "standard")), 1)


if __name__ == "__main__":
    unittest.main()
