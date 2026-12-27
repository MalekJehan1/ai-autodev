"""Controle do AutoDev: python autodev.py [status|pausar|continuar|log|proxima]"""
import json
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
    elif command == "status":
        status()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
