"""Streamlit app: make handwritten notes from slides, and create handwriting profiles.

Start it with:   streamlit run app.py

This file only draws screens and reacts to clicks. The real work (reading slides, checking
profiles, rendering, building a profile) is done by app_core.py, which calls the existing
pipeline: slides.py, render.py, extract.py, spacing.py and template.py.

The look is in style.css (layout, spacing) and .streamlit/config.toml (colours, type). live_text.js makes the
pages follow the text while it is being typed.
"""

import base64
import hashlib
import html
import inspect
import sys
from pathlib import Path

import streamlit as st

import app_core as core
import blocks
import config
import images as image_tools

HERE = Path(__file__).resolve().parent
st.set_page_config(page_title="Handwritten Notes", page_icon=str(HERE / "icon.png"), layout="wide")


@st.cache_data(show_spinner=False)
def mascot_pictures():
    """The drawings of Stealth, the little jet (mascot/*.svg), as CSS variables. style.css shows and moves them.

    Files and not drawings in the page itself, because Streamlit takes those out."""
    files = {**{name: f"{name}.svg" for name in ("rest", "blink", "writing", "scribble", "happy", "oops")},
             "scene": "scene.webp", "scene-ink": "scene_ink.webp"}
    def picture(file):
        kind = "svg+xml" if file.endswith(".svg") else "webp"
        return f'url("data:image/{kind};base64,{base64.b64encode((HERE / "mascot" / file).read_bytes()).decode()}")'
    return ":root {" + "".join(f"--mascot-{name}: {picture(file)};" for name, file in files.items()) + "}"


st.html(f"<style>{mascot_pictures()}{(HERE / 'style.css').read_text(encoding='utf-8')}</style>")

PAGE_NOTES = "Notes"
PAGE_PROFILE = "Handwriting"
KEEP = "Keep my text"

# Questions asked before anything the person made is thrown away: what is asked, and the button that agrees.
QUESTIONS = {
    "replace": ("Replace your text with **{file}**? Your edits and pictures will be lost.", "Replace my text"),
    "restore": ("Put back the original text from the file? Your edits will be lost.", "Restore the original"),
    "close": ("Start new notes? Your text and pictures will be lost.", "Discard and start new"),
}

# Streamlit forgets the value of any widget that is not drawn during a run, for example the editor while the
# OTHER screen is showing. Every widget whose value must survive that is created with **KEPT.
# The browser version runs on an older Streamlit without that option: there the notes screen is still drawn, out of
# sight, while the handwriting screen is showing (see main).
CAN_KEEP = "persist_state" in inspect.signature(st.text_area).parameters
KEPT = {"persist_state": "session"} if CAN_KEEP else {}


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


@st.cache_data(show_spinner=False, max_entries=200)
def cached_sample(name, text, signature):
    """A few words in someone's handwriting, or None if they cannot be written (never a reason to stop)."""
    try:
        return core.handwriting_sample(name, text)
    except Exception:
        return None


def show_sample(name, text, larger=1):
    """Draw a few words in this handwriting. The picture is ink on nothing."""
    sample = cached_sample(name, text, core.profile_signature())
    if sample:
        # The height keeps its place free: a picture that arrives late would push the buttons away from under a press
        with st.container(key=f"ink_{name}", height=round(sample["height"] * larger), border=False):
            st.image(sample["png"], width=round(sample["width"] * larger),
                     alt=f"{' '.join(text.split())} (in the handwriting {name})")


def mascot(mood, place=st):
    """Draw Stealth: rest, writing, done (writing), happy or oops. Only decoration: the words beside it say the same."""
    place.html(f'<div class="mascot mascot-{mood}" aria-hidden="true"></div>', width="content")


# What can be looked at in the engraving: its class in style.css (where it is), the words on its frame, and a note.
# Stealth comes last: its frame is the one that shows while the mouse is on nothing else.
SIGHTS = [("cookie", "cookie.png", "10 chips", "Your files stay on this device. So do the crumbs."),
          ("papers", "notes.pdf", "ready to print", "Slides go in, handwritten pages come out."),
          ("paper-left", "slides.pptx", "going in", ""),
          ("paper-right", "page 2", "ink is dry", ""),
          ("trail", "trail", "still writing", "Even the trail is handwriting."),
          ("jet", "stealth", "writing", "Stealth writes every page in your own handwriting.")]


