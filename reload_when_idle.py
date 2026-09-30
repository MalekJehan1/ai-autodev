"""One-shot native deployment helper; does not interrupt active jobs."""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE=Path(__file__).resolve().parent
while True:
    try:
        with urllib.request.urlopen('http://localhost:8000/jobs',timeout=10) as response:
            jobs=json.load(response)
        if not any(j['status'] in ('running','queued') for j in jobs):
            break
    except Exception:
        pass
    time.sleep(10)
# The controller was stopped by the deployer before this helper was launched.
script=r"""
$servers=@(Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'autodev-venv.*run_server.py' });
foreach ($server in $servers) { Stop-Process -Id $server.ProcessId -ErrorAction SilentlyContinue }
"""
subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],check=True)
subprocess.Popen([sys.executable,str(BASE/'run_server.py')],cwd=BASE,creationflags=subprocess.CREATE_NO_WINDOW)
