"""Tests for the compact layout: blocks.py (structure of the notes text) and render.py (tables, groups, spacing).

Run from the project root:

    python -m unittest discover -s tests -v

The handwriting is the synthetic solid-block profile from app_fixtures, so where each line lands is exactly
predictable. "Default layout unchanged" is checked here by comparing against layout="standard" and by invariants;
it was also checked against the renderer as it was before the compact layout existed (identical PDF bytes).
"""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pymupdf
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app_fixtures as fx  # noqa: E402
import blocks  # noqa: E402
import config  # noqa: E402
import render  # noqa: E402

_tmp = tempfile.TemporaryDirectory()
PROFILE = fx.make_profile(_tmp.name, "sam")


def lay(text, layout="compact", table_style="grid", images=None, seed=1):
    pages, ctx, warnings, _ = render.render_text(text, PROFILE, seed, images, layout=layout, table_style=table_style)
    return pages, ctx, warnings


def row_of(ctx, line):
    return ctx["baselines"].index(line["baseline"])


def written(page):
    """The lines of a page that have handwriting on them (blank rows are lines with nothing in them)."""
    return [line for line in page["lines"] if line["items"]]


def line_text(line):
    return "".join(item["char"] for _, item in line["items"])


def page_lines(page):
    return [line_text(line) for line in page["lines"]]


def all_text(pages):
    return [line_text(line) for page in pages for line in page["lines"]]


def chars(pages):
    return "".join(c for t in all_text(pages) for c in t)


def rows_per_page(layout):
    return len(lay("x", layout=layout)[1]["baselines"])


def filler(count, word="A line."):
    return "\n".join([word] * count)


def png(size=(1200, 600), color=(30, 120, 200)):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


def placement(after_line, size="medium"):
    import images
    entry = images.new_placement(after_line=after_line, size=size)
    entry["data"] = png()
    return entry


def table_text(rows, columns=3, header=True):
    names = ["Alpha", "Beta", "Gamma", "Delta", "Omega"]
    head = " | ".join(names[c] for c in range(columns))                   # no digits in a heading row
    body = [" | ".join(f"{r}{c}{r}" for c in range(columns)) for r in range(1, rows + 1)]
    return "\n".join(([head] if header else []) + body)


# ---------------------------------------------------------------------------
# blocks.py: reading the text
# ---------------------------------------------------------------------------

class TestReadingTables(unittest.TestCase):
    def test_pipe_rows_with_the_same_number_of_cells_are_one_table_with_a_header(self):
        lines = ["Segment | Time (s) | Velocity (m/s) | Motion", "1 | 0-6 | 0 -> 1.6 | Acceleration (+)",
                 "2 | 6-14 | 1.6 | Constant velocity"]
        (table,) = blocks.analyze(lines)
        self.assertEqual((table["kind"], table["first"], table["last"], table["header"]), ("table", 0, 2, True))
        self.assertEqual(table["rows"][0], ["Segment", "Time (s)", "Velocity (m/s)", "Motion"])

    def test_a_blank_line_between_rows_is_ignored_because_the_extractor_writes_one_between_elements(self):
        lines = ["A | B", "", "1 | 2", "", "3 | 4"]
        (table,) = blocks.analyze(lines)
        self.assertEqual((table["last"], len(table["rows"])), (4, 3))

    def test_two_blank_lines_end_a_table(self):
        kinds = [e["kind"] for e in blocks.analyze(["A | B", "1 | 2", "", "", "3 | 4", "5 | 6"])]
        self.assertEqual(kinds, ["table", "blank", "table"])

    def test_things_that_are_not_tables(self):
        for lines in (["A | B"],                                  # one row is not a table
                      ["A | B", "just text"],
                      ["* a | b", "* c | d"],                      # list items
                      ["   a | b", "   c | d"],                    # indented
                      ["a | b | c", "d | e"],                      # different cell counts
                      ["a |b", "c |d"],                            # no spaces round the bar
                      ["a |  | c", "d | e | f"]):                  # an empty cell
            with self.subTest(lines):
                self.assertNotIn("table", [e["kind"] for e in blocks.analyze(lines)])

    def test_the_header_is_the_first_row_only_when_it_has_no_digits_and_later_rows_do(self):
        self.assertTrue(blocks.analyze(["Name | Score", "Ada | 99"])[0]["header"])
        self.assertFalse(blocks.analyze(["1 | 2", "3 | 4"])[0]["header"])
        self.assertFalse(blocks.analyze(["Name | Role", "Ada | Pilot"])[0]["header"])

    def test_has_tables(self):
        self.assertTrue(blocks.has_tables("Intro\n\nA | B\n\n1 | 2\n"))
        self.assertFalse(blocks.has_tables("Intro\n\nJust text | with one bar\n"))


