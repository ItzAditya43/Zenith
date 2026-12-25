"""Entry point for the PyInstaller-frozen backend (see zenith-backend.spec).

Runs the same FastAPI app the Docker image does, but as a standalone binary the
desktop shell launches as a sidecar. The port is fixed so the Tauri front end
knows where to reach it; ZENITH_DATA_DIR (or the legacy CORTEX_DATA_DIR) should
be set by the shell to the platform's app-data directory before launch.
"""
import os
import sys

if len(sys.argv) == 3 and sys.argv[1] == "--replay":
    # A replay of a recorded agent run, started by the running app. It needs
    # its own data folder set before anything else is imported.
    from app.replay import child
    raise SystemExit(child(sys.argv[2]))

import uvicorn

# Import the app object directly (not via the "app.main:app" string) so
# PyInstaller's static analysis follows it and bundles app.* + all routers.
from app.main import app as fastapi_app


def _stop_with_the_app() -> None:
    """Quit when the desktop app that started us is gone. A normal quit stops
    us already; this covers it being killed or crashing, which used to leave
    an old backend answering on the port."""
    import os
    import signal
    import threading
    import time

    try:
        parent = int(os.environ.get("ZENITH_PARENT_PID", ""))
    except ValueError:
        return
    if os.name != "posix" or parent <= 1:  # on Windows, os.kill(pid, 0) would end that process
        return

    def watch() -> None:
        while True:
            time.sleep(3)
            try:
                os.kill(parent, 0)
            except ProcessLookupError:
                os.kill(os.getpid(), signal.SIGTERM)
                return
            except PermissionError:
                pass  # still there

    threading.Thread(target=watch, daemon=True).start()


def main() -> None:
    _stop_with_the_app()
    port = int(os.environ.get("ZENITH_PORT") or os.environ.get("CORTEX_PORT") or "8420")
    # 127.0.0.1 only by default — a desktop app's backend shouldn't be exposed
    # to the network unless the user deliberately opts into LAN access.
    host = os.environ.get("ZENITH_BIND") or os.environ.get("CORTEX_BIND") or "127.0.0.1"
    uvicorn.run(fastapi_app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
