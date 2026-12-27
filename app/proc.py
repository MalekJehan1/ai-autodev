"""Run a command to completion without ever hanging on its leftovers."""
import os
import signal
import subprocess
import tempfile


def kill_tree(p):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    p.wait()


def run(argv, cwd=None, timeout=None, input=None, env=None, shell=False):
    """Like subprocess.run(capture_output=True), except that:
    - a timeout kills the whole tree (killing only cmd.exe left node/vitest running);
    - output goes to files, so a server an agent left open cannot hold the pipe and block us."""
    with tempfile.TemporaryDirectory(prefix="autodev-", ignore_cleanup_errors=True) as tmp:
        files = {name: os.path.join(tmp, name) for name in ("in", "out", "err")}
        with open(files["in"], "w", encoding="utf-8", newline="") as f:
            f.write(input or "")

        def read(name):
            with open(files[name], encoding="utf-8", errors="replace") as f:
                return f.read()
        with open(files["in"], "rb") as i, open(files["out"], "wb") as o, open(files["err"], "wb") as e:
            p = subprocess.Popen(argv, cwd=cwd, shell=shell, env=env, stdin=i, stdout=o, stderr=e,
                                 start_new_session=os.name != "nt")
            try:
                p.wait(timeout)
            except subprocess.TimeoutExpired:
                kill_tree(p)
                raise subprocess.TimeoutExpired(argv, timeout, read("out"), read("err")) from None
        return subprocess.CompletedProcess(argv, p.returncode, read("out"), read("err"))
