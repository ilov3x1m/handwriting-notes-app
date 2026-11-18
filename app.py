"""Streamlit app: make handwritten notes from slides, and create handwriting profiles.

Start it with:   streamlit run app.py

This file only draws screens and reacts to clicks. The real work (reading slides, checking
profiles, rendering, building a profile) is done by app_core.py, which calls the existing
pipeline: slides.py, render.py, extract.py, spacing.py and template.py.
"""

import hashlib
from pathlib import Path

import streamlit as st

import app_core as core
import blocks
import config
import images as image_tools

st.set_page_config(page_title="Handwritten Notes", page_icon=str(Path(__file__).with_name("icon.png")), layout="wide", initial_sidebar_state="collapsed")

# Theme colours come from .streamlit/config.toml. In dark mode the accent is a light blue, so primary
# buttons need dark text on it (Streamlit's default white text gives only ~2:1 contrast there).
st.markdown(
    "<style>@media (prefers-color-scheme: dark) {"
    " button[data-testid^='stBaseButton-primary'], button[data-testid^='stBaseButton-primary'] * "
    "{ color: #14171C !important; } }"
    # Streamlit fades captions to ~3.9:1 on the light paper colour; use the theme's secondary text colours instead.
    " [data-testid='stCaptionContainer'], [data-testid='stImageCaption'], [data-testid='stFileChip'] div div:last-child { color: #5B6675 !important; opacity: 1 !important; }"
    " @media (prefers-color-scheme: dark) { [data-testid='stCaptionContainer'], [data-testid='stImageCaption'], [data-testid='stFileChip'] div div:last-child "
    "{ color: #A3ABB8 !important; } }"
    # Pill-shaped buttons (round icon buttons); secondary buttons get a soft neutral grey fill.
    " button[data-testid^='stBaseButton-'] { border-radius: 999px; }"
    " button[data-testid='stBaseButton-secondary'] { background-color: #EEEDEA; }"
    " @media (prefers-color-scheme: dark) { button[data-testid='stBaseButton-secondary'] { background-color: #252A32; } }"
    # A fixed-width font makes bullet markers and indentation in the extracted text easy to review.
    " div[data-testid='stTextArea'] textarea { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }"
    "</style>",
    unsafe_allow_html=True)

PAGE_NOTES = "Make handwritten notes"
PAGE_PROFILE = "Create a handwriting profile"
CONFIRM_REPLACE = "Replace my edits and extract again"
CONFIRM_KEEP = "Keep my edits"

# Streamlit forgets the value of any widget that is not drawn during a run, for example the editor,
# the seed and the profile choice while the OTHER screen is showing. These widget values are copied
# into ordinary session keys ("kept_<key>") at the end of every run and put back when they are missing.
REMEMBERED_WIDGETS = ("notes_text", "seed", "profile_choice", "preview_page", "profile_name", "compact_layout", "inline_tables")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

@st.cache_data(show_spinner=False)
def cached_profiles(signature):
    """Profile list, re-checked only when a profile's files change (signature)."""
    return core.list_profiles()


@st.cache_data(show_spinner=False, max_entries=60)
def cached_preview(pdf_key, page_index, _pdf_bytes):
    return core.render_preview(_pdf_bytes, page_index)


def start_state():
    defaults = {"workspace": None, "extraction": None, "source_sha": None, "result": None,
                "busy": False, "created": None, "cleaned": False,
                "confirm_reextract": False, "profile_file": None,
                "notes_uploader_shown": False, "profile_uploader_shown": False,
                "notes_upload_had_file": False, "profile_upload_had_file": False,
                "images": [], "image_counter": 0, "image_uploader_n": 0}
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)
    if not st.session_state["cleaned"]:
        core.cleanup_stale_workspaces()
        st.session_state["cleaned"] = True


def confirm_replace():
    st.session_state.update(confirm_reextract=False, replace_confirmed=True)


def keep_edits():
    st.session_state["confirm_reextract"] = False


def restore_widgets():
    """Put back widget values Streamlit dropped while the other screen was showing."""
    for key in REMEMBERED_WIDGETS:
        kept = st.session_state.get("kept_" + key)
        if key not in st.session_state and kept is not None:
            st.session_state[key] = kept