def scene():
    """The engraving beside the start screen (mascot/engrave.py). A frame on the thing under the mouse shows the
    painting under the lines. Only decoration, and only style.css: a script that follows the mouse made it lag."""
    sights = "".join(f'<div class="sight {name}"><i></i><div class="lens"><b class="lens-tag">{tag}</b><b class="lens-readout">{readout}</b></div>'
                     + (f'<p class="scene-note">{note}</p>' if note else "") + "</div>" for name, tag, readout, note in SIGHTS)
    st.html(f'<div class="scene" aria-hidden="true"><div class="scene-picture"><div class="scene-ink"></div>{sights}</div></div>')


def start_state():
    defaults = {"workspace": None, "extraction": None, "result": None, "pages_error": None,
                "question": None, "agreed": None, "read_error": None, "upload_n": 0, "notices_seen": False,
                "busy": False, "created": None, "cleaned": False, "profile_file": None,
                "profile_uploader_shown": False, "profile_upload_had_file": False,
                "images": [], "image_counter": 0, "image_uploader_n": 0, "seed": config.APP_DEFAULT_SEED}
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)
    if not st.session_state["cleaned"]:
        core.cleanup_stale_workspaces()
        st.session_state["cleaned"] = True


def set_widget(key, value):
    """Give a widget that is not drawn yet a value (None = forget it)."""
    if value is None:
        st.session_state.pop(key, None)
    else:
        st.session_state[key] = value


def plain(text):
    """Text without line-ending or trailing-space differences, for deciding whether it was edited."""
    return (text or "").replace("\r\n", "\n").rstrip()


def has_edits():
    """Has the person changed the extracted text, or written their own?"""
    extraction = st.session_state["extraction"]
    if not extraction:
        return False
    current = st.session_state.get("notes_text", extraction["notes_text"])
    return plain(current) != plain(extraction["notes_text"])


def has_work():
    """Is there anything that would be lost if this document went away?"""
    return has_edits() or bool(st.session_state["images"])


def current_layout():
    """The layout choice as app_core wants it (None = the default layout)."""
    return core.layout_options(st.session_state.get("compact_layout", False), st.session_state.get("inline_tables", False))


def count_of(number, word):
    return f"{number} {word}{'' if number == 1 else 's'}"


def show_error(error, headline="Something went wrong", step=True):
    """An error the person can act on, with technical details tucked away."""
    where = f" ({error.step})" if step and getattr(error, "step", None) else ""
    st.error(f"**{headline}{where}.** {getattr(error, 'message', str(error))}")
    details = getattr(error, "details", None)
    if details:
        with st.expander("Technical details (for troubleshooting)"):
            st.code(details)


# ---------------------------------------------------------------------------
# Opening, replacing and closing a document
# ---------------------------------------------------------------------------

def open_document(workspace, extraction):
    """Put a document in the editor. The old one's folder is only deleted now that the new one worked."""
    state = st.session_state
    core.cleanup_workspace(state["workspace"])
    for entry in state["images"]:
        clear_image_widgets(entry["id"])
    state.update(workspace=workspace, extraction=extraction, result=None, pages_error=None, question=None,
                 read_error=None, notices_seen=False, images=[], image_uploader_n=state["image_uploader_n"] + 1)
    state.pop("image_error", None)
    text = extraction["notes_text"] if extraction else None
    set_widget("notes_text", text)
    # A document with a table is laid out compactly unless the person turns it off; others keep the default layout.
    set_widget("compact_layout", blocks.has_tables(text or ""))
    set_widget("preview_page", None)


def start_own_text():
    """Button callback: open the editor with an empty page, for text that is typed or pasted."""
    if not st.session_state["extraction"]:                   # a document is open already: never throw its text away
        open_document(core.new_workspace(), core.own_text_document())


def ask(question):
    """Button callback: do this now if nothing would be lost, otherwise ask first."""
    if has_work():
        st.session_state["question"] = question
    else:
        agree(question)


