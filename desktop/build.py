"""Builds the app for Windows or Linux: a folder with its own Python inside, so nothing else has to be installed.

    python desktop/build.py          (run it on the system you build for; 64-bit Intel/AMD)

The result is "build/Handwritten Notes/". On Windows desktop/installer.iss turns it into an installer; on Linux it is
packed as handwritten-notes.tar.gz. The Mac app is built by mac/build_app.py.

Windows uses python.org's own "embeddable" Python, Linux the portable Python from python-build-standalone.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from program_files import PROGRAM_FILES  # noqa: E402

NAME = "Handwritten Notes"
TARGET = PROJECT / "build" / NAME
WINDOWS = sys.platform == "win32"
VERSION = "{}.{}.{}".format(*sys.version_info)
SHORT = f"{sys.version_info.major}{sys.version_info.minor}"


def download(url):
    print("Getting", url)
    headers = {"User-Agent": "handwriting-notes-build"}
    if url.startswith("https://api.github.com/") and os.environ.get("GITHUB_TOKEN"):      # GitHub limits visitors without one
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=120) as reply:
        return reply.read()


def windows_python():
    data = download(f"https://www.python.org/ftp/python/{VERSION}/python-{VERSION}-embed-amd64.zip")
    zipfile.ZipFile(io.BytesIO(data)).extractall(TARGET / "python")
    # This file lists where the embedded Python looks for modules; nothing outside the app is ever used.
    (TARGET / "python" / f"python{SHORT}._pth").write_text(f"python{SHORT}.zip\n.\nLib/site-packages\n../app\n", encoding="utf-8")
    return TARGET / "python/Lib/site-packages"


def linux_python():
    latest = json.loads(download("https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest"))
    ending = "-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
    start = f"cpython-{sys.version_info.major}.{sys.version_info.minor}."
    asset = next(a for a in latest["assets"] if a["name"].startswith(start) and a["name"].endswith(ending))
    with tarfile.open(fileobj=io.BytesIO(download(asset["browser_download_url"])), mode="r:gz") as archive:
        archive.extractall(TARGET, filter="tar")                       # makes the folder "python"
    return TARGET / f"python/lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"


def build():
    shutil.rmtree(TARGET, ignore_errors=True)
    TARGET.mkdir(parents=True)
    packages = windows_python() if WINDOWS else linux_python()
    subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:", "--no-compile",
                    "--target", packages, "-r", PROJECT / "requirements.txt", "-c", PROJECT / "desktop/versions.txt"], check=True)
    for name in PROGRAM_FILES:
        source, target = PROJECT / name, TARGET / "app" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target) if source.is_dir() else shutil.copyfile(source, target)
    shutil.copyfile(PROJECT / "desktop/launcher.py", TARGET / "app/launcher.py")
    if WINDOWS:
        from PIL import Image
        Image.open(PROJECT / "icon.png").convert("RGBA").resize((256, 256), Image.LANCZOS).save(
            TARGET / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
        python = TARGET / "python/python.exe"
    else:
        for name in ("handwritten-notes.sh", "add-to-menu.sh"):
            shutil.copyfile(PROJECT / "desktop" / name, TARGET / name)
            (TARGET / name).chmod(0o755)
        python = TARGET / "python/bin/python3"
    # Compiled now: a faster first start, and nothing is written into the program folder later.
    subprocess.run([python, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash", packages, TARGET / "app"])
    if not WINDOWS:
        with tarfile.open(PROJECT / "build/handwritten-notes.tar.gz", "w:gz", compresslevel=6) as archive:
            archive.add(TARGET, arcname="handwritten-notes")
    print(f"Built {TARGET}")


if __name__ == "__main__":
    build()
