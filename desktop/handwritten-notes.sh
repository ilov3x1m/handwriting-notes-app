#!/bin/sh
# Starts Handwritten Notes. Nothing has to be installed.
here="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
exec env -u PYTHONHOME -u PYTHONPATH PYTHONNOUSERSITE=1 "$here/python/bin/python3" "$here/app/launcher.py" "$@"