def agree(question):
    """Button callback: the person said yes, or there was nothing to lose."""
    state = st.session_state
    state["question"] = None
    if question == "close":
        open_document(None, None)
    elif question == "restore":
        set_widget("notes_text", state["extraction"]["notes_text"])
    else:
        state["agreed"] = question                           # the waiting file is read while the screen is drawn


def keep_text():
    """Button callback: the person said no. A waiting file is let go of."""
    st.session_state["question"] = None
    st.session_state["upload_n"] += 1


def show_question(upload):
    question = st.session_state["question"]
    if not question:
        return
    text, yes = QUESTIONS[question]
    with st.container(key="question", horizontal=True, vertical_alignment="center"):
        st.markdown(text.format(file=core.safe_display_name(upload.name) if upload else "the new file"), width="stretch")
        st.button(KEEP, on_click=keep_text)
        st.button(yes, type="primary", on_click=agree, args=(question,))


def file_chooser(label):
    """The file box. Returns the file it holds, or None. It is emptied (a new key) once a file has been dealt with."""
    return st.file_uploader(label, type=["pptx", "pdf"], key=f"upload_{st.session_state['upload_n']}",
                            max_upload_size=config.APP_MAX_UPLOAD_MB)


def read_upload(upload):
    """Read a chosen file into the editor. If that fails, the reason is kept and nothing else changes."""
    state = st.session_state
    workspace = core.new_workspace()                         # a new folder: the open document stays untouched until this works
    try:
        with st.spinner("Reading your file..."):
            extraction = core.extract_notes(workspace, upload.name, upload.getvalue())
    except Exception as error:                               # expected problems and surprises are both shown kindly
        core.cleanup_workspace(workspace)
        state["read_error"], state["question"] = core.as_app_error(error), None
    else:
        open_document(workspace, extraction)
    state["upload_n"] += 1
    st.rerun()


def handle_upload(upload):
    """Read a file as soon as it is chosen, unless that would throw work away: then ask first."""
    state = st.session_state
    agreed, state["agreed"] = state["agreed"], None
    if upload is None:
        if state["question"] == "replace":                   # the person took the file away again
            state["question"] = None
    elif agreed == "replace" or not has_work():
        read_upload(upload)
    elif state["question"] != "replace":
        state["question"], state["read_error"] = "replace", None


def show_read_error():
    error = st.session_state["read_error"]
    if error:
        show_error(error, "The file could not be read", step=False)
        if st.session_state["extraction"]:
            st.info("Your previous text and pages were kept.")


# ---------------------------------------------------------------------------
# Notes screen: nothing open yet
# ---------------------------------------------------------------------------

def ready_profiles():
    """Names of the profiles that can be used, with a valid one chosen."""
    ready = [p.name for p in cached_profiles(core.profile_signature()) if p.ready]
    if ready and st.session_state.get("profile_choice") not in ready:      # first visit, or that profile is gone
        st.session_state["profile_choice"] = core.default_profile(ready)
    return ready


def choose_profile(ready, **options):
    return st.selectbox("Handwriting", ready, key="profile_choice", **KEPT, **options)


def open_page(page):
    st.session_state["page"] = page


def start_screen(ready):
    with st.container(key="start"):
        scene()
        if not ready:
            st.subheader("Add your handwriting first", anchor=False)
            st.write("There is no handwriting to write with yet. Fill in a short template once, and every page after that "
                     "is written in your hand.")
            st.button("Add my handwriting", type="primary", on_click=open_page, args=(PAGE_PROFILE,))
            return
        show_sample(st.session_state["profile_choice"], "What are we\nwriting today?", larger=1.8)
        upload = file_chooser("PowerPoint or PDF")
        handle_upload(upload)
        if st.session_state["read_error"]:
            mascot("oops")
        show_read_error()
        with st.container(key="start_more", horizontal=True, vertical_alignment="bottom"):
            st.button("Write my own text", icon=":material/edit:", on_click=start_own_text)
            st.space("stretch")
            choose_profile(ready, width=200)


# ---------------------------------------------------------------------------
# Notes screen: text on the left, handwritten pages on the right
# ---------------------------------------------------------------------------

