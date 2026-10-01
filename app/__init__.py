import os
import subprocess

if os.name == "nt":
    # The server runs under pythonw.exe (no console), so every console program it
    # starts (git, codex, claude, go, test.cmd) would flash its own cmd window.
    # Default all child processes to a hidden console; grandchildren inherit it.
    _popen_init = subprocess.Popen.__init__

    def _popen_no_window(self, *args, **kwargs):
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        _popen_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = _popen_no_window
