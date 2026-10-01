import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.orchestrator import sh
from app.tools.sandbox import Sandbox

# 0x8d is undefined in cp1252 (the Windows default) and crashed the review phase.
emit = f'"{sys.executable}" -c "import sys;sys.stdout.buffer.write(bytes([111,107,32,0x8d,32,0xc3,0xa7]))"'
with tempfile.TemporaryDirectory() as d:
    out = sh(emit, d)
    assert out.startswith("ok ") and "ç" in out, out
    run = Sandbox(d).run(emit)
    assert run.startswith("exit_code=0") and "ç" in run, run
print("PASS: command output with non-cp1252 bytes is decoded as UTF-8 without crashing")