def document_menu(extraction):
    """The document's name in the bar opens this: what was read, and what can be done with it."""
    own_text = extraction["kind"] == core.OWN_TEXT
    with st.popover(extraction["display_name"], icon=":material/description:", key="document"):
        if not own_text:
            summary = extraction["document"]["summary"]
            unit = "slide" if extraction["kind"] == "pptx" else "page"
            st.caption(f"Text found on {summary['slides_with_text']} of {count_of(summary['slides'], unit)}.")
            for item in core.summarize_warnings(extraction["warnings"], unit + "s")["notes"]:
                st.caption(f"{item['message']}" + (f" ({item['where']})" if item["where"] else ""))
        upload = file_chooser("Open another file")
        if has_edits() and not own_text:
            st.button("Restore the original text", icon=":material/undo:", on_click=ask, args=("restore",))
    st.button("New", icon=":material/add:", key="new_notes", on_click=ask, args=("close",), help="Start new notes")
    return upload


def layout_menu(text):
    with st.popover("Layout", icon=":material/tune:", key="layout"):
        st.checkbox("Compact layout", key="compact_layout", **KEPT,
                    help="Keeps tables in columns, drops blank lines after headings, keeps short groups of lines on one "
                         "page and spaces the ruled lines a little closer.")
        if blocks.has_tables(text):
            if st.session_state.get("compact_layout"):
                st.checkbox("Write each table row on one line when it fits", key="inline_tables", **KEPT,
                            help="For example: Segment 1 (0-6 s): 0 -> 1.6 m/s - Acceleration.")
            else:
                st.caption("This text contains a table. Compact layout keeps it together.")
        st.number_input("Variation", min_value=0, max_value=999999, step=1, key="seed", **KEPT,
                        help="Every number writes the same text a little differently. The same number always gives the same pages.")


def show_notices(extraction):
    """One line about the text that was read (what may be missing or guessed), until the person has seen it."""
    unit = "slides" if extraction["kind"] == "pptx" else "pages"
    summary = core.summarize_warnings(extraction["warnings"], unit)
    parts = []
    if summary["attention"]:
        where = f" Check {summary['attention_where']}." if summary["attention_where"] else ""
        parts.append(f"**Some content may be missing.** Text inside pictures, charts and scans is not read.{where}")
    if extraction["kind"] == "pdf":
        parts.append("Headings, bullets and indents were guessed from the layout of the PDF. Give them a quick look.")
    if st.session_state["notices_seen"] or not parts:
        return
    with st.container(key="notices", horizontal=True, vertical_alignment="center"):
        st.markdown(" ".join(parts), width="stretch")
        if summary["attention"]:
            with st.popover("Details", type="tertiary"):
                for item in summary["attention"]:
                    st.write(f"- {item['message']}" + (f" ({item['where']})" if item["where"] else ""))
        st.button("Got it", type="tertiary", on_click=st.session_state.update, kwargs={"notices_seen": True})


def edit_text(extraction, profile):
    show_notices(extraction)
    text = st.text_area("Text to write by hand", key="notes_text", **KEPT, height=520, label_visibility="collapsed",
                        placeholder="Type or paste your text here.\n\n* Start a line with a star for a bullet\n"
                                    "   * Add spaces in front to indent it")
    verdict = core.check_text(text, profile)
    if text.strip():                                         # an empty page is not a mistake
        for message in verdict["errors"]:
            st.error(message)
    for message in verdict["warnings"]:
        st.caption(message)
    return text, verdict


def make_pages(profile, text, wanted):
    """Write the pages and keep them, or keep the reason why that did not work."""
    state = st.session_state
    try:
        state["result"] = core.generate_pdf(state["workspace"], profile, text, state["seed"], state["images"], current_layout())
        state["pages_error"] = None
        core.remember_profile(profile)
    except Exception as error:
        state["pages_error"] = (wanted, core.as_app_error(error))


def pages_key(result):
    return (result["profile"], result["seed"], result["text_hash"]) if result else None