class TestLabelsAndCompaction(unittest.TestCase):
    def test_labels_are_short_lines_that_do_not_end_like_sentences(self):
        for text in ("Motion Summary", "Table 1. Cart data", "Distance:", "College Physics"):
            self.assertTrue(blocks.is_label(text), text)
        for text in ("This is a whole sentence.", "Is it a question?", "* a bullet", "1. numbered",
                     "a | table | row", "one two three four five six seven eight nine ten"):
            self.assertFalse(blocks.is_label(text), text)

    def test_blank_lines_after_a_label_or_lead_in_disappear_and_others_collapse_to_one(self):
        lines = ["Title", "", "Heading", "", "A sentence here.", "", "", "", "Another sentence.", "", "Lead in:", "", "formula = 1", ""]
        kinds = [(e["kind"], e.get("text")) for e in blocks.compact(blocks.analyze(lines))]
        self.assertEqual(kinds, [("text", "Title"), ("text", "Heading"), ("text", "A sentence here."), ("blank", None),
                                 ("text", "Another sentence."), ("blank", None), ("text", "Lead in:"), ("text", "formula = 1")])

    def test_no_source_line_is_lost_a_removed_blank_is_absorbed_by_a_neighbour(self):
        lines = ["", "Heading", "", "Body text goes here.", "", "End.", ""]
        entries = blocks.compact(blocks.analyze(lines))
        covered = sorted(i for e in entries for i in range(e["first"], e["last"] + 1))
        self.assertEqual(covered, list(range(len(lines))))

    def test_compaction_does_not_change_its_input(self):
        entries = blocks.analyze(["A", "", "B"])
        snapshot = [dict(e) for e in entries]
        blocks.compact(entries)
        self.assertEqual(entries, snapshot)


class TestGrouping(unittest.TestCase):
    def kinds(self, lines):
        return [(g["kind"], g.get("mode"), len(g.get("items", []))) for g in blocks.group(blocks.compact(blocks.analyze(lines)))]

    def test_a_short_run_of_lines_is_one_keep_together_group(self):
        self.assertEqual(self.kinds(["a", "b", "c"]), [("group", "all", 3)])

    def test_a_label_and_its_table_are_one_group(self):
        self.assertEqual(self.kinds(["Summary", "", "A | B", "1 | 2", "3 | 4"]), [("group", "all", 2)])

    def test_a_long_run_is_not_forced_together_but_its_heading_stays_with_what_follows(self):
        lines = ["Heading"] + [f"a sentence number {n}." for n in range(10)]
        result = self.kinds(lines)
        self.assertEqual(result[0], ("group", "start", 2))
        self.assertEqual(len(result), 1 + 9)

    def test_a_table_alone_is_always_a_group_even_when_large(self):
        rows = ["A | B"] + [f"{n} | {n}" for n in range(30)]
        self.assertEqual(self.kinds(rows), [("group", "all", 1)])

    def test_blank_lines_stay_between_groups(self):
        self.assertEqual([k[0] for k in self.kinds(["One sentence here.", "", "Another sentence here."])], ["group", "blank", "group"])


class TestInlineRecords(unittest.TestCase):
    HEADERS = ["Segment", "Time (s)", "Velocity (m/s)", "Motion"]

    def test_the_example_from_the_request(self):
        self.assertEqual(blocks.inline_record(self.HEADERS, ["1", "0-6", "0 -> 1.6", "Acceleration (+)"]),
                         "Segment 1 (0-6 s): 0 -> 1.6 m/s - Acceleration (+)")
        self.assertEqual(blocks.inline_record(self.HEADERS, ["2", "6-14", "1.6", "Constant velocity"]),
                         "Segment 2 (6-14 s): 1.6 m/s - Constant velocity")

    def test_shapes_for_two_and_three_columns(self):
        self.assertEqual(blocks.inline_record(["Name", "Score (pts)"], ["Ada", "99"]), "Name Ada: 99 pts")
        self.assertEqual(blocks.inline_record(["Item", "Qty", "Note"], ["Bolt", "4", "spare"]), "Item Bolt: 4 - spare")

    def test_units_are_added_once_and_only_to_numbers(self):
        self.assertEqual(blocks.inline_record(["Run", "Dist (m)", "Mood"], ["1", "5 m", "fine"]), "Run 1: 5 m - fine")
        self.assertEqual(blocks.split_unit("Time (s)"), ("Time", "s"))
        self.assertEqual(blocks.split_unit("Motion"), ("Motion", ""))


