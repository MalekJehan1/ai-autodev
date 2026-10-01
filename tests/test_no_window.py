import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: F401  (installs the hidden-console default)

if os.name == "nt":
    seen = []
    with patch("subprocess._winapi.CreateProcess", side_effect=lambda *a: seen.append(a[5]) or (_ for _ in ()).throw(OSError("stop"))):
        for kwargs in ({}, {"creationflags": subprocess.CREATE_NEW_CONSOLE}):
            try:
                subprocess.run(["cmd", "/c", "exit"], **kwargs)
            except OSError:
                pass
    assert seen[0] & subprocess.CREATE_NO_WINDOW, "child must start without a window"
    assert seen[1] & subprocess.CREATE_NEW_CONSOLE and not seen[1] & subprocess.CREATE_NO_WINDOW
    # Real run still works and returns output.
    assert subprocess.run(["cmd", "/c", "echo ok"], capture_output=True, text=True).stdout.strip() == "ok"
print("PASS: subprocesses start without console windows unless flags are explicit")