def page_view(download, profile, text, verdict):
    """The handwritten pages. They follow the text by themselves; a very long text waits for a click."""
    state = st.session_state
    wanted = (profile, state["seed"], core.document_fingerprint(text, state["images"], current_layout()))
    with st.container(key="page_bar", horizontal=True, vertical_alignment="center"):
        face, status = st.empty(), st.empty()
        st.space("stretch")
        pager = st.container(key="pager", horizontal=True, vertical_alignment="center", width="content")
    mood = "rest"
    failed = state["pages_error"] and state["pages_error"][0] == wanted
    if verdict["ok"] and pages_key(state["result"]) != wanted and not failed:
        download.button("Download PDF", icon=":material/download:", type="primary", disabled=True, key="download_wait")
        waits = len(text) > config.APP_LIVE_MAX_CHARS
        if waits:
            status.button("Update pages", type="primary", key="update_pages")
        if not waits or state.get("update_pages"):
            mascot("writing", face)
            status.caption("Writing...")
            make_pages(profile, text, wanted)
            mood = "done"

    result = state["result"]
    up_to_date = verdict["ok"] and pages_key(result) == wanted
    mascot("oops" if state["pages_error"] and state["pages_error"][0] == wanted else mood, face)
    if up_to_date:
        pictures = f", {count_of(result['images'], 'picture')}" if result.get("images") else ""
        status.caption(count_of(result["page_count"], "page") + pictures)
        with download:
            st.download_button("Download PDF", icon=":material/download:", data=result["pdf"], type="primary", key="download",
                               file_name=core.download_name(state["extraction"]["display_name"]), mime="application/pdf",
                               on_click="ignore")            # saving a file changes nothing on the screen, so nothing is drawn again
        # live_text.js holds a click on Download until these are the words in the editor.
        st.html(f'<div class="written-text" hidden>{html.escape(text)}</div>')
    else:
        download.button("Download PDF", icon=":material/download:", type="primary", disabled=True, key="download_off")
        if state["pages_error"] and state["pages_error"][0] == wanted:
            status.empty()
            show_error(state["pages_error"][1], "The pages could not be written")
            st.button("Try again", on_click=state.update, kwargs={"pages_error": None})
        elif result and text.strip() and not verdict["ok"]:
            status.caption("Out of date")
    if not result or not text.strip():
        with st.container(key="blank_page"):
            mascot("rest")
            st.caption("Your handwritten pages appear here.")
        return

    count = result["page_count"]
    state["preview_page"] = page = min(max(1, state.get("preview_page", 1)), count)
    for message in result["warnings"]:
        if message not in verdict["warnings"]:               # those are already shown under the text
            st.caption(message)
    # Two names in turn: a new name starts the animation of a page that is turned (style.css)
    with st.container(key="paper" if up_to_date else "paper_old"), st.container(key=f"leaf_{'odd' if page % 2 else 'even'}"):
        st.image(cached_preview("-".join(map(str, pages_key(result))), page - 1, result["pdf"]), width="stretch",
                 alt=f"Page {page} of {count} of your handwritten notes")
    if count == 1:
        return
    with pager:
        if count <= config.APP_MAX_TICKS:                    # a small ruler: one mark for every page
            st.html('<div class="ticks" aria-hidden="true">'
                    + "".join(f"<i{' class=here' if n == page else ''}></i>" for n in range(1, count + 1)) + "</div>", width="content")
        st.button("Previous page", icon=":material/chevron_left:", key="previous", on_click=turn_page, args=(-1, count), disabled=page == 1)
        st.number_input("Page", min_value=1, max_value=count, step=1, key="preview_page", **KEPT, label_visibility="collapsed", width=48)
        st.caption(f"of {count}", width="content")
        st.button("Next page", icon=":material/chevron_right:", key="next", on_click=turn_page, args=(1, count), disabled=page == count)


def turn_page(step, count):
    st.session_state["preview_page"] = min(max(1, st.session_state["preview_page"] + step), count)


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
                        help="The handwriting carries on below the picture.")


def current_position(key, entry):
    """The spot chosen in this entry's drop-down right now (the drop-down's key has a changing suffix)."""
    for name in st.session_state:
        if str(name).startswith(key + "_"):
            return st.session_state[name]
    return entry["after_line"]