# ---------------------------------------------------------------------------
# render.py: spacing
# ---------------------------------------------------------------------------

class TestCompactSpacing(unittest.TestCase):
    def test_the_ruled_lines_are_closer_but_never_closer_than_the_glyphs_need(self):
        standard, compact = lay("x", layout="standard")[1], lay("x", layout="compact")[1]
        self.assertAlmostEqual(standard["pitch"] / standard["px"], config.RENDER_LINE_PITCH_PT)
        self.assertLess(compact["pitch"], standard["pitch"])
        self.assertGreaterEqual(compact["pitch"], compact["reach_above"] + compact["reach_below"])
        self.assertGreater(len(compact["baselines"]), len(standard["baselines"]))

    def test_the_pitch_floor_follows_the_glyphs_when_a_writer_is_tall(self):
        with mock.patch.object(config, "RENDER_COMPACT_LINE_PITCH_PT", 5):
            ctx = lay("x")[1]
        self.assertGreaterEqual(ctx["pitch"], ctx["reach_above"] + ctx["reach_below"])
        self.assertEqual(ctx["warnings"], [])                      # never close enough to touch

    def test_a_heading_and_its_content_are_on_adjacent_lines_in_compact_layout_only(self):
        text = "Heading\n\nA sentence of the body.\n\nNext sentence follows here."
        for layout, expected in (("standard", [0, 2, 4]), ("compact", [0, 1, 3])):
            pages, ctx, _ = lay(text, layout=layout)
            self.assertEqual([row_of(ctx, l) for l in written(pages[0])], expected, layout)

    def test_a_document_that_is_blank_lines_between_every_element_takes_fewer_pages(self):
        flat = "\n\n".join(["Locomotion Lab - Written Work", "Motion Summary", "Segment", "Time (s)", "Velocity (m/s)", "Motion",
                            "1", "0-6", "0 -> 1.6", "Acceleration (+)", "2", "6-14", "1.6", "Constant velocity",
                            "3", "14-20", "1.6 -> 0", "Deceleration (-)"])
        self.assertLess(len(lay(flat, layout="compact")[0]), len(lay(flat, layout="standard")[0]))

    def test_no_text_is_lost_or_reordered_by_compaction(self):
        text = "Title\n\nHeading\n\nA sentence.\n\n\n\nAnother one.\n\nLead:\n\nformula = 1\n"
        self.assertEqual(chars(lay(text, layout="compact")[0]), chars(lay(text, layout="standard")[0]))

    def test_an_unknown_layout_or_table_style_is_refused(self):
        for kwargs in ({"layout": "tiny"}, {"table_style": "fancy"}):
            with self.assertRaises(render.ExtractError):
                lay("x", **kwargs)


class TestDefaultLayoutUnchanged(unittest.TestCase):
    TEXT = "Heading\n\nSegment | Time (s)\n\n1 | 0-6\n\n2 | 6-14\n\nA sentence.\n\n* a bullet\n   * nested"

    def test_standard_is_the_default_and_gives_the_same_pages(self):
        default, ctx_default, _ = lay(self.TEXT, layout="standard")
        explicit, _, _ = render.render_text(self.TEXT, PROFILE, 1)[:3]
        self.assertEqual(all_text(default), all_text(explicit))
        self.assertEqual([[x for x, _ in l["items"]] for p in default for l in p["lines"]],
                         [[x for x, _ in l["items"]] for p in explicit for l in p["lines"]])

    def test_the_default_layout_does_not_interpret_tables_or_use_the_compact_spacing(self):
        pages, ctx, _ = lay(self.TEXT, layout="standard")
        self.assertAlmostEqual(ctx["pitch"] / ctx["px"], config.RENDER_LINE_PITCH_PT)
        self.assertTrue(all(page["rules"] == [] for page in pages))
        self.assertIn("Segment|Time(s)", [line_text(l) for l in written(pages[0])])   # the bar is just a character
        self.assertEqual([row_of(ctx, l) for l in written(pages[0])][:3], [0, 2, 4])    # a blank row between every element

    def test_default_output_is_deterministic(self):
        def pdf():
            pages, ctx, _ = lay(self.TEXT, layout="standard")
            path = Path(tempfile.mkdtemp(dir=_tmp.name)) / "o.pdf"
            render.write_pdf(pages, ctx, path)
            return path.read_bytes()
        self.assertEqual(pdf(), pdf())