def remember_widgets():
    for key in REMEMBERED_WIDGETS:
        if key in st.session_state:
            st.session_state["kept_" + key] = st.session_state[key]


def plain(text):
    """Text without line-ending or trailing-space differences, for deciding whether it was edited."""
    return (text or "").replace("\r\n", "\n").rstrip()


def has_edits():
    """Has the person changed the extracted text? (Re-extracting would throw their changes away.)"""
    extraction = st.session_state["extraction"]
    if not extraction:
        return False
    current = st.session_state.get("notes_text", extraction["notes_text"])
    return plain(current) != plain(extraction["notes_text"])


def current_layout():
    """The layout choice as app_core wants it (None = the default layout)."""
    return core.layout_options(st.session_state.get("compact_layout", False), st.session_state.get("inline_tables", False))


def show_error(error, headline="Something went wrong"):
    """An error the person can act on, with technical details tucked away."""
    where = f" ({error.step})" if getattr(error, "step", None) else ""
    st.error(f"**{headline}{where}.** {getattr(error, 'message', str(error))}")
    details = getattr(error, "details", None)
    if details:
        with st.expander("Technical details (for troubleshooting)"):
            st.code(details)


def reset_job():
    """Forget the current document, its text and its result, and delete its temporary folder."""
    core.cleanup_workspace(st.session_state["workspace"])
    st.session_state.update(workspace=None, extraction=None, source_sha=None, result=None, confirm_reextract=False,
                            images=[], image_uploader_n=st.session_state.get("image_uploader_n", 0) + 1)
    for key in ("notes_text", "preview_page"):
        st.session_state.pop(key, None)
        st.session_state.pop("kept_" + key, None)


def replace_job(workspace, extraction, sha):
    """Swap in a freshly extracted document. The old folder is only deleted now that the new one worked."""
    old_workspace = st.session_state["workspace"]
    st.session_state.update(workspace=workspace, extraction=extraction, source_sha=sha, result=None,
                            confirm_reextract=False)
    st.session_state["notes_text"] = extraction["notes_text"]
    st.session_state["kept_notes_text"] = extraction["notes_text"]
    # A document with a table is laid out compactly unless the person turns it off; others keep the default layout.
    st.session_state["compact_layout"] = st.session_state["kept_compact_layout"] = blocks.has_tables(extraction["notes_text"])
    for key in ("preview_page", "kept_preview_page"):
        st.session_state.pop(key, None)
    core.cleanup_workspace(old_workspace)


def show_stage(slot, step, total, label):
    """One-line progress bar saying where the person is in the current workflow."""
    slot.progress(step / total, text=f"Step {step} of {total}: {label}")


def step_progress(container):
    """Progress callback that writes 'Step n of 6' lines into a status box."""
    def show(number, label):
        container.write(f"Step {number} of {len(core.PROFILE_STEPS)}: {label}...")
    return show


# ---------------------------------------------------------------------------
# Screen 1: make handwritten notes
# ---------------------------------------------------------------------------

def choose_profile():
    st.subheader("1. Choose your handwriting")
    profiles = cached_profiles(core.profile_signature())
    ready = [p.name for p in profiles if p.ready]
    unusable = [p for p in profiles if not p.ready]
    if unusable:
        with st.expander(f"{len(unusable)} profile(s) cannot be used"):
            for profile in unusable:
                st.write(f"**{profile.name}**: {profile.problems[0]}")
    if not ready:
        st.warning("There is no handwriting profile to use yet. Open **Create a handwriting profile** in the "
                   "left menu, fill in the template on your reMarkable, and upload it.")
        return None
    if st.session_state.get("profile_choice") not in ready:      # first visit, or the remembered profile is gone
        st.session_state["profile_choice"] = "amaya" if "amaya" in ready else ready[0]
    name = st.selectbox("Handwriting profile", ready, key="profile_choice",
                        help="The handwriting that will be used to write your notes.")
    st.caption(f"Your notes will be written in the **{name}** handwriting.")
    return name


def stored_upload():
    """The copy of the current document in this session's own job folder (fixed name), if it is still there."""
    extraction, workspace = st.session_state["extraction"], st.session_state["workspace"]
    if extraction and workspace:
        path = Path(workspace) / f"upload.{extraction['kind']}"
        if path.is_file():
            return path
    return None


