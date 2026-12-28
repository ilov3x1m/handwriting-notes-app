"""Builds "Handwritten Notes.app": a normal Mac app with its own Python inside, so nothing else has to be installed.

    ~/venvs/handwriting/bin/python mac/build_app.py              # build into build/
    ~/venvs/handwriting/bin/python mac/build_app.py --install    # ...and put it in /Applications

Run it with the project's own Python environment: that Python and its packages are what gets copied into the app.
Needs Xcode's command-line tools (swiftc, codesign). The app is for the kind of Mac it is built on: Apple silicon or Intel.

--install also copies the handwriting profiles in glyphs/ and samples/ into the app's data folder
(~/Library/Application Support/Handwritten Notes). Files that are already there are never changed.
"""

import argparse
import os
import platform
import plistlib
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "desktop"))
from program_files import PROGRAM_FILES, VERSION  # noqa: E402

NAME, BUNDLE_ID = "Handwritten Notes", "app.handwritten-notes"
CHIP = platform.machine()                                # arm64 (Apple silicon) or x86_64 (Intel)
BUILD = PROJECT / "build"
APP = BUILD / f"{NAME}.app"
DATA = Path.home() / "Library/Application Support" / NAME
MINIMUM_MACOS = "14.0"

SOURCES = [*PROGRAM_FILES, "mac/server.py"]

PYTHON = f"python{sys.version_info.major}.{sys.version_info.minor}"
FRAMEWORK = Path(sys.base_prefix)                       # the python.org Python this environment was made from
SKIP_STDLIB = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "site-packages", "__pycache__"}
SKIP_PACKAGES = {"pip", "__pycache__"}


def run(*command, **options):
    result = subprocess.run([str(c) for c in command], capture_output=True, text=True, **options)
    if result.returncode:
        sys.exit(f"FAILED: {' '.join(map(str, command))[:300]}\n{result.stdout}{result.stderr}")
    return result.stdout


def copy(source, target):
    """Copy a file or folder. -c shares the disk space with the original until one of them changes."""
    target.parent.mkdir(parents=True, exist_ok=True)
    run("cp", "-Rc", source, target)


def is_program(path):
    """Is this a Mach-O file (a program or a library)?"""
    if path.is_symlink() or not path.is_file():
        return False
    with open(path, "rb") as f:
        return f.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")


def linked_libraries(path):
    return [line.split(" (")[0].strip() for line in run("otool", "-L", path).splitlines()[1:] if " (" in line]


def make_relocatable(path, python):
    """Keep only the half for this kind of Mac, and look for Python's own libraries inside the app instead of /Library."""
    if "Non-fat" not in run("lipo", "-info", path):
        run("lipo", path, "-thin", CHIP, "-output", path)
    changes = []
    for library in linked_libraries(path):
        if library.startswith(str(FRAMEWORK)):
            name = "libpython.dylib" if library == str(FRAMEWORK / "Python") else Path(library).name
            changes += ["-change", library, f"@executable_path/../lib/{name}"]
    if path.parent == python / "lib":
        changes += ["-id", f"@executable_path/../lib/{path.name}"]
    if changes:
        run("install_name_tool", *changes, path)
    run("codesign", "--force", "--sign", "-", path)     # changing a file breaks its signature; Apple silicon needs one


def copy_python(python):
    library = FRAMEWORK / "lib"
    copy(FRAMEWORK / "Resources/Python.app/Contents/MacOS/Python", python / "bin/python3")
    copy(FRAMEWORK / "Python", python / "lib/libpython.dylib")
    for item in library.glob("*.dylib"):
        if not item.name.startswith("libpython"):
            copy(item, python / "lib" / item.name)
    for item in (library / PYTHON).iterdir():
        if item.name not in SKIP_STDLIB and not item.name.startswith("config-"):
            copy(item, python / "lib" / PYTHON / item.name)
    for unused in (python / "lib" / PYTHON / "lib-dynload").glob("*"):
        if unused.name.startswith(("_test", "_tkinter", "_xxtest", "xx")):
            unused.unlink()
    programs = [p for p in python.rglob("*") if is_program(p)]
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda p: make_relocatable(p, python), programs))

    packages = Path(sys.prefix) / "lib" / PYTHON / "site-packages"
    for item in packages.iterdir():
        if item.name not in SKIP_PACKAGES and not item.name.startswith("pip-"):
            copy(item, python / "lib" / PYTHON / "site-packages" / item.name)


