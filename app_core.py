"""Everything the Streamlit app does that is not drawing screens.

app.py only shows things and collects clicks; this module does the work by calling the
existing pipeline (extract.py, spacing.py, slides.py, render.py, template.py). That keeps
it testable without a browser and means no pipeline logic is copied into the app.

Safety rules followed here
  * Uploaded file names are never used as paths. Uploads are saved as upload.pptx /
    upload.pdf inside a fresh, unique job folder.
  * Each job gets its own folder under workspace_root(); jobs cannot overwrite each other.
  * A new handwriting profile is built in a staging folder and copied into glyphs/ only
    after every check passes. An existing profile is never modified or replaced.
  * No shell commands are run; the pipeline is imported and called directly.
  * Messages shown to people have absolute file paths removed (scrub_paths).
"""

import collections
import hashlib
import io
import json
import math
import os
import re
import shutil
import string
import tempfile
import time
import traceback
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

import config
import blocks
import extract
import images as image_tools
import render
import slides
import spacing
import template
from extract import ExtractError

REQUIRED_CHARS = string.ascii_uppercase + string.ascii_lowercase + string.digits
NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
WINDOWS_DEVICES = re.compile(r"con|prn|aux|nul|(com|lpt)[0-9]", re.IGNORECASE)   # Windows cannot make folders with these names
ATTENTION_WORDS = ("picture", "image", "chart", "smartart", "diagram", "no text", "no selectable text",
                   "unreadable", "not extracted", "without reliably", "hidden")

Profile = collections.namedtuple("Profile", "name ready problems")


class AppError(Exception):
    """A problem to show the person, with the step that failed and optional technical details."""

    def __init__(self, message, step=None, details=None):
        super().__init__(message)
        self.message, self.step, self.details = message, step, details


class ProfileNameError(AppError):
    pass


class UploadError(AppError):
    pass


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

def scrub_paths(message):
    """Remove absolute file system paths from a message so people only see file names."""
    text = str(message)
    # Longest first: the project or a job folder may live inside the temp folder.
    # The data folder is listed because its path can contain spaces, which the general pattern below cannot follow.
    folders = {str(config.BASE_DIR), str(data_root()), str(workspace_root()), tempfile.gettempdir()}
    for prefix in sorted(folders, key=len, reverse=True):
        for separator in {os.sep, "/"}:                  # Windows accepts, and some libraries report, both
            text = text.replace(prefix.rstrip("/\\") + separator, "")
    text = re.sub(r"(?<!\w)[A-Za-z]:\\(?:[^\s'\"():,\\]+\\)+([^\s'\"():,\\]+)", r"\1", text)      # C:\folder\file on Windows
    return re.sub(r"(?<![\w.])/(?:[^\s'\"():,]+/)+([^\s'\"():,]+)", r"\1", text)


def as_app_error(error):
    """Any exception as an AppError: expected ones pass through, surprises become a friendly message."""
    if isinstance(error, AppError):
        return error
    return AppError("Something unexpected went wrong. Nothing was saved. If it keeps happening, "
                    "open the technical details below and share them.", details=technical_details(error))


def technical_details(error):
    """Traceback text for a troubleshooting panel (paths are left in, it is for developers)."""
    return "".join(traceback.format_exception(type(error), error, error.__traceback__))


# ---------------------------------------------------------------------------
# The person's own files
# ---------------------------------------------------------------------------

def data_root():
    """Folder that holds the person's own files: the installed app's data folder, or the project folder."""
    return Path(config.DATA_DIR or config.BASE_DIR)


def preferences_path():
    """Where the installed app remembers small choices. None when running from source, which keeps nothing."""
    return Path(config.DATA_DIR) / "preferences.json" if config.DATA_DIR else None


def default_profile(ready):
    """The profile to start with: the one used last (installed app), else "amaya", else the first one."""
    path, last = preferences_path(), None
    if path:
        try:
            last = json.loads(path.read_text(encoding="utf-8")).get("profile")
        except (OSError, ValueError, AttributeError):
            last = None                                      # no choice saved yet, or an unreadable file
    if last in ready:
        return last
    return "amaya" if "amaya" in ready else ready[0]


