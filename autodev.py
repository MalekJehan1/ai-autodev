"""Controle do AutoDev: python autodev.py [status|painel|pausar|continuar|log|proxima|reiniciar|prints N]

painel: abre no navegador a pagina com a tarefa atual, a fila e os prints.

prints N: abre no navegador os prints da issue N.

reiniciar: espera o job atual terminar e sobe o servidor com o codigo e a configuracao novos (Windows)."""
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

from app.continuous import PAUSE, STATE, api, settings

STATUS = {"working": "trabalhando", "idle": "sem issue pronta, de olho", "paused": "pausado", "disabled": "desligado",
          "retry_wait": "vai tentar de novo sozinho", "base_quebrada": "esperando a branch passar nos testes",
          "pausa": "pausa de 6 horas depois de falhas seguidas", "blocked": "parado", "complete": "sem trabalho"}


def status():
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    kind = "paused" if PAUSE.exists() else state.get("status")
    print("Estado:", STATUS.get(kind, kind))
    issue = state.get("issue")
    if issue:
        print(f"Issue:  #{issue['number']} {issue['title']} (job {issue['job_id']})")
    if state.get("error"):
        print("Aviso: ", state["error"][:300])
    try:
        running = [j["id"] for j in api("/jobs") if j["status"] in ("running", "queued")]
        print("Job rodando:", ", ".join(running) or "nenhum")
    except (urllib.error.URLError, OSError):
        print("Servidor desligado. Ligue com: schtasks /run /tn AutoDev")


def follow():
    jobs = api("/jobs")
    if not jobs:
        return print("Nenhum job ainda.")
    job, since = jobs[0]["id"], 0
    while True:
        for entry in api(f"/jobs/{job}/logs?since={since}"):
            since = entry["id"]
            print(entry["line"][:600])
        if api(f"/jobs/{job}")["status"] not in ("running", "queued"):
            return
        time.sleep(3)


def wait_free(request=api, pause=10):
    """Until no job runs. A busy PC answers late: that is not a reason to give up, nor to restart over a job."""
    refused = 0
    while refused < 6:  # a minute with nobody listening: the server is off
        try:
            if not any(j["status"] in ("running", "queued") for j in request("/jobs")):
                return
            refused = 0
        except OSError as exc:  # timeouts and URLError included
            off = isinstance(getattr(exc, "reason", exc), ConnectionRefusedError)
            refused = refused + 1 if off else 0
        time.sleep(pause)


def restart():
    was_paused = PAUSE.exists()
    PAUSE.touch()  # nothing new starts while we wait
    print("Esperando o job atual terminar...", flush=True)
    wait_free()
    time.sleep(12)  # lets the controller notice the pause before it is stopped
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", r"""
Stop-ScheduledTask -TaskName AutoDev
Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -match 'run_(server|continuous)\.py' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-ScheduledTask -TaskName AutoDev"""], check=True)
    if not was_paused:
        PAUSE.unlink(missing_ok=True)
    print("Reiniciado.")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    if command == "pausar":
        PAUSE.parent.mkdir(exist_ok=True)
        PAUSE.touch()
        print("Pausado. O job atual termina, e nada novo começa.")
    elif command == "continuar":
        PAUSE.unlink(missing_ok=True)
        if STATE.exists():
            print("Liberado.")
        if not settings().get("enabled"):
            print("Atenção: continuous.enabled está false no config.local.yaml.")
    elif command == "log":
        follow()
    elif command == "proxima":
        from app.issues import GitHub
        issue = GitHub(settings()).pick()
        print(f"#{issue['number']} {issue['title']}" if issue else "Nenhuma issue pronta.")
    elif command == "prints":
        import webbrowser
        from pathlib import Path
        folder = STATE.parent / "visual"
        page = folder / f"issue-{sys.argv[2].lstrip('#')}" / "index.html" if len(sys.argv) > 2 else None
        if page and page.exists():
            webbrowser.open(Path(page).as_uri())
        else:
            print("Prints guardados:", ", ".join(p.name for p in sorted(folder.glob("*"))) if folder.exists() else "nenhum")
    elif command == "painel":
        import webbrowser
        webbrowser.open("http://localhost:8000")
    elif command == "reiniciar":
        restart()
    elif command == "status":
        status()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
