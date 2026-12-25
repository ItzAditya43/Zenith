"""The packaged backend stops when the app that started it is gone."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.name != "posix", reason="POSIX only")
def test_stops_with_its_parent():
    app = subprocess.Popen(["sleep", "60"])
    code = "import run_frozen, time; run_frozen._stop_with_the_app(); print('up', flush=True); time.sleep(30)"
    back = subprocess.Popen([sys.executable, "-c", code], cwd=BACKEND, stdout=subprocess.PIPE,
                            env={**os.environ, "ZENITH_PARENT_PID": str(app.pid)})
    try:
        assert back.stdout and back.stdout.readline() == b"up\n"
        app.kill()
        app.wait()
        assert back.wait(timeout=10) != 0
    finally:
        back.kill()
        app.kill()