# ---------------------------------------------------------------------------
# render.py: inline rows
# ---------------------------------------------------------------------------

class TestInlineTables(unittest.TestCase):
    TABLE = "Run | Time (s) | Note\n1 | 0-6 | fast\n2 | 6-14 | slow"

    def test_short_rows_become_one_line_each(self):
        pages, ctx, _ = lay(self.TABLE, table_style="inline")
        self.assertEqual(all_text(pages), ["Run1:0-6s-fast", "Run2:6-14s-slow"])
        self.assertEqual(len(pages[0]["lines"]), 2)
        self.assertEqual(pages[0]["rules"], [])                          # no table box: they are plain lines

    def test_rows_that_would_not_fit_a_line_keep_the_table(self):
        text = "Run | Time (s) | Note\n1 | 0-6 | " + "slowly " * 14 + "\n2 | 6-14 | fast"
        pages, ctx, _ = lay(text, table_style="inline")
        self.assertTrue(pages[0]["rules"])                               # still a table

    def test_inline_needs_a_header_to_name_the_columns(self):
        pages, ctx, _ = lay("1 | 2\n3 | 4", table_style="inline")
        self.assertTrue(pages[0]["rules"])

    def test_when_inline_cannot_be_used_the_table_is_kept_and_the_reason_is_given(self):
        long_rows = "Run | Time (s) | Note\n1 | 0-6 | " + "slowly " * 14 + "\n2 | 6-14 | fast"
        warnings = lay(long_rows, table_style="inline")[2]
        self.assertTrue(any("too long to write on one line" in w for w in warnings), warnings)
        warnings = lay("1 | 2\n3 | 4", table_style="inline")[2]
        self.assertTrue(any("no heading row" in w for w in warnings), warnings)

    def test_no_note_when_inline_worked_or_was_not_asked_for(self):
        self.assertEqual(lay(self.TABLE, table_style="inline")[2], [])
        self.assertEqual(lay(self.TABLE, table_style="grid")[2], [])

    def test_grid_is_the_default_table_style(self):
        self.assertTrue(lay(self.TABLE)[0][0]["rules"])


# ---------------------------------------------------------------------------
# render.py: tables
# ---------------------------------------------------------------------------

def vertical_rules(page):
    return sorted({round(x0) for x0, y0, x1, y1 in page["rules"] if x0 == x1})


