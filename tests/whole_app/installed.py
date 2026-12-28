"""Starts an INSTALLED app the way its icon does, uses it like a new user, closes it, and checks that it really stopped.

    python tests/whole_app/installed.py --browser webkit --pictures shots -- open -n "/Applications/Handwritten Notes.app"

What follows -- is the command that starts the app. Used by the build on GitHub for Windows, macOS and Linux.
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
import new_user  # noqa: E402


def find_server():
    """(process, port) of the running app, found the way it listens: a python of the app with a local port."""
    for process in psutil.process_iter(["cmdline"]):
        line = " ".join(process.info["cmdline"] or [])
        if "launcher.py" in line or "server.py" in line:
            if "installed.py" in line:
                continue
            try:
                for connection in process.net_connections(kind="tcp"):
                    if connection.status == psutil.CONN_LISTEN:
                        assert connection.laddr.ip in ("127.0.0.1", "::1"), f"other computers could reach {connection.laddr}"
                        return process, connection.laddr.port
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                pass
    return None


def wait_for(check, seconds, what):
    limit = time.time() + seconds
    while time.time() < limit:
        result = check()
        if result:
            return result
        time.sleep(0.5)
    raise SystemExit(f"FAILED: {what} (waited {seconds} s)")


def app_window():
    """The app's own window: the Mac app itself, or Edge or Chrome started with --app."""
    for process in psutil.process_iter(["name", "cmdline"]):
        line = " ".join(process.info["cmdline"] or [])
        if "installed.py" in line:                       # this script: the app's name is in its own command
            continue
        if ("--app=http://localhost" in line and "--type=" not in line) or line.rstrip().endswith("MacOS/Handwritten Notes"):
            return process
    return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Try an installed app.")
    parser.add_argument("--browser", default="chromium")
    parser.add_argument("--channel")
    parser.add_argument("--pictures", type=Path)
    parser.add_argument("command", nargs="+")
    o = parser.parse_args()

    started = time.time()
    subprocess.Popen(o.command)
    server, port = wait_for(find_server, 150, "the app did not start")
    print(f"The app is running on port {port} after {time.time() - started:.0f} s")
    window = wait_for(app_window, 60, "the app's window did not open")
    print("Its window is open:", window.name())
    time.sleep(5)
    if o.pictures:
        o.pictures.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "darwin":
                subprocess.run(["screencapture", "-x", str(o.pictures / "0_window.png")], check=False)
            else:
                from PIL import ImageGrab
                ImageGrab.grab().save(o.pictures / "0_window.png")
        except Exception as error:                   # only a picture
            print("No picture of the window:", error)
    new_user.run(f"http://localhost:{port}/", o.browser, o.channel, None, o.pictures, False)

    window = app_window()
    assert window, "the window closed by itself"
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(window.pid)], check=True)        # without /F: like clicking the X
    else:
        window.terminate()
    closed = time.time()                             # usually a second; about a minute if Edge changed processes (see launcher.py)
    wait_for(lambda: not server.is_running() or server.status() == psutil.STATUS_ZOMBIE, 90, "the app kept running after its window was closed")
    print(f"Closing the window stopped the app after {time.time() - closed:.0f} s.")