def remember_profile(name):
    path = preferences_path()
    if path:
        try:
            path.write_text(json.dumps({"profile": name}) + "\n", encoding="utf-8")
        except OSError:
            pass                                             # a convenience only; never stop the work for it


# ---------------------------------------------------------------------------
# Job folders
# ---------------------------------------------------------------------------

def workspace_root():
    root = Path(config.APP_WORKSPACE_ROOT) if config.APP_WORKSPACE_ROOT else Path(tempfile.gettempdir()) / "handwriting_notes_app"
    root.mkdir(parents=True, exist_ok=True)
    return root


def new_workspace():
    """A fresh folder no other job shares."""
    return Path(tempfile.mkdtemp(prefix="job_", dir=workspace_root()))


def cleanup_workspace(path):
    """Delete a job folder, but only if it really is inside the workspace root."""
    if not path:
        return
    target, root = Path(path).resolve(), workspace_root().resolve()
    if target != root and root in target.parents:
        shutil.rmtree(target, ignore_errors=True)


def cleanup_stale_workspaces(max_age_hours=None):
    """Remove job folders left behind by sessions that ended long ago."""
    limit = time.time() - 3600 * (config.APP_STALE_WORKSPACE_HOURS if max_age_hours is None else max_age_hours)
    for child in workspace_root().iterdir():
        if child.name.startswith("job_") and child.is_dir() and child.stat().st_mtime < limit:
            shutil.rmtree(child, ignore_errors=True)


# ---------------------------------------------------------------------------
# Handwriting profiles
# ---------------------------------------------------------------------------

def profile_version(glyph_dir):
    """Template version a profile was made from (1 for profiles that predate the field)."""
    try:
        with open(Path(glyph_dir) / config.GLYPH_METADATA_NAME, encoding="utf-8") as f:
            version = json.load(f)["meta"].get("template_version", 1)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return 1
    return version if version in config.TEMPLATE_VERSIONS else 1


def required_chars(version):
    """Characters a complete profile of this template version must have."""
    return REQUIRED_CHARS + (config.PUNCTUATION_CHARS if version >= 2 else "")


def check_profile(glyph_dir):
    """List of problems that stop a profile folder from being used; an empty list means it is ready."""
    glyph_dir = Path(glyph_dir)
    if not (glyph_dir / config.GLYPH_METADATA_NAME).is_file():
        return ["The glyph metadata file (glyph_metadata.json) is missing. Create this profile again from a completed template."]
    try:
        library = render.load_glyph_library(glyph_dir)
    except ExtractError as error:
        return [scrub_paths(error)]
    problems = []
    missing = [c for c in required_chars(profile_version(glyph_dir)) if c not in library["samples"]]
    if missing:
        problems.append("There are no handwriting samples for: " + " ".join(missing))
    try:
        render.load_style(glyph_dir)
    except ExtractError as error:
        problems.append(scrub_paths(error))
    return problems


def list_profiles():
    """Every folder in glyphs/ as a Profile(name, ready, problems), sorted by name."""
    root = Path(config.GLYPHS_DIR)
    if not root.is_dir():
        return []
    profiles = []
    for child in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        if child.is_dir() and NAME_PATTERN.fullmatch(child.name):
            problems = check_profile(child)
            profiles.append(Profile(child.name, not problems, problems))
    return profiles


def profile_signature():
    """Changes whenever a profile's metadata changes; used by the app to cache list_profiles()."""
    root = Path(config.GLYPHS_DIR)
    if not root.is_dir():
        return (str(root),)
    stamps = [str(root)]
    for child in sorted(root.iterdir()):
        if child.is_dir():
            for name in (config.GLYPH_METADATA_NAME, config.STYLE_NAME):
                path = child / name
                stamps.append((child.name, name, path.stat().st_mtime_ns if path.exists() else None))
    return tuple(stamps)


def profile_directory(name):
    """glyphs/<name> for a profile that exists; refuses names that are not plain profile names."""
    if not NAME_PATTERN.fullmatch(name or ""):
        raise AppError("That is not a valid profile name.")
    path = Path(config.GLYPHS_DIR) / name
    if not path.is_dir():
        raise AppError(f"The handwriting profile '{name}' was not found.")
    return path


