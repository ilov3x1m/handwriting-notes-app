"""Starts the Streamlit app for the Mac app's window:  python server.py <port>

Stops by itself if the Mac app disappears (a crash or a force quit), so nothing is left running.
"""

import os
import sys
import threading
import time
from pathlib import Path


def stop_with_the_app(parent):
    while os.getppid() == parent:
        time.sleep(1)
    os._exit(0)


def main():
    threading.Thread(target=stop_with_the_app, args=(os.getppid(),), daemon=True).start()
    from streamlit.web import cli
    app = Path(__file__).resolve().with_name("app.py")
    sys.argv = ["streamlit", "run", str(app), f"--server.port={int(sys.argv[1])}", "--server.address=localhost",
                "--server.headless=true", "--server.fileWatcherType=none", "--browser.gatherUsageStats=false",
                "--global.developmentMode=false"]
    sys.exit(cli.main())


if __name__ == "__main__":
    main()