def upload_and_extract():
    st.subheader("2. Upload your slides")
    upload = st.file_uploader("PowerPoint (.pptx) or PDF (.pdf)", type=["pptx", "pdf"], key="upload",
                              max_upload_size=config.APP_MAX_UPLOAD_MB)
    st.caption("PDF files must contain real, selectable text. Scanned pages (pictures of text) cannot be read.")
    state = st.session_state
    data = upload.getvalue() if upload is not None else None
    sha = hashlib.sha256(data).hexdigest() if data else None
    # Streamlit empties the uploader by itself while the other screen is showing, so "empty" only means the person
    # removed the file if the uploader was on screen last run AND held a file then.
    removed = upload is None and state["notes_uploader_was_shown"] and state["notes_upload_had_file"]
    state["notes_uploader_shown"], state["notes_upload_had_file"] = True, upload is not None
    stored = stored_upload()

    notice = None
    if state["extraction"] or state["result"]:
        if upload is None:
            if not removed or has_edits():
                notice = "keep"                              # keep the job; edits are never discarded silently
            else:
                reset_job()                                  # nothing edited and the file was removed: start fresh
                stored = None
        elif state["source_sha"] != sha:
            if has_edits():
                notice = "different"                         # keep the edits until the person confirms replacing them
            else:
                reset_job()                                  # a different file and nothing to lose
                stored = None
    if notice and state["extraction"]:
        name = state["extraction"]["display_name"]
        if notice == "keep":
            st.info(f"Your file **{name}** is still loaded, with your text. Choose a different file only if you "
                    "want to replace it.")
        else:
            st.info("You chose a different file. The text below is still from the previous file and your edits are "
                    "kept. Press **Extract text** to replace it with the new file; you will be asked to confirm.")

    can_extract = upload is not None or stored is not None   # the copy in this session's job folder needs no re-upload
    clicked = st.button("Extract text", type="primary", disabled=not can_extract or state["busy"])
    confirmed = state.pop("replace_confirmed", False)
    if clicked and state["extraction"] and has_edits():
        state["confirm_reextract"] = True                    # ask before throwing the edits away
        clicked = False
    if state["confirm_reextract"]:
        if not can_extract or not has_edits():
            state["confirm_reextract"] = False               # nothing left to protect
        else:
            st.warning("**You have edited the text.** Extracting again will replace your edits with a fresh copy "
                       "from the file.")
            left, right = st.columns(2)
            left.button(CONFIRM_REPLACE, type="primary", on_click=confirm_replace)
            right.button(CONFIRM_KEEP, on_click=keep_edits)

    if clicked or confirmed:
        if upload is not None:
            name, content, content_sha = upload.name, data, sha
        else:
            name, content, content_sha = state["extraction"]["display_name"], stored.read_bytes(), state["source_sha"]
        state["busy"] = True
        failure = None
        try:
            with st.status("Reading your file...", expanded=True) as status:
                st.write("Checking the file...")
                workspace = core.new_workspace()             # a new folder; the old job stays untouched until this works
                st.write("Extracting text...")
                try:
                    extraction = core.extract_notes(workspace, name, content)
                except Exception as error:                   # expected problems and surprises are both shown kindly
                    core.cleanup_workspace(workspace)
                    failure = core.as_app_error(error)
                    status.update(label="Could not read the file", state="error", expanded=True)
                else:
                    replace_job(workspace, extraction, content_sha)
                    status.update(label="Finished reading the file", state="complete", expanded=False)
            if failure:                                      # shown OUTSIDE the progress box, where it cannot be collapsed away
                show_error(failure, "The file could not be read")
                if state["extraction"]:
                    st.info("Your previous text and results were kept.")
        finally:
            state["busy"] = False
    return state["extraction"]