def profile_characters(name):
    """Characters a profile has samples for, read from its metadata file."""
    with open(profile_directory(name) / config.GLYPH_METADATA_NAME, encoding="utf-8") as f:
        return {g["char"] for g in json.load(f)["glyphs"]}


def validate_new_profile_name(name):
    """The cleaned name, or ProfileNameError. Names are case-insensitive because macOS is."""
    name = (name or "").strip()
    if not name:
        raise ProfileNameError("Enter a name for the new profile.", step=1)
    if len(name) > config.APP_PROFILE_NAME_MAX or not NAME_PATTERN.fullmatch(name):
        raise ProfileNameError(
            f"Use only letters, digits, '-' and '_' (up to {config.APP_PROFILE_NAME_MAX} characters), "
            "starting with a letter or digit.", step=1)
    if WINDOWS_DEVICES.fullmatch(name):
        raise ProfileNameError(f"Windows does not allow the name '{name}'. Choose a different one.", step=1)
    root = Path(config.GLYPHS_DIR)
    existing = [d.name for d in root.iterdir() if d.is_dir()] if root.is_dir() else []
    clash = next((e for e in existing if e.casefold() == name.casefold()), None)
    if clash:
        raise ProfileNameError(f"A profile called '{clash}' already exists. Profile names are not case-sensitive, "
                               "so choose a different name.", step=1)
    return name


