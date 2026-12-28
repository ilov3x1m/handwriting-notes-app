"""Starts Handwritten Notes on Windows and Linux: the app's server, and a window that shows it.

    pythonw launcher.py            what the shortcut runs
    python launcher.py --check     start, make sure the app answers, and stop (used by the build)

The window is Edge or Chrome without tabs or address bar. Closing it stops the app. Without either browser the app
opens in the default one, and stops by itself once no page has been open for a while.
The Mac app has its own window (mac/HandwrittenNotes.swift).
"""

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

NAME = "Handwritten Notes"
HERE = Path(__file__).resolve().parent
START_SECONDS = 120                                  # the first start on a slow or virus-scanned disk takes a while
IDLE_SECONDS = 20 * 60                               # an ordinary browser may put a tab to sleep for a while
CLOSED_SECONDS = 60                                  # the app's own window: with no page, it was closed
LOOK_SECONDS = 0.5


def data_folder():
    """Where this person's handwriting is kept. It stays when the app is updated or removed."""
    if os.environ.get("HANDWRITING_DATA_DIR"):
        return Path(os.environ["HANDWRITING_DATA_DIR"])
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / NAME
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "handwritten-notes"


def find_browser():
    """Edge or Chrome, which can show a page in a plain window. None if there is neither."""
    if sys.platform == "win32":
        roots = [os.environ.get(name) for name in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        for program in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            for root in filter(None, roots):
                if (Path(root) / program).is_file():
                    return str(Path(root) / program)
        return None
    for program in ("google-chrome", "google-chrome-stable", "microsoft-edge", "chromium", "chromium-browser"):
        path = shutil.which(program)
        if path and "/snap/" not in os.path.realpath(path) and not os.path.realpath(path).endswith("/snap"):
            return path                              # a snap may not use the app's data folder, so it is passed over
    return None


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def answers(port):
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/_stcore/health", timeout=2) as reply:
            return reply.status == 200
    except OSError:
        return False


def wait_until_ready(port):
    limit = time.time() + START_SECONDS
    while time.time() < limit:
        if answers(port):
            return True
        time.sleep(0.2)
    return False


def window_size():
    """1280 x 900, or less on a small screen."""
    width, height = 1280, 900
    if sys.platform == "win32":
        import ctypes
        screen = ctypes.windll.user32.GetSystemMetrics
        width, height = min(width, screen(0) - 40), min(height, screen(1) - 90)      # 90: the taskbar and a margin
    return f"{width},{height}"


def start_window(url, data):
    """Start Edge or Chrome as the app's window. None if there is neither."""
    browser = find_browser()
    if not browser:
        return None
    return subprocess.Popen([browser, f"--app={url}", f"--user-data-dir={data / 'window'}", "--no-first-run", "--no-default-browser-check",
                             "--disable-background-mode", f"--window-size={window_size()}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_pages():
    """How many pages are connected to the app right now."""
    from streamlit import runtime
    try:
        return runtime.get_instance()._session_mgr.num_active_sessions() if runtime.exists() else 0
    except Exception:                                # not worth stopping someone's work for
        return 1


def wait_until_unused(window=None, patience=None):
    """Return when `window` has ended, or when no page has been open for a while. True if a page was ever open.

    patience: how many seconds without a page are enough once there has been one (IDLE_SECONDS if not given).
    """
    seen, unused = False, 0
    while unused < (patience if seen and patience else IDLE_SECONDS) and (window is None or window.poll() is None):
        time.sleep(LOOK_SECONDS)
        unused += LOOK_SECONDS                       # counted, not read from the clock: that also runs while a laptop sleeps
        if open_pages():
            seen, unused = True, 0
    return seen


def show_until_closed(url, data):
    """Show the app, and return when the person is done with it."""
    window = start_window(url, data)
    shown = bool(window) and wait_until_unused(window)
    if shown:
        time.sleep(2)                                # the end of the browser's process is noticed before the end of its page
        if not open_pages():
            return                                   # it was shown, and then closed (or it crashed)
    elif window is None or window.poll():            # no such browser, or it stopped with an error before showing anything
        webbrowser.open(url)
        wait_until_unused()
        return
    # The process ended but the app is on screen: another process of the browser has taken over. That happens when a
    # window was still open, and sometimes when Edge starts for the first time.
    wait_until_unused(patience=CLOSED_SECONDS)


def show_again(url, data):
    """The app is running already: bring it back."""
    window = start_window(url, data)
    try:
        if window is None or window.wait(timeout=5):
            webbrowser.open(url)
    except subprocess.TimeoutExpired:
        pass                                         # a new window; it stays open by itself


def show_problem(message):
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, NAME, 0x10)
    else:
        print(message, file=sys.__stderr__)


def follow(port, data, note, check):
    """Runs beside the server: open the window, wait for it to close, stop everything."""
    code = 0
    try:
        if not wait_until_ready(port):
            code = 1
            if not check:
                show_problem(f"The app did not start. Please try again.\n\nDetails are in {data / 'log.txt'}")
        elif check:
            print("The app started and answers.", file=sys.__stdout__)
        else:
            note.write_text(str(port), encoding="utf-8")
            show_until_closed(f"http://localhost:{port}/", data)
    except BaseException:
        code = 1
        traceback.print_exc()
    finally:
        note.unlink(missing_ok=True)
        for stream in (sys.stdout, sys.stderr, sys.__stdout__):
            if stream:
                stream.flush()
        os._exit(code)                               # the server has no work to save: files are written at once


def main():
    check = "--check" in sys.argv
    data = data_folder()
    data.mkdir(parents=True, exist_ok=True)
    note = data / "port.txt"
    if not check and note.is_file():                 # already open? then show that one
        text = note.read_text(encoding="utf-8").strip()
        if text.isdigit() and answers(int(text)):
            show_again(f"http://localhost:{text}/", data)
            return
    os.environ["HANDWRITING_DATA_DIR"] = str(data)
    sys.dont_write_bytecode = True                   # everything was compiled when the app was built
    sys.stdout = sys.stderr = open(data / "log.txt", "w", encoding="utf-8", buffering=1)     # pythonw has nowhere to print
    port = free_port()
    threading.Thread(target=follow, args=(port, data, note, check), daemon=True).start()
    from streamlit.web import cli
    os.chdir(HERE)                                   # .streamlit/config.toml is read from here
    sys.argv = ["streamlit", "run", str(HERE / "app.py"), f"--server.port={port}", "--server.address=localhost",
                "--server.headless=true", "--server.fileWatcherType=none", "--browser.gatherUsageStats=false",
                "--global.developmentMode=false"]
    cli.main()


if __name__ == "__main__":
    main()