class TestTables(unittest.TestCase):
    def test_a_small_table_sits_on_one_page_in_aligned_columns_inside_a_ruled_box(self):
        rows = [["Name", "Score", "Rank"], ["Ada", "99", "1"], ["Grace", "97", "2"], ["Alan", "95", "3"]]
        text = "\n".join(" | ".join(r) for r in rows)
        pages, ctx, warnings = lay(text)
        self.assertEqual(len(pages), 1)
        self.assertEqual(warnings, [])
        edges = vertical_rules(pages[0])
        self.assertEqual(len(edges), 4)                                  # left edge, two column lines, right edge
        for line, row in zip(pages[0]["lines"], rows):
            for column, cell in enumerate(row):
                inside = [i for x, i in line["items"] if edges[column] < x < edges[column + 1]]
                self.assertEqual("".join(i["char"] for i in inside), cell.replace(" ", ""), (row, column))

    def test_the_columns_line_up_from_row_to_row(self):
        pages, ctx, _ = lay(table_text(5, columns=3))
        starts = {}
        edges = vertical_rules(pages[0])
        for line in pages[0]["lines"]:
            for column in range(3):
                xs = [x for x, _ in line["items"] if edges[column] < x < edges[column + 1]]
                starts.setdefault(column, set()).add(round(min(xs)))
        self.assertTrue(all(len(v) == 1 for v in starts.values()), starts)

    def test_the_table_has_a_box_column_lines_and_a_rule_under_each_row_with_a_heavier_one_under_the_header(self):
        pages, ctx, _ = lay(table_text(3, columns=2))
        horizontal = [r for r in pages[0]["rules"] if r[1] == r[3]]
        ys = sorted({round(r[1]) for r in horizontal})
        self.assertGreaterEqual(len(ys), 1 + 4 + 1)                      # top, one per row, plus the heavy header line

    def test_rows_stay_on_their_own_ruled_lines(self):
        pages, ctx, _ = lay(table_text(4, columns=3))
        rows = [row_of(ctx, l) for l in pages[0]["lines"]]
        self.assertEqual(rows, list(range(5)))

    def test_a_table_that_does_not_fit_what_is_left_of_the_page_moves_whole_to_the_next_page(self):
        rows = rows_per_page("compact")
        text = filler(rows - 3) + "\n" + table_text(4, columns=2)         # 3 free rows, a 5-row table
        pages, ctx, _ = lay(text)
        table_pages = [i for i, p in enumerate(pages) if p["rules"]]
        self.assertEqual(table_pages, [1])                                # the whole table, header included, on page 2
        self.assertEqual(len(pages[1]["lines"]), 5)

    def test_a_table_is_split_between_rows_when_it_cannot_fit_a_page_and_repeats_its_header(self):
        rows = rows_per_page("compact")
        text = table_text(rows + 6, columns=2)
        pages, ctx, _ = lay(text)
        self.assertGreaterEqual(len(pages), 2)
        header = "AlphaBeta"
        self.assertEqual(line_text(pages[0]["lines"][0]), header)
        self.assertEqual(line_text(pages[1]["lines"][0]), header)          # repeated on the continuation page
        body = [t for p in pages for t in page_lines(p) if t != header]
        self.assertEqual(body, [f"{r}0{r}{r}1{r}" for r in range(1, rows + 7)])   # every data row once, in order
        self.assertTrue(all(p["rules"] for p in pages))

    def test_a_table_is_not_moved_when_that_would_leave_most_of_the_page_blank(self):
        rows = rows_per_page("compact")
        free = int(config.KEEP_MAX_WASTE_FRACTION * rows) + 2                # more than the allowed waste
        text = filler(rows - free) + "\n" + table_text(free + 2, columns=2)  # fits a page, not the space left
        pages, ctx, _ = lay(text)
        self.assertGreaterEqual(len(pages[0]["rules"]), 1)                   # it started on page 1 and split
        self.assertGreaterEqual(len(pages), 2)

    def test_the_heading_row_is_not_left_alone_at_the_bottom_of_a_page(self):
        rows = rows_per_page("compact")
        text = filler(rows - 1) + "\n" + table_text(rows + 3, columns=2)     # exactly one free line, table bigger than a page
        pages, ctx, _ = lay(text)
        on_first = [t for t in page_lines(pages[0]) if t == "AlphaBeta"]
        self.assertEqual(on_first, [])                                        # the table did not start with just its heading

    def test_long_cells_wrap_inside_their_column_and_a_row_takes_several_lines(self):
        text = "Name | Note\nAda | " + " ".join(["words"] * 12) + "\nAlan | short"
        pages, ctx, warnings = lay(text)
        self.assertEqual(warnings, [])
        self.assertGreater(len(pages[0]["lines"]), 3)
        edges = vertical_rules(pages[0])
        for line in pages[0]["lines"]:
            for x, item in line["items"]:
                self.assertGreaterEqual(x, edges[0] - 1)
                self.assertLessEqual(x + item["image"].width, edges[-1] + 1)   # nothing spills past the box

    def test_a_row_that_wraps_is_never_split_between_pages(self):
        rows = rows_per_page("compact")
        wrapped = "Ada | " + " ".join(["words"] * 14)
        text = filler(rows - 2) + "\nName | Note\n" + wrapped
        pages, ctx, _ = lay(text)
        for page in pages:
            texts = page_lines(page)
            if any(t.startswith("Ada") for t in texts):
                self.assertGreaterEqual(sum(1 for t in texts if "words" in t or t.startswith("Ada")), 1)
        words_lines = [(i, line_text(l)) for i, p in enumerate(pages) for l in p["lines"] if "words" in line_text(l) or line_text(l).startswith("Ada")]
        self.assertEqual(len({i for i, _ in words_lines}), 1)                  # all of that row's lines on one page

    def test_numbers_do_not_wrap_but_text_does(self):
        text = "Run | Distance | Description\n1 | 12.5 | " + "a long description of what happened " * 3
        pages, ctx, _ = lay(text)
        edges = vertical_rules(pages[0])
        digits = [(l, x) for l in pages[0]["lines"] for x, i in l["items"] if i["char"] in "12.5" and edges[1] < x < edges[2]]
        self.assertEqual(len({id(l) for l, _ in digits}), 1)                    # "12.5" is whole on one line

    def test_a_table_too_wide_to_keep_in_columns_is_written_as_plain_lines_with_a_note(self):
        text = "\n".join(" | ".join(f"extraordinarily{r}{c}" for c in range(8)) for r in range(3))
        pages, ctx, warnings = lay(text)
        self.assertTrue(any("too wide" in w for w in warnings), warnings)
        self.assertTrue(all(p["rules"] == [] for p in pages))
        self.assertIn("|", chars(pages))

    def test_every_character_of_a_table_is_written_exactly_once(self):
        text = table_text(6, columns=3)
        written = chars(lay(text)[0])
        self.assertEqual(sorted(written), sorted(text.replace(" | ", "").replace("\n", "").replace(" ", "")))

    def test_the_same_seed_gives_the_same_pdf_bytes(self):
        def pdf():
            pages, ctx, _ = lay(table_text(8, columns=3) + "\n\nAfter the table.")
            path = Path(tempfile.mkdtemp(dir=_tmp.name)) / "t.pdf"
            render.write_pdf(pages, ctx, path)
            return path.read_bytes()
        self.assertEqual(pdf(), pdf())

    def test_the_table_box_is_drawn_as_vector_lines_in_the_pdf(self):
        pages, ctx, _ = lay(table_text(3, columns=3))
        path = Path(tempfile.mkdtemp(dir=_tmp.name)) / "t.pdf"
        render.write_pdf(pages, ctx, path)
        with pymupdf.open(path) as document:
            drawings = document[0].get_drawings()
        grey = [d for d in drawings if d.get("color") and abs(d["color"][0] - config.TABLE_RULE_GRAY) < 0.01]
        self.assertGreaterEqual(len(grey), 8)