def check_self_contained(python):
    """Every library must come from the app itself or from macOS."""
    def outside(path):
        return [f"{path.name} -> {lib}" for lib in linked_libraries(path)
                if lib.startswith("/") and not lib.startswith(("/usr/lib/", "/System/")) and Path(lib).name != path.name]
    def too_new(path):
        found = [line.split()[1] for line in run("otool", "-l", path).splitlines() if line.strip().startswith("minos")]
        return [f"{path.name} needs macOS {v}" for v in found if tuple(map(int, v.split("."))) > tuple(map(int, MINIMUM_MACOS.split(".")))]
    programs = [p for p in python.rglob("*") if is_program(p)]
    with ThreadPoolExecutor(6) as pool:
        problems = sum(pool.map(outside, programs), [])
        newer = sum(pool.map(too_new, programs), [])
    if problems:
        sys.exit("These libraries would be missing on another Mac:\n" + "\n".join(problems[:20]))
    if newer:
        print(f"Warning: parts of this build do not run on macOS {MINIMUM_MACOS}. Build on an older macOS to share it:\n" + "\n".join(newer[:20]))
        if "--share" in sys.argv:
            sys.exit(1)


def build():
    if not (Path(sys.prefix) / "pyvenv.cfg").exists() or not (FRAMEWORK / "Resources/Python.app").exists():
        sys.exit("Run this with the project's environment, made from a python.org Python: ~/venvs/handwriting/bin/python mac/build_app.py")
    shutil.rmtree(APP, ignore_errors=True)
    contents = APP / "Contents"
    resources, python = contents / "Resources", contents / "Resources/python"
    (contents / "MacOS").mkdir(parents=True)
    resources.mkdir()

    print("Copying Python and its packages...")
    copy_python(python)
    check_self_contained(python)

    print("Copying the app...")
    for name in SOURCES:
        copy(PROJECT / name, resources / "app" / name.removeprefix("mac/"))
    # Compiled ahead of time: a faster start, and nothing is ever written inside the app (that would break its signature).
    run(python / "bin/python3", "-m", "compileall", "-q", "-j", "6", "--invalidation-mode", "unchecked-hash",
        python / "lib" / PYTHON, resources / "app", env={"PYTHONHOME": str(python), "PATH": "/usr/bin:/bin"})

    print("Building the window...")
    run(sys.executable, "-B", PROJECT / "mac/make_icon.py", resources / "AppIcon.icns")
    run("swiftc", "-O", "-target", f"{CHIP}-apple-macos{MINIMUM_MACOS}", PROJECT / "mac/HandwrittenNotes.swift", "-o", contents / "MacOS" / NAME)
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump({
            "CFBundleName": NAME, "CFBundleDisplayName": NAME, "CFBundleExecutable": NAME, "CFBundleIdentifier": BUNDLE_ID,
            "CFBundleIconFile": "AppIcon", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION, "LSMinimumSystemVersion": MINIMUM_MACOS, "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.productivity",
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},      # the window talks to its own server only
        }, f)
    run("codesign", "--force", "--sign", "-", APP)
    run("codesign", "--verify", "--strict", APP)
    print(f"Built {APP}")


def install():
    target = Path("/Applications") / APP.name
    if target.exists():
        with open(target / "Contents/Info.plist", "rb") as f:
            if plistlib.load(f).get("CFBundleIdentifier") != BUNDLE_ID:
                sys.exit(f"{target} is a different app; it was left alone.")
        if subprocess.run(["pgrep", "-f", f"{target}/Contents/MacOS/"], capture_output=True).returncode == 0:
            sys.exit(f"{NAME} is open. Quit it first, then run this again.")
        shutil.rmtree(target)
    copy(APP, target)
    copied = 0
    for folder in ("glyphs", "samples"):
        for item in sorted((PROJECT / folder).glob("*")):
            if not item.name.startswith(".") and not (DATA / folder / item.name).exists():
                copy(item, DATA / folder / item.name)
                copied += folder == "glyphs"
    print(f"Installed {target}\nCopied {copied} handwriting profile(s) to {DATA}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the Mac app.")
    parser.add_argument("--share", action="store_true", help="for other people's Macs: stop if a part needs a newer macOS")
    parser.add_argument("--install", action="store_true", help="also put it in /Applications and copy your profiles")
    options = parser.parse_args()
    os.chdir(PROJECT)
    build()
    if options.install:
        install()
