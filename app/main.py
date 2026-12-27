import logging
import os

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

from fastapi.staticfiles import StaticFiles  # noqa: E402

from . import panel, queue  # noqa: E402

app = FastAPI(title="ai-autodev", version="1.0.0")
app.include_router(panel.router)
os.makedirs(panel.GALLERY, exist_ok=True)
app.mount("/prints", StaticFiles(directory=panel.GALLERY), name="prints")


class JobIn(BaseModel):
    repo: str = ""
    instruction: str


class AgainIn(BaseModel):
    instruction: str | None = None


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/jobs")
def create_job(body: JobIn):
    if not body.instruction.strip():
        raise HTTPException(400, "instruction e obrigatoria")
    job_id = queue.submit(body.repo.strip(), body.instruction.strip())
    return {"job_id": job_id, "status": "queued"}


@app.get("/jobs")
def jobs():
    return queue.list_jobs()


@app.get("/jobs/{job_id}")
def job(job_id: str):
    found = queue.get_job(job_id)
    if not found:
        raise HTTPException(404, "job inexistente")
    return found


@app.get("/jobs/{job_id}/logs")
def logs(job_id: str, since: int = 0):
    return queue.get_logs(job_id, since)


@app.post("/jobs/{job_id}/cancel")
def cancel(job_id: str):
    if not queue.cancel(job_id):
        raise HTTPException(409, "job nao esta rodando")
    return {"ok": True}


@app.on_event("startup")
def recover_statuses():
    queue.reconcile_startup()
    from .continuous import start_controller
    start_controller()


@app.post("/jobs/{job_id}/resume")
def resume_job(job_id: str, body: AgainIn | None = None):
    try:
        queue.resume(job_id, body and body.instruction)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"job_id": job_id, "status": "queued", "resume_from": "tests_review"}


@app.get("/continuous")
def continuous_status():
    import json
    from .continuous import STATE
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"status": "starting"}


@app.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, body: AgainIn | None = None):
    try:
        queue.retry(job_id, body and body.instruction)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"job_id": job_id, "status": "queued", "resume_from": "existing_workspace"}
