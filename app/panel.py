"""Read-only page at http://localhost:8000: current task, step, queue and pictures. It has no action on purpose:
the server has no login."""
import json
import os
import re
import threading
import time
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from . import queue
from .continuous import PAUSE, STATE, settings
from .visual import GALLERY

router = APIRouter()
STEPS = ("Preparar", "Planejar", "Programar", "Testar", "Conferir os prints", "Revisar", "Enviar")
MARKS = (("--- BASE", 0), ("--- FASE 1:", 1), ("--- FASE 2:", 2), ("--- FASE 3: CONFERENCIA", 4), ("--- FASE 3:", 3),
         ("--- FASE 4:", 5), ("--- FASE 5:", 6))
GITHUB_SECONDS = 60


def model_name(model):
    """claude-opus-5-6 -> Claude Opus 5.6"""
    name = re.sub(r"(?<=\d)-(?=\d)", ".", model.split("/")[-1])
    return " ".join("GPT" if w == "gpt" else w[:1].upper() + w[1:] for w in name.split("-"))


def progress(entries):
    """Where a job is, read from its log lines (what autodev.py log shows)."""
    step, since, tasks, done, who, command, looks = 0, None, {}, set(), None, False, []
    for entry in entries:
        line = entry["line"]
        mark = next((i for text, i in MARKS if line.startswith(text)), None)
        if mark is not None:
            step, since, who, command = mark, entry["ts"], None, False
            if mark == 1:
                tasks, done = {}, set()
            if mark == 4:
                looks = []
        elif m := re.match(r"  \[(\w+)\] (.+)", line):
            if step == 1:
                tasks[m[1]] = m[2]
        elif m := re.match(r"tarefa #(\w+) concluida", line):
            done.add(m[1])
        elif m := re.match(r"perfil \S+: \w+/(\S+)", line):
            who, command = model_name(m[1]), False
        elif line.startswith("$ "):
            command = True
        elif line.startswith("visual: "):
            looks.append(line[8:400])
    now = next((k for k in tasks if k not in done), None) if step == 2 else None
    return {"step": step, "since": since, "who": None if command else who, "command": command, "looks": looks,
            "tasks": [{"title": t, "state": "feita" if k in done or step > 2 else "fazendo" if k == now else "espera"}
                      for k, t in tasks.items()]}


def issue_of(job):
    m = re.match(r"\[\[issue:(\d+)\]\] ISSUE #\d+ do GitHub \([^)]*\): (.*)", job["instruction"])
    return (int(m[1]), m[2]) if m else (None, job["instruction"].strip().split("\n")[0][:120])


def pictures(number, only_last=True):
    folder = Path(GALLERY) / f"issue-{number}"
    found = sorted(p.name for p in folder.glob("r*-*.png")) if number and folder.is_dir() else []
    last = max((int(re.match(r"r(\d+)", n)[1]) for n in found if re.match(r"r\d+-", n)), default=0)
    return [{"url": f"/prints/issue-{number}/{n}", "name": n.split("-", 1)[1][:-4].replace("-", " ")}
            for n in found if n.startswith(f"r{last}-")]


_github = {"at": 0, "value": {"items": [], "error": None}}
_github_lock = threading.Lock()


def github_queue(config, client=None, now=None):
    """The queue costs several GitHub calls: one reader a minute, everybody else gets the last answer."""
    now = now or time.time()
    if now - _github["at"] < GITHUB_SECONDS or not _github_lock.acquire(blocking=not _github["at"]):
        return _github["value"]
    try:
        if now - _github["at"] >= GITHUB_SECONDS:
            if client is None:
                from .issues import GitHub
                client = GitHub(config)
            try:
                _github["value"] = {"items": [{"number": i["number"], "title": i["title"], "wait": why}
                                              for i, why in client.candidates()], "error": None}
            except Exception as exc:
                _github["value"] = {**_github["value"], "error": f"Não consegui ler o GitHub: {str(exc)[:200]}"}
            _github["at"] = now
        return _github["value"]
    finally:
        _github_lock.release()


def snapshot(client=None):
    config = settings()
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    jobs = queue.list_jobs()
    held = (state.get("issue") or {}).get("job_id")
    job = next((j for j in jobs if j["status"] in ("running", "queued")), None) or \
        next((j for j in jobs if held and j["id"] == held), None)
    current = None
    if job:
        entries = queue.get_logs(job["id"])
        number, title = issue_of(job)
        current = {"number": number, "title": title, "status": job["status"], "error": (job["error"] or "")[-600:],
                   "started": job["created"], **progress(entries), "pictures": pictures(number),
                   "log": [{"ts": e["ts"], "line": e["line"].strip()[:300]} for e in entries[-40:]]}
    finished = []
    for j in jobs:
        number, title = issue_of(j)
        if j["status"] == "done" and number and len(finished) < 5:
            result = queue.get_job(j["id"])["result"]
            if result.get("commit"):
                finished.append({"number": number, "title": title, "commit": result["commit"], "when": j["updated"],
                                 "summary": result.get("summary") or "", "pictures": bool(pictures(number))})
    waiting = github_queue(config, client) if config.get("source") == "issues" else {"items": [], "error": None}
    return {"status": "disabled" if not config.get("enabled") else "paused" if PAUSE.exists() else state.get("status") or "idle",
            "note": state.get("error"), "repo": re.sub(r"\.git$", "", config.get("repo") or ""), "steps": STEPS,
            "current": current, "finished": finished, "now": time.time(),
            "queue": [i for i in waiting["items"] if not current or i["number"] != current["number"]],
            "queue_error": waiting["error"]}


@router.get("/painel.json")
def data():
    return snapshot()


@router.get("/", include_in_schema=False)
def page():
    return FileResponse(os.path.join(os.path.dirname(__file__), "panel.html"), media_type="text/html",
                        headers={"Cache-Control": "no-cache"})