def review_text(extraction, profile):
    st.subheader("3. Check and edit the text")
    summary = extraction["document"]["summary"]
    unit = "slides" if extraction["kind"] == "pptx" else "pages"
    st.write(f"Found **{summary['elements']}** pieces of text on **{summary['slides_with_text']}** of "
             f"**{summary['slides']}** {unit} in *{extraction['display_name']}*.")
    if extraction["kind"] == "pdf":
        st.info("This is a PDF, so headings, bullet points and indentation were **guessed** from how the text is "
                "laid out. Please check them below. (PowerPoint files carry this structure directly.)")
    summary_of = core.summarize_warnings(extraction["warnings"], unit)
    if summary_of["attention"]:
        where = f" Check {summary_of['attention_where']}." if summary_of["attention_where"] else ""
        st.warning("**Some content may be missing or uncertain.** Text inside pictures, charts, SmartArt or scanned "
                   "images is not included below, and some pages may have no readable text. "
                   f"Add anything you need yourself.{where}")
        with st.expander("Details for each problem"):
            for item in summary_of["attention"]:
                st.write(f"- {item['message']}" + (f" ({item['where']})" if item["where"] else ""))
    if summary_of["notes"]:
        with st.expander(f"{len(summary_of['notes'])} extraction note(s)"):
            for item in summary_of["notes"]:
                st.write(f"- {item['message']}" + (f" ({item['where']})" if item["where"] else ""))
    st.caption("This is exactly what will be written. A line starting with * is a bullet; spaces at the start "
               "indent a line; a blank line leaves a gap. You can correct, add or delete anything.")
    text = st.text_area("Text to write by hand", key="notes_text", height=520)
    verdict = core.check_text(text, profile)
    for message in verdict["errors"]:
        st.error(message)
    for message in verdict["warnings"]:
        st.warning(message)
    return text, verdict


def generate(extraction, profile, text, verdict):
    st.subheader("4. Make the handwritten PDF")
    st.session_state.setdefault("seed", config.APP_DEFAULT_SEED)
    has_table = blocks.has_tables(text)
    st.checkbox("Compact layout", key="compact_layout",
                help="Keeps tables in columns, drops blank lines after headings, keeps short groups of lines on one "
                     "page and spaces the ruled lines a little closer. Your text and handwriting do not change.")
    if has_table and not st.session_state.get("compact_layout"):
        st.caption("This text contains a table. Turn on **Compact layout** to keep it together.")
    elif has_table:
        st.checkbox("Write each table row on one line when it fits", key="inline_tables",
                    help="For example: Segment 1 (0-6 s): 0 -> 1.6 m/s - Acceleration. Rows that are too long stay in the table.")
    with st.expander("Advanced options"):
        seed = st.number_input("Handwriting variation (seed)", min_value=0, max_value=999999, step=1, key="seed",
                               help="The same text with the same number always gives the same pages. "
                                    "Change it to get a slightly different look.")
    disabled = not verdict["ok"] or st.session_state["busy"]
    if not verdict["ok"]:
        st.caption("Add some text above to turn this button on." if not text.strip() else
                   "Fix the problem shown above to turn this button on.")
    if st.button("Generate handwritten PDF", type="primary", disabled=disabled):
        current = st.session_state["result"]
        fingerprint = core.document_fingerprint(text, st.session_state["images"], current_layout())
        if current and (current["profile"], current["seed"], current["text_hash"]) == (profile, seed, fingerprint):
            st.info("These pages are already up to date. See the preview below.")
            return
        st.session_state["busy"] = True
        failure = None
        try:
            with st.status("Making your handwritten notes...", expanded=True) as status:
                st.write("Checking the handwriting profile...")
                st.write("Rendering handwritten pages...")
                try:
                    result = core.generate_pdf(st.session_state["workspace"], profile, text, seed, st.session_state["images"],
                                               current_layout())
                except Exception as error:
                    failure = core.as_app_error(error)
                    status.update(label="The PDF could not be made", state="error", expanded=True)
                else:
                    st.write("Preparing the preview...")
                    st.session_state["result"] = result
                    st.session_state["preview_page"] = 1
                    status.update(label="Finished making the pages", state="complete", expanded=False)
            if failure:
                show_error(failure, "The PDF could not be made")
        finally:
            st.session_state["busy"] = False


def previous_page():
    st.session_state["preview_page"] = max(1, st.session_state["preview_page"] - 1)


def next_page(count):
    st.session_state["preview_page"] = min(count, st.session_state["preview_page"] + 1)


