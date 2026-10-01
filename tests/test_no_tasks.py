import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.orchestrator import pending_changes

with tempfile.TemporaryDirectory() as d:
    run = lambda *a: subprocess.run(["git", *a], cwd=d, capture_output=True, check=True)
    run("init", "-q"); run("config", "user.email", "t@t"); run("config", "user.name", "t")
    gen = Path(d, "apps/client/windows/flutter"); gen.mkdir(parents=True)
    (gen / "generated_plugin_registrant.cc").write_text("a")
    Path(d, "TODO.md").write_text("x")
    run("add", "-A"); run("commit", "-qm", "init")
    assert pending_changes(d) == []
    # Flutter regenerating plugin registrants is not work to validate or publish.
    (gen / "generated_plugin_registrant.cc").write_text("b")
    assert pending_changes(d) == []
    Path(d, "TODO.md").write_text("y")
    assert pending_changes(d) == ["TODO.md"]
print("PASS: a cycle without tasks skips review/commit unless real changes are pending")
