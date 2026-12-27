import json
import logging
import os
import sqlite3
import threading
import time
import uuid

from .orchestrator import REJECTED, TEST_COMMAND_MARK, Job, run_pipeline, resume_pipeline

log = logging.getLogger("queue")

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "jobs.db")
WORKSPACE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "workspace"))

_lock = threading.Lock()
_jobs: dict[str, Job] = {}
_execution_lock = threading.Lock()


def _db() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, repo TEXT, instruction TEXT,
        status TEXT, error TEXT, result TEXT,
        created REAL, updated REAL)""")
    c.execute("CREATE TABLE IF NOT EXISTS logs (id INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT, line TEXT, ts REAL)")
    return c


def add_log(job_id: str, line: str):
    line = str(line)
    with _lock:
        con = _db()
        con.execute("INSERT INTO logs (job, line, ts) VALUES (?,?,?)", (job_id, line, time.time()))
        con.commit()
        con.close()
    try:
        print(f"[{job_id[:8]}] {line}", flush=True)
    except OSError:
        pass


def _update(job_id: str, **fields):
    with _lock:
        con = _db()
        fields["updated"] = time.time()
        sets = ", ".join(f"{k}=?" for k in fields)
        con.execute(f"UPDATE jobs SET {sets} WHERE id=?", (*fields.values(), job_id))
        con.commit()
        con.close()


def submit(repo: str, instruction: str) -> str:
    job_id = uuid.uuid4().hex[:12]
    with _lock:
        con = _db()
        con.execute("INSERT INTO jobs (id, repo, instruction, status, created, updated) VALUES (?,?,?,?,?,?)",
                    (job_id, repo, instruction, "queued", time.time(), time.time()))
        con.commit()
        con.close()
    _worker(job_id, repo, instruction)
    return job_id


def _worker(job_id: str, repo: str, instruction: str, resume_test_command=None, rejected=""):
    def run():
        job = Job(job_id, repo, instruction, WORKSPACE, log_fn=lambda l: add_log(job_id, l))
        _jobs[job_id] = job
        _update(job_id, status="running")
        try:
            with _execution_lock:
                if resume_test_command is None:
                    run_pipeline(job)
                else:
                    resume_pipeline(job, resume_test_command, rejected)
        except InterruptedError as e:
            job.status = "cancelled"
            job.error = str(e)
        except Exception as e:
            log.exception("job %s falhou", job_id)
            job.status = "failed"
            job.error = f"{type(e).__name__}: {e}"
            add_log(job_id, f"FALHA: {job.error}")
        _update(job_id, status=job.status, error=job.error,
                result=json.dumps(job.result) if job.result else None)

    t = threading.Thread(target=run, daemon=True)
    t.start()


def cancel(job_id: str) -> bool:
    job = _jobs.get(job_id)
    if job and job.status == "running":
        job.cancelled = True
        return True
    return False


def list_jobs() -> list[dict]:
    con = _db()
    rows = con.execute("SELECT id, repo, instruction, status, error, created, updated FROM jobs ORDER BY created DESC LIMIT 100").fetchall()
    con.close()
    return [dict(zip(("id", "repo", "instruction", "status", "error", "created", "updated"), r)) for r in rows]


def get_job(job_id: str) -> dict | None:
    con = _db()
    row = con.execute("SELECT id, repo, instruction, status, error, result, created, updated FROM jobs WHERE id=?",
                      (job_id,)).fetchone()
    con.close()
    if not row:
        return None
    job = dict(zip(("id", "repo", "instruction", "status", "error", "result", "created", "updated"), row))
    job["result"] = json.loads(job["result"]) if job["result"] else {}
    return job


def get_logs(job_id: str, since: int = 0) -> list[dict]:
    con = _db()
    rows = con.execute("SELECT id, line, ts FROM logs WHERE job=? AND id>? ORDER BY id", (job_id, since)).fetchall()
    con.close()
    return [{"id": r[0], "line": r[1], "ts": r[2]} for r in rows]


def reconcile_startup():
    # Threads nao sobrevivem ao reinicio: seus registros nao podem continuar running.
    with _lock:
        con = _db()
        con.execute("UPDATE jobs SET status='interrupted', error=?, updated=? WHERE status IN ('running','queued')",
                    ("Servidor reiniciado; workspace preservado. Retomada explicita necessaria.", time.time()))
        con.commit()
        con.close()


def test_command_from_logs(lines):
    """The suite command: the phase 3 marker, or (older logs) the first command
    run in the first phase 3. The latest `$ ` line may be an agent's grep."""
    marked = [l[len(TEST_COMMAND_MARK):] for l in lines if l.startswith(TEST_COMMAND_MARK)]
    if marked:
        return marked[-1]
    phase3 = next((i for i, l in enumerate(lines) if "--- FASE 3" in l), None)
    if phase3 is None:
        return None
    return next((l[2:] for l in lines[phase3:] if l.startswith("$ ")), None)


def rejection_from_logs(lines):
    """What the review refused, only when that is how the last run ended."""
    end = next((l for l in reversed(lines) if l.startswith(("FALHA: ", "RETOMADA: "))), "")
    return end.split(REJECTED, 1)[1] if REJECTED in end else ""


def resume(job_id, instruction=None):
    with _lock:
        con = _db()
        row = con.execute("SELECT repo,instruction,status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row or row[2] not in ("failed", "interrupted", "cancelled"):
            con.close()
            raise ValueError("Job inexistente ou nao esta parado")
        if any(job.status == "running" for job in _jobs.values()):
            con.close()
            raise ValueError("Aguarde o job ativo antes de retomar")
        lines = [r[0] for r in con.execute("SELECT line FROM logs WHERE job=? ORDER BY id", (job_id,)).fetchall()]
        command = test_command_from_logs(lines)
        if not command:
            con.close()
            raise ValueError("Comando de teste nao encontrado para retomada")
        instruction = instruction or row[1]
        con.execute("UPDATE jobs SET status='queued',error=NULL,instruction=?,updated=? WHERE id=?",
                    (instruction, time.time(), job_id))
        con.commit()
        con.close()
    _worker(job_id, row[0], instruction, resume_test_command=command, rejected=rejection_from_logs(lines))
    return job_id


def retry(job_id, instruction=None):
    with _lock:
        con = _db()
        row = con.execute("SELECT repo,instruction,status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row or row[2] not in ("failed", "interrupted"):
            con.close()
            raise ValueError("Job nao esta parado")
        if any(job.status == "running" for job in _jobs.values()):
            con.close()
            raise ValueError("Aguarde o job ativo")
        instruction = instruction or row[1]
        con.execute("UPDATE jobs SET status='queued',error=NULL,instruction=?,updated=? WHERE id=?",
                    (instruction, time.time(), job_id))
        con.commit(); con.close()
    _worker(job_id, row[0], instruction)
    return job_id