def preview_and_download(extraction, profile, text):
    result = st.session_state["result"]
    if not result:
        return
    st.subheader("5. Preview and download")
    current = (profile, st.session_state.get("seed"), core.document_fingerprint(text, st.session_state["images"], current_layout()))
    up_to_date = (result["profile"], result["seed"], result["text_hash"]) == current
    count = result["page_count"]
    if up_to_date:
        pictures = f", with {result['images']} image{'s' if result['images'] != 1 else ''}" if result.get("images") else ""
        st.success(f"Your notes are ready: **{count}** page{'s' if count != 1 else ''}{pictures} "
                   f"(reMarkable 2 size, {config.PAGE_WIDTH:g} x {config.PAGE_HEIGHT:g} pt).")
    else:
        st.warning("The text, images, layout, handwriting or seed has changed since this PDF was made. "
                   "Press **Generate handwritten PDF** again to update it. The download is hidden until then.")
    for message in result["warnings"]:
        st.warning(message)

    st.session_state["preview_page"] = min(max(1, st.session_state.get("preview_page", 1)), count)
    page = st.session_state["preview_page"]
    if up_to_date:
        st.download_button("Download handwritten PDF", data=result["pdf"], file_name=core.download_name(extraction["display_name"]),
                           mime="application/pdf", type="primary", width="stretch")
    key = f"{result['text_hash']}-{result['seed']}-{result['profile']}"
    st.image(cached_preview(key, page - 1, result["pdf"]), caption=f"Page {page} of {count}", width="stretch",
             alt=f"Preview of page {page} of {count} of your handwritten notes")
    left, middle, right = st.columns([1, 1, 1])
    left.button("Previous page", on_click=previous_page, disabled=count == 1, width="stretch")
    middle.number_input("Page", min_value=1, max_value=count, step=1, key="preview_page")
    right.button("Next page", on_click=next_page, args=(count,), disabled=count == 1, width="stretch")


# ---------------------------------------------------------------------------
# Images (graphs, diagrams, pictures) between the handwritten lines
# ---------------------------------------------------------------------------

def bound(entry, field, key):
    """Make sure widget `key` holds this entry's value (Streamlit forgets widgets that were not drawn)."""
    if key not in st.session_state:
        st.session_state[key] = entry[field]


def clear_image_widgets(entry_id):
    for key in [k for k in st.session_state if str(k).startswith(f"img{entry_id}_")]:
        del st.session_state[key]


def remove_image(entry_id):
    st.session_state["images"] = [e for e in st.session_state["images"] if e["id"] != entry_id]
    clear_image_widgets(entry_id)


def add_image(filename, data, after_line):
    """Button callback: put the uploaded picture into the document and empty the uploader for the next one."""
    state = st.session_state
    try:
        core.check_image_budget(state["images"], len(data))
        entry = core.make_image_entry(state["image_counter"] + 1, filename, data, after_line)
    except core.AppError as error:
        state["image_error"] = error
        return
    state["image_counter"] += 1
    state["images"].append(entry)
    state["image_uploader_n"] += 1
    state.pop("image_error", None)


def position_widget(key, choices, current):
    """Where the picture goes: a list of 'After line N: ...' spots.

    The widget's key carries a short fingerprint of the labels. Streamlit's drop-down keeps showing the OLD
    label for the chosen spot when only the label text changes (the person edited that line), so a changed
    label list gets a fresh widget, started at the same spot. Earlier versions of the key are removed.
    """
    numbers = [n for n, _ in choices]
    labels = dict(choices)
    version = hashlib.sha256("|".join(labels[n] for n in numbers).encode()).hexdigest()[:8]
    full = f"{key}_{version}"
    for old in [k for k in st.session_state if str(k).startswith(key + "_") and k != full]:
        if full not in st.session_state and st.session_state[old] in numbers:
            st.session_state[full] = st.session_state[old]            # carry the choice over
        del st.session_state[old]
    if st.session_state.get(full) not in numbers:
        st.session_state[full] = current if current in numbers else numbers[-1]
    return st.selectbox("Where it goes", numbers, format_func=labels.get, key=full,
                        help="The picture is placed after this line, and the handwriting carries on below it.")


def current_position(key, entry):
    """The spot chosen in this entry's drop-down right now (the drop-down's key has a changing suffix)."""
    for name in st.session_state:
        if str(name).startswith(key + "_"):
            return st.session_state[name]
    return entry["after_line"]


