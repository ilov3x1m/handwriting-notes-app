"""Structure of the notes text for the compact layout: tables, labels, groups, one-line records.

The notes text is plain lines. This module reads structure out of it WITHOUT changing the text, so the
editor in the app still shows exactly what will be written. render.py uses the result only when a document
is rendered with layout="compact"; the default layout never calls into this module.

What it recognises
  table    Two or more lines whose cells are separated by " | " (what slides.py writes for a table row),
           with the same number of cells. A single blank line between rows is ignored, because the notes
           text puts a blank line between every element. If the first row has no digits and a later row
           does, it is the header.
  label    A short line (config.COMPACT_LABEL_MAX_WORDS words) that does not end like a sentence and is not
           a list item: a heading, a title, "Table 1. Cart data". Labels belong to what follows them.
  lead-in  A line ending in ":".  It belongs to what follows it, too.

What compaction does (compact())
  * Drops the blank line after a label or lead-in, so a heading stays with its content.
  * Collapses runs of blank lines to one, and removes them at the start and end.
  * Keeps one blank line between ordinary paragraphs.

What grouping does (group())
  * A run of at most config.COMPACT_GROUP_MAX_LINES consecutive lines (or a label plus the table or line it
    introduces) becomes one unit the layout tries to keep on a single page.

inline_record() writes one table row as one line using its column headings, for example
  Segment | Time (s) | Velocity (m/s) | Motion   +   1 | 0-6 | 0 -> 1.6 | Acceleration (+)
  ->  Segment 1 (0-6 s): 0 -> 1.6 m/s - Acceleration (+)
"""

import re

import config

SEPARATOR = " | "
LIST_MARKER = re.compile(r"^\s*(?:[*•-]|\d{1,3}[.)]|[a-zA-Z][.)])\s")
HEADER_UNIT = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*$")


# ---------------------------------------------------------------------------
# Reading one line
# ---------------------------------------------------------------------------

def table_cells(line):
    """The cells of a pipe-separated table row, or None if the line is not one."""
    if SEPARATOR not in line or LIST_MARKER.match(line) or line != line.lstrip(" "):
        return None
    cells = [cell.strip() for cell in line.split(SEPARATOR)]
    if len(cells) < config.TABLE_MIN_COLUMNS or not all(cells):
        return None
    return cells


def is_label(line):
    """A heading-like line: short, not a sentence, not a list item, not a table row.

    A line that ends in ":" counts (it introduces what follows); one that ends in . ! or ? does not."""
    text = line.strip()
    if not text or LIST_MARKER.match(line) or SEPARATOR in text:
        return False
    return len(text.split()) <= config.COMPACT_LABEL_MAX_WORDS and text[-1] not in ".!?"


def is_lead_in(line):
    """A line ending in ':' introduces what follows (a table, a formula, a list)."""
    return line.strip().endswith(":") and not LIST_MARKER.match(line)


# ---------------------------------------------------------------------------
# Reading all lines
# ---------------------------------------------------------------------------

def _has_digit(cells):
    return any(any(ch.isdigit() for ch in cell) for cell in cells)


def looks_like_header(rows):
    """First row is a header when it has no digits and some later row does."""
    return len(rows) > 1 and not _has_digit(rows[0]) and any(_has_digit(row) for row in rows[1:])


def analyze(lines):
    """Entries in order, each covering whole source lines (0-based, inclusive):

      {"kind": "blank", "first", "last"}
      {"kind": "text",  "first", "last", "text": line}
      {"kind": "table", "first", "last", "rows": [[cell, ...], ...], "header": bool}

    A table is a run of pipe rows with the same number of cells, optionally separated by single blank lines.
    """
    entries, index = [], 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            start = index
            while index < len(lines) and not lines[index].strip():
                index += 1
            entries.append({"kind": "blank", "first": start, "last": index - 1})
            continue
        cells = table_cells(line)
        if cells is not None:
            rows, last, scan = [cells], index, index + 1
            while True:
                probe = scan + 1 if scan < len(lines) and not lines[scan].strip() else scan   # allow ONE blank line
                if probe >= len(lines) or not lines[probe].strip():
                    break
                again = table_cells(lines[probe])
                if again is None or len(again) != len(cells):
                    break
                rows.append(again)
                last, scan = probe, probe + 1
            if len(rows) >= config.TABLE_MIN_ROWS:
                entries.append({"kind": "table", "first": index, "last": last, "rows": rows,
                                "header": looks_like_header(rows)})
                index = last + 1
                continue
        entries.append({"kind": "text", "first": index, "last": index, "text": line})
        index += 1
    return entries