# ---------------------------------------------------------------------------
# render.py: grouping and pagination
# ---------------------------------------------------------------------------

class TestKeepTogether(unittest.TestCase):
    def test_a_heading_is_never_left_alone_at_the_bottom_of_a_page(self):
        rows = rows_per_page("compact")
        text = filler(rows - 1) + "\nSegment summary\nThe body text follows right after its heading."
        for layout, stranded in (("standard", True), ("compact", False)):
            pages, ctx, _ = lay(text, layout=layout) if layout == "compact" else lay(
                filler(rows_per_page("standard") - 1) + "\nSegment summary\nThe body text follows right after its heading.", layout="standard")
            heading_page = next(i for i, p in enumerate(pages) if "Segmentsummary" in page_lines(p))
            body_page = next(i for i, p in enumerate(pages) if any(t.startswith("Thebodytext") for t in page_lines(p)))
            self.assertEqual(heading_page != body_page, stranded, layout)

    def test_a_short_block_of_lines_moves_together_instead_of_splitting(self):
        rows = rows_per_page("compact")
        block = "d = 4.8 + 12.8 + 4.8\nd = 22.4 m\nDisplacement = 22.4 m"
        text = filler(rows - 2) + "\n\n" + block                  # blank + 2 free rows, 3-line block
        pages, ctx, _ = lay(text)
        where = {i for i, p in enumerate(pages) for t in page_lines(p) if t.startswith(("d=", "Displacement"))}
        self.assertEqual(len(where), 1)

    def test_a_long_run_of_lines_is_allowed_to_flow_across_pages(self):
        text = filler(rows_per_page("compact") + 6, "Some words on a line")
        self.assertGreaterEqual(len(lay(text)[0]), 2)
        self.assertEqual(sum(len(p["lines"]) for p in lay(text)[0]), rows_per_page("compact") + 6)

    def test_nothing_is_moved_when_the_group_already_fits(self):
        text = filler(3) + "\n\n" + table_text(2, columns=2)
        pages, _, _ = lay(text)
        self.assertEqual(len(pages), 1)

    def test_moving_a_group_leaves_no_trace_on_the_page_it_left(self):
        rows = rows_per_page("compact")
        text = filler(rows - 2) + "\n\nHeading\n" + table_text(3, columns=2)
        pages, ctx, _ = lay(text)
        self.assertEqual(len(written(pages[0])), rows - 2)                      # only the filler is left on page 1
        self.assertEqual(pages[0]["rules"], [])
        self.assertNotIn("Heading", [line_text(l) for l in pages[0]["lines"]])
        self.assertEqual([line_text(l) for l in written(pages[1])][:2], ["Heading", "AlphaBeta"])

    def test_a_heading_with_a_long_paragraph_only_needs_the_first_lines_to_stay_together(self):
        rows = rows_per_page("compact")
        text = filler(rows - 1) + "\nHeading\n" + " ".join(["wordy"] * 80)
        pages, ctx, _ = lay(text)
        self.assertEqual(len(pages), 2)
        heading_page = next(i for i, p in enumerate(pages) if "Heading" in page_lines(p))
        self.assertEqual(heading_page, 1)


