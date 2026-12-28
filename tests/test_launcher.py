"""Tests for the Windows and Linux starter (desktop/launcher.py): which window it opens, and when it stops."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "desktop"))
import launcher  # noqa: E402

URL = "http://localhost:1/"


class FakeWindow:
    """A browser process that ends with `code` after it was looked at `looks` times."""

    def __init__(self, code, looks):
        self.code, self.looks = code, looks

    def poll(self):
        self.looks -= 1
        return None if self.looks > 0 else self.code


class TestShowing(unittest.TestCase):
    def show(self, window, pages):
        """Run show_until_closed; return the addresses opened in the ordinary browser. self.waited = seconds it took."""
        pages, self.waited = iter(pages), 0

        def sleep(seconds):
            self.waited += seconds

        with mock.patch.object(launcher, "start_window", return_value=window), \
             mock.patch.object(launcher, "open_pages", side_effect=lambda: next(pages, 0)), \
             mock.patch.object(launcher.time, "sleep", sleep), \
             mock.patch.object(launcher.webbrowser, "open") as browser:
            launcher.show_until_closed(URL, Path("."))
        return [call.args[0] for call in browser.call_args_list]

    def test_closing_the_window_ends_the_app(self):
        self.assertEqual(self.show(FakeWindow(0, looks=5), [0, 1, 1]), [])

    def test_a_window_that_crashed_is_not_opened_again_somewhere_else(self):
        self.assertEqual(self.show(FakeWindow(15, looks=5), [0, 1, 1]), [])

    def test_a_window_that_moves_to_another_process_keeps_the_app(self):
        """The process that was started ends, but its page is still open: stop only when the page is gone."""
        self.assertEqual(self.show(FakeWindow(0, looks=3), [1] * 2000), [])
        self.assertTrue(1000 < self.waited < 1070, self.waited)

    def test_a_browser_that_cannot_start_is_replaced_by_the_ordinary_one(self):
        self.assertEqual(self.show(FakeWindow(1, looks=2), []), [URL])

    def test_without_edge_or_chrome_the_ordinary_browser_is_used(self):
        self.assertEqual(self.show(None, [1, 1]), [URL])
        self.assertGreater(self.waited, 15 * 60)             # its tab may only be asleep

    def test_a_window_that_was_still_open_takes_over_without_a_second_one(self):
        self.assertEqual(self.show(FakeWindow(0, looks=1), [0] * 300 + [1, 1]), [])     # 2.5 minutes until it shows
        self.assertTrue(150 < self.waited < 220, self.waited)                            # then closed: stops soon after


class TestSleepingLaptop(unittest.TestCase):
    def test_the_app_is_still_there_after_the_laptop_slept(self):
        """The clock jumps nine hours between two looks; the window is still open, so the app must go on."""
        clock, pages = [0.0], iter([1, 1, 1, 1])

        def sleep(seconds):
            clock[0] += seconds + (9 * 3600 if clock[0] == launcher.LOOK_SECONDS else 0)

        window = FakeWindow(0, looks=5)
        with mock.patch.object(launcher.time, "sleep", sleep), mock.patch.object(launcher.time, "time", lambda: clock[0]), \
             mock.patch.object(launcher.time, "monotonic", lambda: clock[0]), \
             mock.patch.object(launcher, "open_pages", side_effect=lambda: next(pages, 0)):
            self.assertTrue(launcher.wait_until_unused(window))
        self.assertEqual(window.looks, 0)                    # it returned because the window closed, not because of the clock


class TestStarting(unittest.TestCase):
    def test_a_second_start_shows_the_running_app_and_starts_no_server(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict("os.environ", {"HANDWRITING_DATA_DIR": folder}), \
             mock.patch.object(sys, "argv", ["launcher.py"]), mock.patch.object(launcher, "answers", return_value=True), \
             mock.patch.object(launcher, "show_again") as again, mock.patch.object(launcher, "free_port") as port:
            Path(folder, "port.txt").write_text("4321")
            launcher.main()
        self.assertEqual(again.call_args.args[0], "http://localhost:4321/")
        port.assert_not_called()

    def test_the_handwriting_is_kept_outside_the_program(self):
        with mock.patch.dict("os.environ", {"HANDWRITING_DATA_DIR": ""}):
            self.assertNotIn(PROJECT, [launcher.data_folder(), *launcher.data_folder().parents])


if __name__ == "__main__":
    unittest.main()