def has_tables(text):
    """Does this notes text contain a table? (The app uses it to suggest the compact layout.)"""
    return any(e["kind"] == "table" for e in analyze(text.replace("\r\n", "\n").split("\n")))


# ---------------------------------------------------------------------------
# Compaction and grouping
# ---------------------------------------------------------------------------

def _belongs_to_next(entry):
    return entry["kind"] == "text" and (is_label(entry["text"]) or is_lead_in(entry["text"]))


def compact(entries):
    """The entries with unneeded blank lines removed (see the module docstring).

    Nothing is lost: a removed blank line is absorbed into a neighbouring entry (its "last"/"first" grows), so
    the source-line bookkeeping that image positions rely on stays exact. `entries` is not changed.
    """
    result, carry = [], None
    for position, entry in enumerate(entries):
        if entry["kind"] != "blank":
            kept = dict(entry)
            if carry is not None:
                kept["first"], carry = carry, None
            result.append(kept)
            continue
        before = result[-1] if result else None
        if before is None:                                  # blank lines at the very start
            carry = entry["first"] if carry is None else carry
        elif position + 1 >= len(entries) or _belongs_to_next(before):
            before["last"] = entry["last"]                  # at the end, or after a heading / lead-in
        else:
            keep = dict(entry)
            keep["count"] = 1                               # however many blank lines there were, keep one
            result.append(keep)
    return result


def _rows(entry):
    return len(entry["rows"]) if entry["kind"] == "table" else 1


def group(entries):
    """Wrap entries in keep-together groups: [{"kind": "group", "items": [...], "mode": "all"|"start"}, ...].

    "all"   the whole group should sit on one page if it can (a short run of lines, a table with the label
            above it).
    "start" a label and the first line of what it introduces must share a page; the rest may flow on.
    Blank entries stay between groups. A run of at most config.COMPACT_GROUP_MAX_LINES lines is one group. In a
    longer run, every table becomes a group (with up to three labels just above it) and every label becomes a
    group with the line after it, wherever in the run they are; other lines flow freely.
    """
    output, run = [], []

    def make(items, mode):
        return {"kind": "group", "items": items, "mode": mode, "first": items[0]["first"], "last": items[-1]["last"]}

    def flush():
        nonlocal run
        if not run:
            return
        if sum(_rows(e) for e in run) <= config.COMPACT_GROUP_MAX_LINES:
            output.append(make(run, "all"))
        else:
            position = 0
            while position < len(run):
                end = position
                while end < len(run) - 1 and end - position < 3 and _belongs_to_next(run[end]):
                    end += 1                                  # up to three labels, then what they introduce
                if end > position or run[end]["kind"] == "table":
                    items = run[position:end + 1]
                    output.append(make(items, "all" if run[end]["kind"] == "table" else "start"))
                    position = end + 1
                else:
                    output.append(run[position])
                    position += 1
        run = []

    for entry in entries:
        if entry["kind"] == "blank":
            flush()
            output.append(entry)
        else:
            run.append(entry)
    flush()
    return output


# ---------------------------------------------------------------------------
# One table row as one line
# ---------------------------------------------------------------------------

def split_unit(heading):
    """('Time', 's') for 'Time (s)'; (heading, '') when there is no unit."""
    match = HEADER_UNIT.match(heading)
    return (match.group(1).strip(), match.group(2).strip()) if match else (heading.strip(), "")


def _with_unit(cell, unit):
    """Append a column's unit to a numeric-looking cell that does not already carry one."""
    if unit and any(ch.isdigit() for ch in cell) and unit not in cell:
        return f"{cell} {unit}"
    return cell


def inline_record(headers, cells):
    """One data row as a single line, using the column headings. See the module docstring for the shape.

    The first column labels the row ("Segment 1"); with four or more columns the second is the detail in
    parentheses; the numeric middle columns follow a colon with their units; a last column of plain text
    comes after a dash.
    """
    names = [split_unit(h) for h in headers]
    label = f"{names[0][0]} {cells[0]}".strip()
    count = len(cells)
    last_is_text = count >= 3 and not _has_digit([cells[-1]]) and not names[-1][1]
    middle_end = count - 1 if last_is_text else count
    detail_index = 1 if count >= 4 else None
    value_start = 2 if detail_index else 1
    values = [_with_unit(cells[i], names[i][1]) for i in range(value_start, middle_end)]
    text = label
    if detail_index:
        text += f" ({_with_unit(cells[1], names[1][1])})"
    if values:
        text += ": " + ", ".join(values)
    if last_is_text:
        text += (" - " if values else ": ") + cells[-1]
    return text
