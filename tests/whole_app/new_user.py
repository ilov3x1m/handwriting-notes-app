"""Does what a new user does, in a real browser window, and stops with an error if anything is wrong.

    python tests/whole_app/new_user.py http://localhost:8501/ --browser chromium --pictures shots/

Adds a handwriting from a filled-in template, writes notes, opens a PowerPoint and a PDF, downloads the pages, and
reloads to see that the handwriting was kept. Works for the installed apps and for the browser version alike.
Needs: pip install playwright, and playwright install <browser>. All inputs are synthetic (tests/app_fixtures.py).
"""

import argparse
import sys
import tempfile
import time
from pathlib import Path

import pymupdf
from playwright.sync_api import expect, sync_playwright

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2])]
import app_fixtures as fx  # noqa: E402

TEXT = "Cells are small.\n* They have a membrane\n* 3 + 4 = 7"


def ink(pdf_page):
    """How many clearly dark pixels a page has."""
    return sum(1 for value in pdf_page.get_pixmap(colorspace=pymupdf.csGRAY).samples if value < 110)


def save_pdf(page, folder, name):
    button = page.locator(".st-key-download button").first
    expect(button).to_be_enabled(timeout=120_000)
    with page.expect_download(timeout=120_000) as waiting:
        button.click()
    path = folder / name
    waiting.value.save_as(path)
    with pymupdf.open(path) as document:
        assert document.page_count >= 1 and ink(document[0]) > 200, f"{name} looks empty"
        return document.page_count, waiting.value.suggested_filename


def run(url, browser_name, channel, device, pictures, slow):
    folder = Path(tempfile.mkdtemp())
    started = time.time()

    def step(message):
        print(f"{time.time() - started:6.1f} s  {message}", flush=True)

    with sync_playwright() as p:
        browser = getattr(p, browser_name).launch(**({"channel": channel} if channel else {}))
        options = dict(p.devices[device]) if device else {"viewport": {"width": 1280, "height": 860}}
        options.pop("default_browser_type", None)
        page = browser.new_context(accept_downloads=True, **options).new_page()
        page.set_default_timeout(60_000 if slow else 30_000)
        problems = []
        page.on("pageerror", lambda error: problems.append(str(error)))

        def picture(name):
            if pictures:
                pictures.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=pictures / f"{name}.png")

        try:
            page.goto(url)
            page.get_by_role("button", name="Add my handwriting").click(timeout=240_000)
            step("the app opened with no handwriting")
            with page.expect_download() as waiting:
                page.get_by_role("button", name="Download template").click()
            waiting.value.save_as(folder / "template.pdf")
            with pymupdf.open(folder / "template.pdf") as blank:
                assert blank.page_count == 4
            picture("1_add_handwriting")

            page.locator('input[type=file]').first.set_input_files(
                {"name": "my template.pdf", "mimeType": "application/pdf", "buffer": fx.make_completed_template_bytes()})
            page.get_by_role("textbox", name="Name").fill("friend")
            page.get_by_role("textbox", name="Name").press("Enter")
            expect(page.get_by_text("This name is available.")).to_be_visible()
            page.get_by_role("button", name="Add handwriting").click()
            page.get_by_role("button", name="Write notes with it").click(timeout=240_000)
            step("a handwriting was added from the template")

            page.get_by_role("button", name="Write my own text").click()
            editor = page.locator(".st-key-notes_text textarea")
            editor.click()
            editor.press_sequentially(TEXT, delay=15)
            expect(page.locator(".st-key-paper img")).to_be_visible(timeout=120_000)       # follows the typing by itself
            count, name = save_pdf(page, folder, "typed.pdf")
            step(f"typed text became {count} page(s), saved as {name}")
            picture("2_typed_text")

            page.locator(".st-key-bar").get_by_text("Handwriting", exact=True).first.click()
            expect(page.get_by_text("Your handwriting", exact=True)).to_be_visible()
            page.locator(".st-key-bar").get_by_text("Notes", exact=True).first.click()
            expect(editor).to_have_value(TEXT)
            step("the text survived a visit to the other screen")

            for kind, data in (("pptx", fx.make_pptx_bytes()), ("pdf", fx.make_pdf_bytes())):
                page.locator(".st-key-new_notes button").first.click()
                discard = page.get_by_role("button", name="Discard and start new")
                box = page.locator(".st-key-start input[type=file]")
                expect(discard.or_(page.locator(".st-key-start"))).to_be_visible()
                if discard.is_visible():
                    discard.click()
                box.wait_for(state="attached")
                page.wait_for_timeout(1000)                  # a person needs longer than this to find a file; one given in
                #                                              the first 1/20 s, while the box is being replaced, can get lost
                box.set_input_files({"name": f"lesson.{kind}", "mimeType": "application/octet-stream", "buffer": data})
                expect(editor).not_to_have_value("", timeout=120_000)
                count, name = save_pdf(page, folder, f"{kind}.pdf")
                step(f"a {kind} became {count} page(s), saved as {name}")
            picture("3_slides")

            time.sleep(3)                                    # the browser version stores its files just after a run
            page.reload()
            expect(page.get_by_role("button", name="Write my own text")).to_be_visible(timeout=240_000)
            step("the handwriting was still there after reloading")
            picture("4_after_reload")
        except Exception:
            picture("failed")
            print("\n".join(problems[-5:]) or "no script errors on the page")
            print(page.locator("body").inner_text()[:1500])
            raise
        finally:
            browser.close()
    print("Everything worked.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Use the app like a new user would.")
    parser.add_argument("url")
    parser.add_argument("--browser", default="chromium", choices=["chromium", "firefox", "webkit"])
    parser.add_argument("--channel", help="an installed browser instead, for example msedge")
    parser.add_argument("--device", help='for example "iPad Pro 11"')
    parser.add_argument("--pictures", type=Path, help="folder for screenshots")
    parser.add_argument("--slow", action="store_true", help="wait longer (the browser version)")
    o = parser.parse_args()
    run(o.url, o.browser, o.channel, o.device, o.pictures, o.slow)