def image_card(entry, number, choices):
    """Controls and a preview for one picture. Changes are copied back into the entry every run."""
    eid, key = entry["id"], lambda name: f"img{entry['id']}_{name}"
    for field, name in (("size", "size"), ("width_pct", "width"), ("max_height_pct", "maxh"),
                        ("align", "align"), ("side_margin_pt", "margin"), ("space_above", "above"),
                        ("space_below", "below"), ("white_background", "white")):
        bound(entry, field, key(name))
    spot = current_position(key("pos"), entry)             # read first, so the header never lags a choice behind
    label = dict(choices).get(spot, f"After line {spot}")
    with st.expander(f"Image {number}: {entry['name']}  ·  {label.split(':')[0]}", expanded=True):
        loaded = core.decode_image(entry)
        st.image(image_tools.preview_png(loaded), width="stretch", caption=entry["name"],
                 alt=f"Preview of the picture {entry['name']}")
        entry["after_line"] = position_widget(key("pos"), choices, entry["after_line"])
        entry["size"] = st.radio("Size", list(config.IMAGE_SIZE_LABELS), format_func=config.IMAGE_SIZE_LABELS.get,
                                 key=key("size"), horizontal=True,
                                 help="Small, Medium and Large are a quarter, half and three quarters of the width "
                                      "between the margins. The picture's shape is always kept.")
        if entry["size"] == "custom":
            entry["width_pct"] = st.slider("Width (% of the space between the margins)", 10, 100, key=key("width"), step=5)
            entry["max_height_pct"] = st.slider("Largest height (% of the page)", 10, 100, key=key("maxh"), step=5,
                                                help="Only ever makes the whole picture smaller. It is never stretched or cropped.")
        entry["align"] = st.radio("Alignment", list(image_tools.ALIGNMENTS), format_func=str.capitalize, key=key("align"),
                                  horizontal=True)
        margin_column, white_column = st.columns(2)
        entry["side_margin_pt"] = margin_column.slider("Side margin (points)", 0, config.IMAGE_MAX_SIDE_MARGIN_PT,
                                                      key=key("margin"), step=2)
        entry["white_background"] = white_column.checkbox("White background behind it", key=key("white"),
                                                          help="Transparent pictures show the paper through them unless you turn this on.")
        above_column, below_column = st.columns(2)
        entry["space_above"] = above_column.slider("Blank lines above", 0, config.IMAGE_MAX_SPACE_LINES, key=key("above"))
        entry["space_below"] = below_column.slider("Blank lines below", 0, config.IMAGE_MAX_SPACE_LINES, key=key("below"))
        info = core.image_report(entry)
        st.caption(f"About **{info['width_in']:.1f} x {info['height_in']:.1f} inches** ({info['width_mm']:.0f} x "
                   f"{info['height_mm']:.0f} mm) on the page, using about **{info['lines']}** ruled line"
                   f"{'s' if info['lines'] != 1 else ''}. Picture: {info['pixels'][0]} x {info['pixels'][1]} pixels "
                   f"({info['format']}), about {info['dpi']:.0f} dpi at this size.")
        if info["limited"]:
            st.caption(f"It was made smaller to fit {info['limited']}.")
        for message in info["warnings"]:
            st.warning(message)
        replace = st.file_uploader("Replace with a different picture", type=list(config.APP_ALLOWED_IMAGE_TYPES),
                                   key=key(f"replace{entry.get('replaced', 0)}"), max_upload_size=config.IMAGE_MAX_BYTES // (1024 * 1024))
        if replace is not None:
            try:
                core.check_image_budget(st.session_state["images"], len(replace.getvalue()), replacing=entry)
                new_entry = core.replace_image_data(entry, replace.name, replace.getvalue())
            except core.AppError as error:
                show_error(error, "That picture could not be used")
            else:
                new_entry["replaced"] = entry.get("replaced", 0) + 1
                st.session_state["images"] = [new_entry if e["id"] == eid else e for e in st.session_state["images"]]
                st.rerun()
        st.button("Remove this image", key=key("remove"), on_click=remove_image, args=(eid,))


def image_panel(text):
    """The 'Add images' section: upload, preview, choose the spot, size and alignment, remove or replace."""
    state = st.session_state
    st.subheader("Add images (optional)")
    st.caption("Put a graph, diagram or picture between your handwritten lines. Choose where it goes, how big it is, "
               "and where it sits. Pictures are never stretched or cropped.")
    choices = core.anchor_choices(text)
    if core.clamp_anchors(state["images"], text):
        st.info("You shortened the text, so some images moved to the end. Check where each one goes below.")
    for number, entry in enumerate(list(state["images"]), start=1):
        image_card(entry, number, choices)

    if len(state["images"]) >= config.APP_MAX_IMAGES:
        st.info(f"This document has the most pictures it can hold ({config.APP_MAX_IMAGES}).")
        return
    upload = st.file_uploader("Add a picture (PNG, JPG or WEBP)", type=list(config.APP_ALLOWED_IMAGE_TYPES),
                              key=f"image_upload_{state['image_uploader_n']}",
                              max_upload_size=config.IMAGE_MAX_BYTES // (1024 * 1024))
    if "image_error" in state:
        show_error(state["image_error"], "That picture could not be used")
    if upload is None:
        return
    data = upload.getvalue()
    try:
        loaded = core.check_image_upload(upload.name, data)
    except core.AppError as error:
        show_error(error, "That picture could not be used")
        return
    st.image(image_tools.preview_png(loaded), width="stretch", caption=f"{upload.name} ({loaded['size'][0]} x {loaded['size'][1]} pixels)",
             alt=f"Preview of the picture {upload.name}")
    for note in loaded["notes"]:
        st.info(note)
    where = position_widget("new_image_after", choices, choices[-1][0])
    st.button("Insert image", type="primary", on_click=add_image, args=(upload.name, data, where))


def notes_body():
    """Draws the notes screen. Returns (step, label) for the progress line."""
    profile = choose_profile()
    if profile is None:
        return 1, "Choose your handwriting"
    extraction = upload_and_extract()
    if extraction is None:
        return 2, "Upload your slides"
    editor, output = st.columns(2, gap="large")        # side by side on wide screens, stacked on narrow ones
    with editor:
        text, verdict = review_text(extraction, profile)
        image_panel(text)
    with output:
        generate(extraction, profile, text, verdict)
        preview_and_download(extraction, profile, text)
    result = st.session_state["result"]
    if result and (result["profile"], result["seed"], result["text_hash"]) == (
            profile, st.session_state.get("seed"), core.document_fingerprint(text, st.session_state["images"], current_layout())):
        return 4, "Download your notes"
    return 3, "Check the text and make the PDF"


def page_notes():
    st.caption("Turn a PowerPoint or PDF into notes written in your own handwriting.")
    slot = st.empty()                                  # filled last, so it reflects what this run just did
    step, label = notes_body()
    show_stage(slot, step, 4, label)


# ---------------------------------------------------------------------------
# Screen 2: create a handwriting profile
# ---------------------------------------------------------------------------

def use_profile_now(name):
    """Button callback: go to the notes screen with the new profile chosen."""
    st.session_state["page"] = PAGE_NOTES
    st.session_state["profile_choice"] = st.session_state["kept_profile_choice"] = name


def page_profile():
    st.caption("A profile is a copy of your handwriting. You fill in a template on your reMarkable 2, and the app "
               "turns it into a profile you can choose when making notes.")
    slot = st.empty()
    profiles = cached_profiles(core.profile_signature())
    if profiles:
        st.write("**Existing profiles:** " + ", ".join(f"{p.name} ({'ready' if p.ready else 'not usable'})" for p in profiles))
        st.caption("Existing profiles are never changed. A new profile needs a new name.")

    st.subheader("1. Download the template")
    st.download_button("Download blank template (PDF)", data=core.template_pdf_bytes(),
                       file_name="handwriting_template.pdf", mime="application/pdf")
    st.subheader("2. Open it on your reMarkable 2")
    st.write("Copy the PDF to your reMarkable (with the reMarkable app or USB) and open it. The template has "
             "**4 pages** of boxes. Do not add, remove or resize pages.")
    st.subheader("3. Complete the handwriting samples")
    st.markdown(
        "- Pages 1 and 2: write each letter **three times**, one copy per box, resting on the light line.\n"
        "- Page 3: write the digits, then write the sample sentence **in your normal handwriting**.\n"
        "- Page 4: write each punctuation mark and symbol three times, where it normally sits "
        "(commas hang below the line, quotes sit high).\n"
        "- Fill **every** box.")
    st.subheader("4. Export the completed PDF")
    st.write("On the reMarkable, export the finished document as a **PDF** (keep all 4 pages and the original size) "
             "and save it to this computer.")
    st.subheader("5. Upload the PDF")
    upload = st.file_uploader("Completed template (PDF)", type=["pdf"], key="profile_upload",
                              max_upload_size=config.APP_MAX_UPLOAD_MB)
    state = st.session_state
    removed = upload is None and state["profile_uploader_was_shown"] and state["profile_upload_had_file"]
    state["profile_uploader_shown"], state["profile_upload_had_file"] = True, upload is not None
    if upload is not None:
        state["profile_file"] = {"name": core.safe_display_name(upload.name), "data": upload.getvalue()}
    elif removed:
        state["profile_file"] = None                         # the person removed it themselves
    chosen = state["profile_file"]
    if chosen and upload is None:
        st.info(f"Using the file you chose earlier: **{chosen['name']}**. Choose another file to replace it.")

    st.subheader("6. Name and create the profile")
    name = st.text_input("Profile name", key="profile_name", placeholder="for example: sam",
                         help="Letters, digits, '-' and '_'. Cannot match an existing profile (capital letters do not matter).")
    name_ok = False
    if name.strip():
        try:
            core.validate_new_profile_name(name)
            st.caption("This name is available.")
            name_ok = True
        except core.AppError as error:
            st.error(error.message)

    if st.button("Create profile", type="primary", disabled=not (name_ok and chosen is not None) or st.session_state["busy"]):
        st.session_state["busy"] = True
        workspace = core.new_workspace()
        failure = None
        try:
            with st.status("Creating your profile...", expanded=True) as status:
                try:
                    created = core.create_profile(name, chosen["data"], workspace, progress=step_progress(st))
                except Exception as error:
                    st.session_state["created"] = None
                    failure = core.as_app_error(error)
                    status.update(label="The profile was not created", state="error", expanded=True)
                else:
                    st.session_state["created"] = created
                    st.session_state["profile_file"] = None      # used up: a new profile needs a new export
                    status.update(label="Finished checking and saving", state="complete", expanded=False)
            if failure:
                show_error(failure, "The profile could not be created")
                st.info("Nothing was saved. Fix the problem above and try again.")
        finally:
            core.cleanup_workspace(workspace)
            st.session_state["busy"] = False

    created = st.session_state["created"]
    if created:
        ready = not core.check_profile(core.profile_directory(created["name"]))
        if ready:
            st.success(f"The profile **{created['name']}** is ready.")
            st.button("Use this profile now", type="primary", on_click=use_profile_now, args=(created["name"],))
        st.write(f"**{created['samples']} of {created['expected']}** handwriting samples were found.")
        for message in created["warnings"]:
            st.warning(message)
        st.image(core.glyph_preview_png(created["name"]), width="stretch",
                 caption="One sample of every character, labelled underneath. Check that they look right.",
                 alt=f"Overview of the handwriting profile {created['name']}: one labelled sample of every character")
        style = created["style"]
        with st.expander("Details (spacing measurements)"):
            columns = st.columns(2)
            columns[0].metric("Word gap", f"{style['word_spacing'].get('mean_pt')} pt")
            columns[1].metric("Letter gap", f"{style['letter_spacing'].get('estimate_pt')} pt")
    if created:
        show_stage(slot, 6, 6, "Profile created")
    elif chosen is not None:
        show_stage(slot, 5, 6, "Name the profile and create it")
    else:
        show_stage(slot, 1, 6, "Download the template, fill it in and upload the PDF")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    start_state()
    restore_widgets()
    # Remember whether each uploader was on screen LAST run, then mark it as not shown for this run.
    st.session_state["notes_uploader_was_shown"] = st.session_state["notes_uploader_shown"]
    st.session_state["profile_uploader_was_shown"] = st.session_state["profile_uploader_shown"]
    st.session_state["notes_uploader_shown"] = st.session_state["profile_uploader_shown"] = False
    st.markdown("**Handwritten Notes**")
    page = st.radio("What would you like to do?", [PAGE_NOTES, PAGE_PROFILE], key="page", horizontal=True,
                    label_visibility="collapsed")
    if page == PAGE_NOTES:
        page_notes()
    else:
        page_profile()
    remember_widgets()


main()