class TestPaginationWithImages(unittest.TestCase):
    def test_an_image_after_a_heading_still_lands_between_those_two_lines(self):
        text = "Intro line.\nGraph of the cart's velocity:\nThe slope is the acceleration.\nMore text here."
        pages, ctx, warnings = lay(text, images=[placement(after_line=2, size="small")])
        (image,) = pages[0]["images"]
        above = [t for l in pages[0]["lines"] if l["baseline"] < image["y"] for t in [line_text(l)]]
        below = [t for l in pages[0]["lines"] if l["baseline"] > image["y"] + image["h"] for t in [line_text(l)]]
        self.assertEqual(above, ["Introline.", "Graphofthecart'svelocity:"])
        self.assertTrue(below[0].startswith("Theslope"))

    def test_images_between_a_table_and_the_text_do_not_overlap_either(self):
        text = "Summary\n" + table_text(3, columns=2) + "\nGraph below:\nThe end of the notes."
        pages, ctx, _ = lay(text, images=[placement(after_line=len(text.split("\n")) - 1, size="medium")])
        for page in pages:
            for image in page["images"]:
                box = (image["x"], image["y"], image["x"] + image["w"], image["y"] + image["h"])
                for line in page["lines"]:
                    for x, item in line["items"]:
                        left, top = render.paste_position(x, line["baseline"], item)
                        self.assertFalse(left < box[2] and box[0] < left + item["image"].width
                                         and top < box[3] and box[1] < top + item["image"].height)

    def test_a_picture_that_does_not_fit_takes_its_one_line_lead_in_with_it_in_compact_layout_too(self):
        rows = rows_per_page("compact")
        text = filler(rows - 2) + "\nFigure 1 shows the graph:"
        pages, ctx, warnings = lay(text, images=[placement(after_line=rows - 1, size="fit")])
        self.assertEqual(len(pages), 2)
        self.assertEqual(line_text(pages[1]["lines"][0]), "Figure1showsthegraph:")
        self.assertTrue(pages[1]["images"])
        self.assertTrue(any("together with the line that introduces it" in w for w in warnings), warnings)

    def test_several_images_and_text_across_pages_keep_their_order_and_never_overlap(self):
        text = "\n\n".join(f"Paragraph {n} of the lab notes goes right here." for n in range(1, 13))
        specs = [placement(after_line=4, size="small"), placement(after_line=12, size="large"), placement(after_line=22, size="medium")]
        pages, ctx, _ = lay(text, images=specs)
        self.assertEqual(sum(len(p["images"]) for p in pages), 3)
        flow = [("t", i, line["baseline"]) for i, p in enumerate(pages) for line in p["lines"]] + \
               [("i", i, img["y"]) for i, p in enumerate(pages) for img in p["images"]]
        flow.sort(key=lambda e: (e[1], e[2]))
        order = "".join(e[0] for e in flow)
        self.assertEqual(order.count("i"), 3)
        for page in pages:
            for image in page["images"]:
                top, bottom = image["y"], image["y"] + image["h"]
                for line in page["lines"]:
                    self.assertFalse(top < line["baseline"] < bottom)           # no text line crosses a picture

    def test_an_image_position_counts_source_lines_even_though_compaction_drops_blank_ones(self):
        text = "Heading\n\nFirst body sentence.\n\nSecond body sentence.\n\nThird body sentence."
        for after in (0, 3, 5, 7):
            pages, ctx, _ = lay(text, images=[placement(after_line=after, size="small")])
            image = pages[0]["images"][0]
            before = sum(1 for l in pages[0]["lines"] if l["baseline"] < image["y"])
            expected = {0: 0, 3: 2, 5: 4, 7: 6}[after]                          # rows above it, blank rows included
            self.assertEqual(before, expected, after)

    def test_image_placement_in_the_default_layout_is_unchanged(self):
        text = "Heading\n\nFirst body sentence.\n\nSecond."
        pages, ctx, _ = lay(text, layout="standard", images=[placement(after_line=3, size="small")])
        image = pages[0]["images"][0]
        self.assertEqual(sum(1 for l in pages[0]["lines"] if l["baseline"] < image["y"]), 3)