def glyph_preview_png(name):
    """A picture of one sample of every character in a profile, using the metadata to find the files."""
    directory = profile_directory(name)
    with open(directory / config.GLYPH_METADATA_NAME, encoding="utf-8") as f:
        records = json.load(f)["glyphs"]
    first = {}
    for record in records:
        first.setdefault(record["char"], record)
    chars = [c for c in required_chars(2) if c in first]
    columns, cell, label_height = 16, 56, 14
    row_height = cell + label_height
    sheet = Image.new("RGB", (columns * cell, -(-len(chars) // columns) * row_height), "white")
    draw, font = ImageDraw.Draw(sheet), ImageFont.load_default(size=12)
    for index, char in enumerate(chars):
        glyph = Image.open(directory / first[char]["file"]).convert("RGBA")
        glyph.thumbnail((cell - 10, cell - 10), Image.LANCZOS)
        x, y = (index % columns) * cell, (index // columns) * row_height
        sheet.paste(glyph, (x + (cell - glyph.width) // 2, y + (cell - glyph.height) // 2), glyph)
        cx, cy = x + cell / 2, y + cell + label_height / 2 - 2
        if char == "\u2022":                                  # the small default font has no bullet character
            draw.ellipse([cx - 2.5, cy - 2.5, cx + 2.5, cy + 2.5], fill=(60, 60, 60))
        else:
            draw.text((cx, cy), char, fill=(60, 60, 60), font=font, anchor="mm")
    buffer = io.BytesIO()
    sheet.save(buffer, "PNG")
    return buffer.getvalue()


def handwriting_sample(name, text):
    """A few words in a profile's handwriting, as a PNG with black ink on nothing. Returns {"png", "width", "height"}.

    The size is in screen pixels, as large as the words would be on paper.
    """
    pages, ctx, _, _ = render.render_text(text, profile_directory(name), config.APP_DEFAULT_SEED)
    words = render.compose_page(pages[0], ctx)
    words = words.crop(words.getchannel("A").getbbox())
    buffer = io.BytesIO()
    words.save(buffer, "PNG")
    width = round(words.width / config.EXTRACT_DPI * 96)
    return {"png": buffer.getvalue(), "width": width, "height": math.ceil(words.height * width / words.width)}


# ---------------------------------------------------------------------------
# Uploaded slides
# ---------------------------------------------------------------------------

def safe_display_name(filename):
    """A harmless name for showing and for naming downloads. Never used as a file path."""
    name = os.path.basename((filename or "").replace("\\", "/"))
    name = "".join(c for c in name if c.isprintable())
    return name[:80] or "document"


def validate_upload(filename, data):
    """Check an upload before it is processed. Returns "pptx" or "pdf", or raises UploadError."""
    if not filename:
        raise UploadError("Choose a PowerPoint (.pptx) or PDF (.pdf) file first.")
    suffix = os.path.splitext(safe_display_name(filename))[1].lower()
    if suffix == ".ppt":
        raise UploadError("Old .ppt files are not supported. In PowerPoint choose File > Save As > .pptx, then upload that.")
    if suffix not in config.APP_ALLOWED_UPLOADS:
        shown = suffix or "this kind of"
        raise UploadError(f"'{shown}' files are not supported. Upload a PowerPoint (.pptx) or a text-based PDF (.pdf).")
    if not data:
        raise UploadError("The file is empty. Choose a different file.")
    if len(data) > config.APP_MAX_UPLOAD_MB * 1024 * 1024:
        raise UploadError(f"The file is larger than {config.APP_MAX_UPLOAD_MB} MB.")
    kind = suffix[1:]
    header_ok = data[:2] == b"PK" if kind == "pptx" else b"%PDF" in data[:1024]
    if not header_ok:
        raise UploadError(f"This does not look like a real .{kind} file (its contents are not in that format). "
                          "It may be damaged or renamed from another type.")
    return kind


def collect_warnings(document):
    """Warnings from the extractor as a list of {"level": "attention"|"info", "message": str}.

    "attention" is for anything that probably means text is missing (pictures, charts,
    SmartArt, pages without text), so the screen can show it prominently.
    """
    label = "Slide" if document["source"]["format"] == "pptx" else "Page"
    found = []
    for slide in document["slides"]:
        for warning in slide["warnings"]:
            found.append((f"{label} {slide['number']}: {warning}", warning))
    for warning in document["warnings"]:
        found.append((warning, warning))
    return [{"level": "attention" if any(w in raw.lower() for w in ATTENTION_WORDS) else "info", "message": message}
            for message, raw in found]


_NUMBERED = re.compile(r"^(?:Slide|Page) (\d+): (.*)$", re.S)


def describe_numbers(numbers, unit):
    """[1, 2, 3, 7] -> 'slides 1-3, 7'. `unit` is 'slides' or 'pages'."""
    if not numbers:
        return ""
    runs, start, previous = [], numbers[0], numbers[0]
    for number in numbers[1:] + [None]:
        if number is not None and number == previous + 1:
            previous = number
            continue
        runs.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = number
    return (unit[:-1] if len(numbers) == 1 else unit) + " " + ", ".join(runs)


def summarize_warnings(warnings, unit):
    """Merge repeated slide/page warnings: one entry per distinct message, with the slides it applies to.

    Returns {"attention": [{"message", "where"}], "attention_where": str, "notes": [...]}; "where" is e.g.
    'slides 1, 4' (empty for warnings about the whole document).
    """
    groups = {"attention": {}, "info": {}}
    for warning in warnings:
        match = _NUMBERED.match(warning["message"])
        message, number = (match.group(2), int(match.group(1))) if match else (warning["message"], None)
        entry = groups[warning["level"]].setdefault(message, [])
        if number is not None and number not in entry:
            entry.append(number)
    def listing(group):
        return [{"message": m, "where": describe_numbers(sorted(n), unit)} for m, n in group.items()]
    every = sorted({n for numbers in groups["attention"].values() for n in numbers})
    return {"attention": listing(groups["attention"]), "attention_where": describe_numbers(every, unit),
            "notes": listing(groups["info"])}


OWN_TEXT = "text"                                            # extraction["kind"] when the person writes their own text


def own_text_document():
    """What extract_notes() returns, for text the person types or pastes instead of uploading a file."""
    summary = {"slides": 0, "slides_with_text": 0, "elements": 0}
    return {"kind": OWN_TEXT, "display_name": "My notes", "document": {"summary": summary}, "notes_text": "",
            "warnings": [], "sha256": None}


def extract_notes(workspace, filename, data):
    """Read an uploaded .pptx/.pdf with slides.py. Returns a dict for the review screen."""
    kind = validate_upload(filename, data)
    path = Path(workspace) / f"upload.{kind}"          # the uploaded name is never used as a path
    path.write_bytes(data)
    try:
        document = slides.extract_document(str(path))
    except ExtractError as error:
        name = safe_display_name(filename)              # people know their own file name, not the temporary one
        if error.__cause__:                             # the file itself did not open: say so without the internal reason
            raise AppError(f"{name} could not be opened. It may be damaged, or saved in an older format.",
                           step="Reading the document", details=technical_details(error))
        raise AppError(scrub_paths(str(error).replace(str(path), name)), step="Reading the document")
    except Exception as error:                          # a damaged file can fail in many ways
        raise AppError("The document could not be read. It may be damaged or in an unusual format.",
                       step="Reading the document", details=technical_details(error))
    display = safe_display_name(filename)
    document["source"]["file"] = display                # keep the temporary path out of everything shown
    document["source"]["path"] = display
    notes = slides.to_notes_text(document)
    slides.write_text(Path(workspace) / "notes.txt", notes)
    slides.write_text(Path(workspace) / "notes.json", json.dumps(document, indent=2) + "\n")
    return {"kind": kind, "display_name": display, "document": document, "notes_text": notes,
            "warnings": collect_warnings(document), "sha256": hashlib.sha256(data).hexdigest()}


# ---------------------------------------------------------------------------
# Making the handwritten PDF
# ---------------------------------------------------------------------------

def writable_text(text, available=()):
    """The text as it will be written: characters no profile has (é, →, ²) become plain ones, line by line.

    Returns (text, warnings). Plain text comes back exactly as it went in.
    """
    keep = render.BULLET if render.BULLET in available else ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    plain, unknown = slides.plain_characters(text, keep=keep)
    changed = sorted({c for c in text if ord(c) > 126 and c not in keep and c not in unknown
                      and c not in config.TYPOGRAPHIC_REPLACEMENTS and not c.isspace() and not slides.is_invisible(c)})
    warnings = []
    if changed:
        # Shown the way they come out after a letter, because an exponent (x² -> x^2) depends on what is before it.
        shown = ", ".join(f"{c} as {slides.plain_characters('x' + c)[0][1:].strip()}" for c in changed[:12])
        warnings.append(f"Some characters are replaced with plain ones that can be written: {shown}"
                        + (f" and {len(changed) - 12} more." if len(changed) > 12 else "."))
    if unknown:
        warnings.append("Some characters cannot be written and are replaced with '?': " + " ".join(sorted(unknown)))
    return plain, warnings


def check_text(text, profile_name):
    """Can this text be written with this profile? Returns {"ok", "errors", "warnings"}."""
    errors, warnings = [], []
    if not (text or "").strip():
        return {"ok": False, "errors": ["There is no text to write. Type or paste some text."], "warnings": []}
    available = set()
    if profile_name:
        try:
            available = profile_characters(profile_name)
        except (AppError, OSError, KeyError, ValueError):
            available = set()
    normalized, notes = writable_text(text, available)
    warnings.extend(notes)
    if profile_name:
        missing = sorted({c for c in normalized if c.isalnum() and c not in available})
        if missing:
            errors.append("This profile has no handwriting for: " + " ".join(missing))
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def text_fingerprint(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def layout_options(compact=False, inline_tables=False):
    """The layout choice as the pipeline wants it: None for the default layout, else a small dict."""
    return {"compact": True, "inline_tables": bool(inline_tables)} if compact else None


def document_fingerprint(text, images=None, layout=None):
    """Identifies the text, its pictures with their settings, and the layout choice. Equal to
    text_fingerprint(text) when there are no pictures and the default layout is used, so a PDF made from
    text alone is recognised exactly as before."""
    if layout and layout.get("compact"):
        text = text + "\n\0layout\0" + json.dumps(layout, sort_keys=True)
    if not images:
        return text_fingerprint(text)
    parts = [{"sha": image["sha256"], **{k: v for k, v in sorted(image.items())
                                          if k not in ("data", "sha256", "id", "name")}} for image in images]
    return text_fingerprint(text + "\n\0images\0\n" + json.dumps(parts, sort_keys=True))


def generate_pdf(workspace, profile_name, text, seed, images=None, layout=None):
    """Render the REVIEWED text (and its pictures, if any) with render.py. Returns the PDF bytes and facts about it.

    `images` is the list of image entries from this module's image functions (settings plus the file bytes).
    `layout` is None (the default layout, unchanged) or layout_options(...) for the compact layout.
    """
    directory = profile_directory(profile_name)
    problems = check_profile(directory)
    if problems:
        raise AppError(f"The profile '{profile_name}' cannot be used yet: {problems[0]}", step="Checking the handwriting profile")
    verdict = check_text(text, profile_name)
    if not verdict["ok"]:
        raise AppError(verdict["errors"][0], step="Checking the text")
    fingerprint = document_fingerprint(text, images, layout)
    text, _ = writable_text(text, profile_characters(profile_name))
    # macOS empties old temporary folders, so a window left open for days can lose its job folder.
    Path(workspace).mkdir(parents=True, exist_ok=True)
    try:
        if layout and layout.get("compact"):
            pages, ctx, warnings, normalized = render.render_text(
                text, directory, seed, images or None, layout="compact",
                table_style="inline" if layout.get("inline_tables") else "grid")
        elif images:
            pages, ctx, warnings, normalized = render.render_text(text, directory, seed, images)
        else:
            pages, ctx, warnings, normalized = render.render_text(text, directory, seed)
        path = Path(workspace) / "notes_pages.pdf"           # one name: the pages are rewritten with every edit
        render.write_pdf(pages, ctx, path)
    except ExtractError as error:
        raise AppError(scrub_paths(error), step="Rendering handwritten pages")
    data = path.read_bytes()
    with pymupdf.open(stream=data, filetype="pdf") as document:
        sizes = {(round(p.rect.width, 2), round(p.rect.height, 2)) for p in document}
        count = document.page_count
    if sizes != {(float(config.PAGE_WIDTH), float(config.PAGE_HEIGHT))}:
        raise AppError("The generated PDF has the wrong page size, so it was not offered for download.",
                       step="Preparing the preview", details=str(sizes))
    return {"pdf": data, "page_count": count, "seed": seed, "profile": profile_name,
            "text_hash": fingerprint, "warnings": verdict["warnings"] + warnings,
            "characters": sum(len(line["items"]) for page in pages for line in page["lines"]),
            "images": ctx["images_placed"], "layout": "compact" if layout and layout.get("compact") else "standard"}


# ---------------------------------------------------------------------------
# Images in the document
# ---------------------------------------------------------------------------

_decoded = collections.OrderedDict()           # sha256 -> decoded image, so a screen redraw does not decode again


def remember_decoded(loaded):
    """Keep a decoded picture for the next redraw (the 8 most recent; they are large)."""
    _decoded[loaded["sha256"]] = loaded
    _decoded.move_to_end(loaded["sha256"])
    while len(_decoded) > 8:
        _decoded.popitem(last=False)


def decode_image(entry):
    """The decoded picture for an image entry (cached)."""
    loaded = _decoded.get(entry["sha256"]) or image_tools.load_image(entry["data"])
    remember_decoded(loaded)
    return loaded


def picture_preview(loaded):
    """PNG for the screen, made once per picture and kept with it."""
    if "preview" not in loaded:
        loaded["preview"] = image_tools.preview_png(loaded)
    return loaded["preview"]


def check_image_upload(filename, data):
    """Decode an uploaded picture. Returns the decoded image dict (images.load_image) or raises AppError."""
    suffix = os.path.splitext(safe_display_name(filename))[1].lower().lstrip(".")
    if not filename:
        raise UploadError("Choose a picture (PNG, JPG or WEBP) first.")
    if suffix and suffix not in config.APP_ALLOWED_IMAGE_TYPES:
        raise UploadError(f"'.{suffix}' pictures are not supported. Use PNG, JPG or WEBP.")
    known = _decoded.get(hashlib.sha256(data).hexdigest())   # a waiting upload is checked again on every screen redraw
    if known:
        return known
    try:
        loaded = image_tools.load_image(data)
        remember_decoded(loaded)
        return loaded
    except image_tools.ImageError as error:
        raise UploadError(str(error), step="Reading the image")
    except Exception as error:
        raise UploadError("This image could not be read.", step="Reading the image", details=technical_details(error))


def check_image_budget(entries, new_bytes, replacing=None):
    """Refuse a picture that would take the document past the total size limit (the pictures live in memory).

    `replacing` is the entry whose bytes the new picture would take the place of."""
    used = sum(len(e["data"]) for e in entries if e is not replacing and e.get("id") != (replacing or {}).get("id"))
    if used + new_bytes > config.APP_MAX_IMAGES_TOTAL_MB * 1024 * 1024:
        raise UploadError(f"The pictures in this document would be larger than {config.APP_MAX_IMAGES_TOTAL_MB} MB "
                          "together. Remove a picture or use smaller files.", step="Adding the image")


def make_image_entry(entry_id, filename, data, after_line, **settings):
    """One picture in the document: its settings, its place in the text, and its file bytes.

    Raises UploadError if the picture cannot be used.
    """
    loaded = check_image_upload(filename, data)
    entry = image_tools.new_placement(name=safe_display_name(filename), after_line=after_line, **settings)
    entry.update(id=entry_id, data=data, sha256=loaded["sha256"])
    return entry


def replace_image_data(entry, filename, data):
    """The same placement with a different picture (new bytes, new name); the settings are kept."""
    loaded = check_image_upload(filename, data)
    replaced = dict(entry, data=data, sha256=loaded["sha256"], name=safe_display_name(filename))
    return replaced


def image_report(entry):
    """Size, lines used and warnings for one picture, from images.describe(). Never raises for a valid entry."""
    return image_tools.describe(decode_image(entry), entry)


def anchor_choices(text):
    """[(after_line, label)] for every spot an image can go: the very top, and after each line of the text."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    choices = [(0, "At the very top")]
    for number, line in enumerate(lines, start=1):
        snippet = " ".join(line.split())
        snippet = (snippet[:46] + "…") if len(snippet) > 47 else snippet
        choices.append((number, f"After line {number}: {snippet}" if snippet else f"After line {number} (blank)"))
    return choices


def clamp_anchors(images, text):
    """Images whose spot is beyond the end of the (edited) text are moved to the end. Returns the number moved."""
    last = len((text or "").replace("\r\n", "\n").split("\n"))
    moved = 0
    for image in images:
        if image["after_line"] > last:
            image["after_line"] = last
            moved += 1
    return moved


def render_preview(pdf_bytes, page_index, dpi=None):
    """PNG bytes of one page of a PDF (0-based), at preview resolution."""
    scale = (dpi or config.APP_PREVIEW_DPI) / 72
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as document:
        if not 0 <= page_index < document.page_count:
            raise AppError("That page does not exist.")
        return document[page_index].get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")


def download_name(display_name):
    stem = os.path.splitext(safe_display_name(display_name))[0]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._") or "notes"
    return f"{stem}_handwritten.pdf"


# ---------------------------------------------------------------------------
# Creating a handwriting profile
# ---------------------------------------------------------------------------

PROFILE_STEPS = ["Check the profile name", "Check the uploaded PDF", "Extract the handwriting samples",
                 "Measure spacing from the sample sentence", "Validate the profile", "Save the profile"]


def template_pdf_bytes():
    """The blank template to download: the existing template.pdf, or one made with template.py."""
    if Path(config.TEMPLATE_PDF).is_file():
        data = Path(config.TEMPLATE_PDF).read_bytes()
        try:
            if pymupdf.open(stream=data, filetype="pdf").page_count == len(config.PAGES):   # must be the newest version
                return data
        except Exception:
            pass
    workspace = new_workspace()
    try:
        path = workspace / "template.pdf"
        template.write_pdf(template.build_layout(), path)
        return path.read_bytes()
    finally:
        cleanup_workspace(workspace)


def unique_sample_name(name):
    """File name for keeping the uploaded template in samples/ without touching an existing file."""
    folder = data_root() / "samples"
    taken = {p.name.casefold() for p in folder.iterdir()} if folder.is_dir() else set()
    candidate, number = f"{name}.pdf", 2
    while candidate.casefold() in taken:
        candidate, number = f"{name}_{number}.pdf", number + 1
    return candidate


def create_profile(name, pdf_bytes, workspace, progress=None):
    """Build a handwriting profile from a completed template PDF.

    Calls progress(step_number, label) as each of PROFILE_STEPS starts. On failure raises
    AppError whose .step says which step failed; glyphs/ is only touched in the last step.
    """
    def start(number):
        if progress:
            progress(number, PROFILE_STEPS[number - 1])

    def fail(number, message, error=None):
        details = technical_details(error) if error is not None else None
        return AppError(message, step=f"Step {number}: {PROFILE_STEPS[number - 1]}", details=details)

    start(1)
    try:
        name = validate_new_profile_name(name)
    except ProfileNameError as error:
        raise fail(1, error.message)

    start(2)
    try:
        validate_upload("completed_template.pdf", pdf_bytes)
        upload = Path(workspace) / "completed_template.pdf"
        upload.write_bytes(pdf_bytes)
        document = extract.open_pdf(upload)
        layout_path = extract.layout_path_for_pdf(document)     # V1 or V2 by page count, never mixed
        if not layout_path.is_file():
            raise AppError("The template layout file (template_layout.json) is missing. Run template.py first.")
        layout = extract.load_layout(layout_path)
        extract.validate_pdf(document, layout)
    except UploadError as error:
        raise fail(2, error.message)
    except (AppError, ExtractError) as error:
        message = error.message if isinstance(error, AppError) else scrub_paths(error)
        raise fail(2, f"This does not look like the completed template. {message}")

    sample_name = unique_sample_name(name)
    label = f"samples/{sample_name}"
    staging = Path(workspace) / "staging" / name

    start(3)
    try:
        metadata, extract_warnings = extract.extract_to_directory(upload, layout_path, staging, source_label=label)
    except ExtractError as error:
        raise fail(3, scrub_paths(error))
    except Exception as error:
        raise fail(3, "Extracting the handwriting failed unexpectedly.", error)
    if metadata["missing"]:
        names = ", ".join(f"{m['char']} (box {m['sample']})" for m in metadata["missing"][:12])
        more = "" if len(metadata["missing"]) <= 12 else f" and {len(metadata['missing']) - 12} more"
        raise fail(3, f"{len(metadata['missing'])} writing boxes are empty: {names}{more}. "
                      "Fill in every box with a dark pen, export the PDF again and upload it.")

    start(4)
    try:
        style, _, _, _ = spacing.build_style_from_pdf(upload, layout_path, name, staging, source_label=label)
        spacing.write_json_atomic(staging / config.STYLE_NAME, style)
    except ExtractError as error:
        raise fail(4, f"The sample sentence on page 3 could not be measured: {scrub_paths(error)}")
    except Exception as error:
        raise fail(4, "Measuring the handwriting spacing failed unexpectedly.", error)

    start(5)
    problems = check_profile(staging)
    if problems or metadata["meta"]["extracted_samples"] != metadata["meta"]["expected_samples"]:
        raise fail(5, "The profile is not complete: " + "; ".join(problems or ["not every sample was extracted"]))

    start(6)
    target = Path(config.GLYPHS_DIR) / name
    created = False
    try:
        validate_new_profile_name(name)                      # check again, just before writing
        Path(config.GLYPHS_DIR).mkdir(parents=True, exist_ok=True)
        shutil.copytree(staging, target)                     # fails if the folder already exists
        created = True
        samples = data_root() / "samples"
        samples.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(upload, samples / sample_name)       # keep the source PDF, as the other profiles do
        problems = check_profile(target)
        if problems:
            raise AppError("; ".join(problems))
    except Exception as error:
        if created:
            shutil.rmtree(target, ignore_errors=True)        # never leave a half-made profile behind
            (data_root() / "samples" / sample_name).unlink(missing_ok=True)
        message = error.message if isinstance(error, AppError) else "The profile could not be saved."
        raise fail(6, message, None if isinstance(error, AppError) else error)

    return {"name": name, "samples": metadata["meta"]["extracted_samples"], "expected": metadata["meta"]["expected_samples"],
            "template_version": metadata["meta"]["template_version"], "style": style,
            "warnings": extract_warnings + style["warnings"], "sample_file": sample_name}
