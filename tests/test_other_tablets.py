"""Templates filled in with other apps and tablets: other page sizes, pen strokes kept as annotations, coloured ink.

All inputs are synthetic. They imitate what note apps do to a PDF; no real tablet is involved.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app_fixtures as fx  # noqa: E402
import config  # noqa: E402
import extract  # noqa: E402
import spacing  # noqa: E402

LAYOUT = Path(config.TEMPLATES_DIR) / "v2" / "template_layout.json"
LETTER, A4 = (612, 792), (595, 842)


def on_paper(data, paper, margin=0, corner=False):
    """Every page scaled onto other paper, as "fit to page" does: centred or in the top left corner."""
    source, target = pymupdf.open(stream=data, filetype="pdf"), pymupdf.open()
    for page in source:
        size = min((paper[0] - 2 * margin) / page.rect.width, (paper[1] - 2 * margin) / page.rect.height)
        width, height = page.rect.width * size, page.rect.height * size
        x, y = (margin, margin) if corner else ((paper[0] - width) / 2, (paper[1] - height) / 2)
        target.new_page(width=paper[0], height=paper[1]).show_pdf_page(pymupdf.Rect(x, y, x + width, y + height), source, page.number)
    return target.tobytes()


def with_pen(color, layout):
    """The blank template with a stroke in every box, saved as annotations like the pen tools of many PDF apps do."""
    document = pymupdf.open(Path(config.TEMPLATES_DIR) / "v2" / "template.pdf")
    for box in layout["boxes"]:
        page = document[box["page"] - 1]
        middle, line = (box["x0"] + box["x1"]) / 2, page.rect.height - box["baseline_y"]
        stroke = page.add_ink_annot([[(middle - 5, line), (middle, line - 11), (middle + 5, line)]])
        stroke.set_colors(stroke=color)
        stroke.set_border(width=1.6)
        stroke.update()
    return document.tobytes()


class TestOtherTablets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.good = fx.make_completed_template_bytes()
        cls.layout = extract.load_layout(LAYOUT)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def read(self, data):
        path = self.root / "in.pdf"
        path.write_bytes(data)
        return path, *extract.extract_to_directory(path, None, self.root / "glyphs")

    def assert_same_handwriting(self, metadata):
        """Every character was found, at the size and height it has in an ordinary export (within a pixel or two)."""
        path = self.root / "good.pdf"
        path.write_bytes(self.good)
        expected, _ = extract.extract_to_directory(path, None, self.root / "good")
        self.assertEqual(metadata["meta"]["extracted_samples"], 225)
        for wanted, found in zip(expected["glyphs"], metadata["glyphs"]):
            for side in ("width", "height"):
                self.assertAlmostEqual(wanted["image_size_px"][side], found["image_size_px"][side], delta=3, msg=f"{found['char']} {side}")
            self.assertAlmostEqual(wanted["baseline_from_top_px"], found["baseline_from_top_px"], delta=3, msg=found["char"])

    def test_pages_saved_on_other_paper_are_scaled_back(self):
        cases = {"Letter": on_paper(self.good, LETTER), "A4": on_paper(self.good, A4),
                 "A4 with margins": on_paper(self.good, A4, margin=36), "Letter, top left": on_paper(self.good, LETTER, corner=True),
                 "half size": on_paper(self.good, (223.5, 298)), "very large": on_paper(self.good, (1404, 1872))}
        for name, data in cases.items():
            with self.subTest(name):
                path, metadata, warnings = self.read(data)
                self.assert_same_handwriting(metadata)
                self.assertEqual(len([w for w in warnings if "scaled back" in w]), 4, warnings)
                self.assertEqual(path.read_bytes(), data)    # the file itself is never changed
                style, _, _, _ = spacing.build_style_from_pdf(path, None, "x", self.root / "glyphs")
                self.assertIn("word_spacing", style)

    def test_other_paper_without_the_template_is_still_refused(self):
        document = pymupdf.open()
        for _ in range(4):
            document.new_page(width=612, height=792).insert_text((72, 72), "My history essay. " * 4)
        with self.assertRaisesRegex(extract.ExtractError, "could not be located"):
            self.read(document.tobytes())

    def test_a_cropped_page_is_refused(self):
        source, target = pymupdf.open(stream=self.good, filetype="pdf"), pymupdf.open()
        for page in source:                                  # the lower half is missing
            target.new_page(width=447, height=298).show_pdf_page(pymupdf.Rect(0, 0, 447, 298), source, page.number,
                                                                 clip=pymupdf.Rect(0, 0, 447, 298))
        with self.assertRaisesRegex(extract.ExtractError, "smaller than the template"):
            self.read(target.tobytes())

    def test_ink_of_any_strong_colour_is_read(self):
        for name, color in {"black": (0, 0, 0), "red": (1, 0, 0), "blue": (0, 0.48, 1), "green": (0.2, 0.78, 0.35)}.items():
            with self.subTest(name):
                _, metadata, _ = self.read(with_pen(color, self.layout))
                self.assertEqual(metadata["meta"]["extracted_samples"], 225)

    def test_pen_annotations_survive_being_scaled(self):
        data = with_pen((0, 0, 0), self.layout)
        document = pymupdf.open(stream=data, filetype="pdf")
        document.bake()
        _, metadata, _ = self.read(on_paper(document.tobytes(), LETTER))
        self.assertEqual(metadata["meta"]["extracted_samples"], 225)


if __name__ == "__main__":
    unittest.main()
