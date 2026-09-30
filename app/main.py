import logging
import os

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

from . import queue  # noqa: E402

app = FastAPI(title="ai-autodev", version="1.0.0")


class JobIn(BaseModel):
    repo: str = ""
    instruction: str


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


@app.get("/jobs/{job_id}/logs")
def logs(job_id: str, since: int = 0):
    return queue.get_logs(job_id, since)


@app.post("/jobs/{job_id}/cancel")
def cancel(job_id: str):
    if not queue.cancel(job_id):
        raise HTTPException(409, "job nao esta rodando")
    return {"ok": True}
