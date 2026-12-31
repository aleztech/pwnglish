"""Set up whatever is missing, start the app and open it in the browser."""
import sys
import threading
import webbrowser

import httpx
import uvicorn

from . import setup

PORT = 8795
URL = f"http://localhost:{PORT}"


def running() -> bool:
    try:
        return httpx.get(f"{URL}/api/progress", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def main() -> int:
    if running():
        print(f"Pwnglish is already running at {URL}")
        webbrowser.open(URL)
        return 0
    try:
        setup.ensure()
    except setup.SetupError as problem:
        print(f"\n{problem}", file=sys.stderr)
        return 1
    print(f"\nPwnglish is ready at {URL}\nLeave this window open while you use it. Ctrl+C stops it.\n")
    threading.Timer(2, webbrowser.open, (URL,)).start()
    uvicorn.run("coach.app:app", port=PORT, log_level="warning")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
