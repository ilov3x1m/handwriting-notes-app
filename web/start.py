"""The browser version starts here (see build_web.py): the ordinary app, with the handwriting kept in the browser."""

import os
import runpy

os.environ["HANDWRITING_DATA_DIR"] = "/handwriting"          # a folder the browser remembers between visits
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py"), run_name="__main__")