def image_card(entry, choices):
    """Controls and a preview for one picture. Changes are copied back into the entry every run."""
    eid, key = entry["id"], lambda name: f"img{entry['id']}_{name}"
    for field, name in (("size", "size"), ("align", "align"), ("side_margin_pt", "margin"), ("space_above", "above"),
                        ("space_below", "below"), ("white_background", "white")):
        bound(entry, field, key(name))
    spot = current_position(key("pos"), entry)             # read first, so the header never lags a choice behind
    label = dict(choices).get(spot, f"After line {spot}")
    with st.expander(f"{entry['name']}  ·  {label.split(':')[0]}", expanded=True):
        picture, choice = st.columns([1, 2])
        picture.image(core.picture_preview(core.decode_image(entry)), width="stretch", alt=f"The picture {entry['name']}")
        with choice:
            entry["after_line"] = position_widget(key("pos"), choices, entry["after_line"])
            entry["align"] = st.radio("Alignment", list(image_tools.ALIGNMENTS), format_func=str.capitalize, key=key("align"),
                                      horizontal=True)
        entry["size"] = st.radio("Size", list(config.IMAGE_SIZE_LABELS), format_func=config.IMAGE_SIZE_LABELS.get,
                                 key=key("size"), horizontal=True)
        if entry["size"] == "custom":
            bound(entry, "width_pct", key("width"))
            bound(entry, "max_height_pct", key("maxh"))
            entry["width_pct"] = st.slider("Width (% of the space between the margins)", 10, 100, key=key("width"), step=5)
            entry["max_height_pct"] = st.slider("Largest height (% of the page)", 10, 100, key=key("maxh"), step=5,
                                                help="Only ever makes the whole picture smaller. It is never stretched or cropped.")
        info_slot = st.container()
        with st.container(horizontal=True):
            with st.popover("Adjust", key=key("adjust")):
                entry["side_margin_pt"] = st.slider("Side margin (points)", 0, config.IMAGE_MAX_SIDE_MARGIN_PT, key=key("margin"), step=2)
                entry["space_above"] = st.slider("Blank lines above", 0, config.IMAGE_MAX_SPACE_LINES, key=key("above"))
                entry["space_below"] = st.slider("Blank lines below", 0, config.IMAGE_MAX_SPACE_LINES, key=key("below"))
                entry["white_background"] = st.checkbox("White background behind it", key=key("white"),
                                                        help="Transparent pictures show the paper through them unless you turn this on.")
            with st.popover("Replace", key=key("swap")):
                replace = st.file_uploader("A different picture", type=list(config.APP_ALLOWED_IMAGE_TYPES),
                                           key=key(f"replace{entry.get('replaced', 0)}"),
                                           max_upload_size=config.IMAGE_MAX_BYTES // (1024 * 1024))
            st.button("Remove", key=key("remove"), on_click=remove_image, args=(eid,))
        with info_slot:
            info = core.image_report(entry)
            st.caption(f"About {info['width_in']:.1f} x {info['height_in']:.1f} inches on the page, {count_of(info['lines'], 'ruled line')}. "
                       f"The picture is {info['pixels'][0]} x {info['pixels'][1]} pixels, about {info['dpi']:.0f} dpi at this size.")
            if info["limited"]:
                st.caption(f"It was made smaller to fit {info['limited']}.")
            for message in info["warnings"]:
                st.warning(message)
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


def image_panel(text):
    """The Pictures tab: upload, preview, choose the spot, size and alignment, remove or replace."""
    state = st.session_state
    choices = core.anchor_choices(text)
    if core.clamp_anchors(state["images"], text):
        st.info("You shortened the text, so some pictures moved to the end. Check where each one goes.")
    for entry in list(state["images"]):
        image_card(entry, choices)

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
    picture, choice = st.columns([1, 2])
    picture.image(core.picture_preview(loaded), width="stretch", alt=f"The picture {upload.name}")
    with choice:
        where = position_widget("new_image_after", choices, choices[-1][0])
        for note in loaded["notes"]:
            st.caption(note)
        st.button("Insert picture", type="primary", on_click=add_image, args=(upload.name, data, where))


def workspace_screen(bar, ready):
    extraction = st.session_state["extraction"]
    with bar:
        upload = document_menu(extraction)
    handle_upload(upload)                                    # before the widgets it may give a new value to are drawn
    with bar:
        st.space("stretch")
        profile = choose_profile(ready, label_visibility="collapsed", width=150)
        layout_menu(st.session_state.get("notes_text", ""))
        download = st.empty()
    show_question(upload)
    show_read_error()
    editor, pages = st.columns(2, gap=None)                  # side by side on wide windows, stacked on narrow ones
    with editor, st.container(key="editor"):
        text_tab, images_tab = st.tabs(["Text", "Pictures"])
        with text_tab:
            text, verdict = edit_text(extraction, profile)
        with images_tab:
            image_panel(text)
    with pages, st.container(key="pages"):
        page_view(download, profile, text, verdict)
    st.html(f"<script>{(HERE / 'live_text.js').read_text(encoding='utf-8')}</script>", unsafe_allow_javascript=True)


def page_notes(bar):
    ready = ready_profiles()
    if ready and st.session_state["extraction"]:
        workspace_screen(bar, ready)
    else:
        start_screen(ready)


# ---------------------------------------------------------------------------
# Handwriting screen: the profiles there are, and making a new one
# ---------------------------------------------------------------------------

def use_profile(name):
    """Button callback: go to the notes screen with this profile chosen."""
    open_page(PAGE_NOTES)
    set_widget("profile_choice", name)
    st.session_state["created"] = None


def list_handwriting():
    st.subheader("Your handwriting")
    profiles = cached_profiles(core.profile_signature())
    if not profiles:
        st.caption("Nothing here yet. Follow the three steps to add yours.")
    for profile in profiles:
        with st.container(key=f"profile_{profile.name}", horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{profile.name}**", width=110)
            with st.container():
                if profile.ready:
                    show_sample(profile.name, "The quick brown fox")
                else:
                    st.caption(f"Not usable. {profile.problems[0]}")
            if profile.ready:
                st.button("Use", key=f"use_{profile.name}", on_click=use_profile, args=(profile.name,),
                          help=f"Write notes in the handwriting {profile.name}")
    if sys.platform == "emscripten":                         # the browser version (web/): the browser may forget its data
        st.caption("Your handwriting is kept in this browser only, on this device. Keep your filled-in template too: if the "
                   "browser's data is ever cleared, you can add it again.")


def step_progress(container):
    """Progress callback that writes 'Step n of 6' lines into a status box."""
    def show(number, label):
        container.write(f"Step {number} of {len(core.PROFILE_STEPS)}: {label}...")
    return show


def choose_template():
    """The completed template: from the file box, or the one chosen before a visit to the other screen."""
    state = st.session_state
    upload = st.file_uploader("Completed template (PDF)", type=["pdf"], key="profile_upload",
                              max_upload_size=config.APP_MAX_UPLOAD_MB)
    # Streamlit empties the box by itself while the other screen is showing, so "empty" only means the person
    # removed the file if the box was on screen last run AND held a file then.
    removed = upload is None and state["profile_uploader_was_shown"] and state["profile_upload_had_file"]
    state["profile_uploader_shown"], state["profile_upload_had_file"] = True, upload is not None
    if upload is not None:
        state["profile_file"] = {"name": core.safe_display_name(upload.name), "data": upload.getvalue()}
    elif removed:
        state["profile_file"] = None
    chosen = state["profile_file"]
    if chosen and upload is None:
        st.info(f"Using the file you chose earlier: **{chosen['name']}**.")
    return chosen


def choose_name():
    """The new profile's name, or None while it is empty or cannot be used."""
    if st.session_state.pop("name_used", False):             # it was just added: the box starts empty for the next one
        set_widget("profile_name", "")
    name = st.text_input("Name", key="profile_name", **KEPT, placeholder="for example: sam",
                         help="Letters, digits, '-' and '_'. Capital letters do not make a name different.")
    if not name.strip():
        return None
    try:
        core.validate_new_profile_name(name)
    except core.AppError as error:
        st.error(error.message)
        return None
    st.caption("This name is available.")
    return name


def create(name, chosen):
    state = st.session_state
    state["busy"], state["created"] = True, None
    workspace = core.new_workspace()
    failure = None
    try:
        with st.status("Reading your handwriting...", expanded=True) as status:
            try:
                state["created"] = core.create_profile(name, chosen["data"], workspace, progress=step_progress(st))
            except Exception as error:
                failure = core.as_app_error(error)
                status.update(label="The handwriting was not added", state="error", expanded=True)
            else:
                state["profile_file"], state["name_used"] = None, True   # used up: a new profile needs a new export
                status.update(label="Finished", state="complete", expanded=False)
        if failure:                                          # shown OUTSIDE the progress box, where it cannot be collapsed away
            show_error(failure, "The handwriting could not be added")
            st.info("Nothing was saved. Fix the problem above and try again.")
    finally:
        core.cleanup_workspace(workspace)
        state["busy"] = False


def show_created(created):
    if not core.check_profile(core.profile_directory(created["name"])):
        mascot("happy")
        st.success(f"The handwriting **{created['name']}** is ready.")
        st.button("Write notes with it", type="primary", on_click=use_profile, args=(created["name"],))
    st.button("Add another", on_click=st.session_state.update, kwargs={"created": None})
    st.caption(f"{created['samples']} of {created['expected']} samples were found. Check that they look right.")
    for message in created["warnings"]:
        st.warning(message)
    st.image(core.glyph_preview_png(created["name"]), width="stretch",
             alt=f"Overview of the handwriting {created['name']}: one labelled sample of every character")
    with st.expander("Spacing measurements"):
        word, letter = st.columns(2)
        word.metric("Word gap", f"{created['style']['word_spacing'].get('mean_pt')} pt")
        letter.metric("Letter gap", f"{created['style']['letter_spacing'].get('estimate_pt')} pt")


def add_handwriting():
    st.subheader("Add handwriting")
    if st.session_state["created"]:                          # instead of the steps, which also empties the file box
        show_created(st.session_state["created"])
        return
    st.markdown("##### 1. Get the template")
    st.write("Open it on anything that lets you write on a PDF with a pen: an iPad, an Android tablet, a touchscreen "
             "laptop or a reMarkable. You do not need a special tablet.")
    st.download_button("Download template", icon=":material/download:", data=core.template_pdf_bytes(),
                       file_name="handwriting_template.pdf", mime="application/pdf", on_click="ignore")
    st.markdown("##### 2. Fill in every box")
    st.markdown("- Pages 1 and 2: write each letter **three times**, one per box, resting on the light line.\n"
                "- Page 3: write the digits, then the sentence **in your normal handwriting**.\n"
                "- Page 4: write each symbol three times, where it normally sits (commas low, quotes high).\n"
                "- Use a **dark pen**, not a highlighter or a pencil effect.")
    st.write("Then save or export it as a **PDF** at its **original size**, with all 4 pages. "
             "Do not crop it, take a photo of it, or print and scan it.")
    st.markdown("##### 3. Add it here")
    chosen = choose_template()
    name = choose_name()
    if st.button("Add handwriting", type="primary", disabled=not (name and chosen) or st.session_state["busy"]):
        create(name, chosen)
        if st.session_state["created"]:
            st.rerun()                                       # so the list beside this shows it too


def page_profile():
    listed, new = st.columns([3, 2], gap=None)
    with listed, st.container(key="handwriting_list"):
        list_handwriting()
    with new, st.container(key="handwriting_new"):
        add_handwriting()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    start_state()
    # Remember whether the template box was on screen LAST run, then mark it as not shown for this run.
    st.session_state["profile_uploader_was_shown"] = st.session_state["profile_uploader_shown"]
    st.session_state["profile_uploader_shown"] = False
    bar = st.container(key="bar", horizontal=True, vertical_alignment="center")
    page = bar.radio("Screen", [PAGE_NOTES, PAGE_PROFILE], key="page", horizontal=True, label_visibility="collapsed")
    if page == PAGE_NOTES:
        page_notes(bar)
        if not CAN_KEEP and "profile_name" in st.session_state:
            st.session_state["profile_name"] = st.session_state["profile_name"]      # given back, so it is not forgotten
    else:
        if not CAN_KEEP:
            with st.container(key="out_of_sight"):
                page_notes(st.container())
        page_profile()


main()
