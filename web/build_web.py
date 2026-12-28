"""Builds the browser version into site/: the same Python files, run inside the web page itself.

    python web/build_web.py

Nothing is uploaded when someone uses it: stlite (Streamlit on Pyodide) runs the app in the visitor's own browser.
The versions are pinned together. stlite 1.11.0 is the newest whose Python has a PyMuPDF, and reportlab 5.1.0 the
newest that accepts its Pillow; check both before changing either.
"""

import json
import shutil
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "desktop"))
from program_files import PROGRAM_FILES  # noqa: E402

SITE = PROJECT / "site"
STLITE = "https://cdn.jsdelivr.net/npm/@stlite/browser@1.11.0/build"
REQUIREMENTS = ["pymupdf", "numpy", "pillow", "lxml", "reportlab==5.1.0", "python-pptx"]


def build():
    shutil.rmtree(SITE, ignore_errors=True)
    names = []
    for name in PROGRAM_FILES:
        source = PROJECT / name
        for path in sorted(source.rglob("*")) if source.is_dir() else [source]:
            if path.is_file() and not name.startswith(".streamlit"):
                names.append(path.relative_to(PROJECT).as_posix())
    for name in names:
        (SITE / "app" / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT / name, SITE / "app" / name)
    shutil.copyfile(PROJECT / "web/start.py", SITE / "app/start.py")
    shutil.copyfile(PROJECT / "icon.png", SITE / "icon.png")
    shutil.copyfile(PROJECT / ".streamlit/config.toml", SITE / "app/config.toml")       # a web server may hide a folder that starts with a dot
    options = {
        "requirements": REQUIREMENTS,
        "entrypoint": "start.py",
        "files": {name: {"url": f"./app/{name}"} for name in ["start.py", *names]}
                 | {".streamlit/config.toml": {"url": "./app/config.toml"}},
        "idbfsMountpoints": ["/handwriting"],
        "disableProgressToasts": True,
    }
    page = (PROJECT / "web/index.html").read_text(encoding="utf-8")
    (SITE / "index.html").write_text(page.replace("STLITE", STLITE).replace("OPTIONS", json.dumps(options, indent=2)), encoding="utf-8")
    (SITE / ".nojekyll").write_text("")              # GitHub Pages: serve the files as they are
    print(f"Built {SITE} ({len(names) + 1} program files)")


if __name__ == "__main__":
    build()