# ---------------------------------------------------------------------------
# Command line and the app's logic
# ---------------------------------------------------------------------------

class TestCommandLine(unittest.TestCase):
    def run_cli(self, *extra):
        folder = Path(tempfile.mkdtemp(dir=_tmp.name))
        notes = folder / "n.txt"
        notes.write_text("Summary\n\n" + "Run | Time (s) | Note\n\n1 | 0-6 | fast\n\n2 | 6-14 | slow\n")
        out = folder / "o.pdf"
        with mock.patch.object(config, "GLYPHS_DIR", PROFILE.parent), contextlib.redirect_stdout(io.StringIO()) as printed:
            code = render.main(["--input", str(notes), "--user", "sam", "--output", str(out), "--seed", "2", *extra])
        self.assertEqual(code, 0)
        return out

    def test_compact_is_opt_in_on_the_command_line(self):
        plain, compact = self.run_cli(), self.run_cli("--compact")
        self.assertNotEqual(plain.read_bytes(), compact.read_bytes())
        with pymupdf.open(plain) as a, pymupdf.open(compact) as b:
            self.assertLessEqual(b.page_count, a.page_count)

    def test_inline_tables_flag(self):
        self.assertNotEqual(self.run_cli("--compact").read_bytes(), self.run_cli("--compact", "--inline-tables").read_bytes())


class TestAppLogic(unittest.TestCase):
    def setUp(self):
        import app_core
        self.core = app_core
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        glyphs = Path(self._t.name) / "glyphs"
        fx.make_profile(glyphs, "demo")
        for patch in (mock.patch.object(config, "GLYPHS_DIR", glyphs), mock.patch.object(config, "BASE_DIR", Path(self._t.name)),
                      mock.patch.object(config, "APP_WORKSPACE_ROOT", Path(self._t.name) / "jobs")):
            patch.start()
            self.addCleanup(patch.stop)
        self.workspace = app_core.new_workspace()
        self.text = "Summary\n\nRun | Time (s) | Note\n\n1 | 0-6 | fast\n\n2 | 6-14 | slow\n\n3 | 14-20 | stop"

    def test_the_default_layout_is_none_and_the_fingerprint_is_unchanged(self):
        core = self.core
        self.assertIsNone(core.layout_options())
        self.assertIsNone(core.layout_options(False, True))
        self.assertEqual(core.document_fingerprint(self.text, None, None), core.text_fingerprint(self.text))

    def test_the_compact_choice_changes_the_fingerprint(self):
        core = self.core
        seen = {core.document_fingerprint(self.text), core.document_fingerprint(self.text, None, core.layout_options(True)),
                core.document_fingerprint(self.text, None, core.layout_options(True, True))}
        self.assertEqual(len(seen), 3)

    def test_generate_pdf_uses_the_compact_layout_only_when_asked(self):
        core = self.core
        standard = core.generate_pdf(self.workspace, "demo", self.text, 4)
        compact = core.generate_pdf(self.workspace, "demo", self.text, 4, None, core.layout_options(True))
        self.assertEqual((standard["layout"], compact["layout"]), ("standard", "compact"))
        self.assertLessEqual(compact["page_count"], standard["page_count"])
        self.assertNotEqual(standard["pdf"], compact["pdf"])
        self.assertEqual(standard["pdf"], core.generate_pdf(self.workspace, "demo", self.text, 4, None, None)["pdf"])

    def test_compact_with_pictures_works_through_the_app_function(self):
        core = self.core
        entry = core.make_image_entry(1, "g.png", png((600, 300)), 3, size="small")
        result = core.generate_pdf(self.workspace, "demo", self.text, 4, [entry], core.layout_options(True))
        self.assertEqual((result["images"], result["layout"]), (1, "compact"))


if __name__ == "__main__":
    unittest.main()
