import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.queue import rejection_from_logs, test_command_from_logs
from app.orchestrator import REJECTED, TEST_COMMAND_MARK

# Old logs: an agent grep after phase 3 must not become the test command.
old = ["--- FASE 2: CODANDO", "$ go build ./...", "--- FASE 3: TESTES + CORRECAO ---", "$ .\test.cmd",
       "--- FASE 4: REVISAO ---", '$ grep -rn "installSession" apps/client/lib',
       "RETOMADA", "--- FASE 3: TESTES + CORRECAO ---", '$ grep -rn "installSession" apps/client/lib']
assert test_command_from_logs(old) == ".\test.cmd"
assert test_command_from_logs(old + [TEST_COMMAND_MARK + "./scripts/test.sh", "$ grep x"]) == "./scripts/test.sh"
assert test_command_from_logs(["--- FASE 1", "$ ls"]) is None
refused = f"FALHA: RuntimeError: {REJECTED}['porta torta']"
assert rejection_from_logs(["RETOMADA: x", refused]) == "['porta torta']"
assert rejection_from_logs([refused, "RETOMADA: x", "FALHA: RuntimeError: testes"]) == "" == rejection_from_logs([refused, "RETOMADA: x"])
print("PASS: resume uses the real test suite command")
