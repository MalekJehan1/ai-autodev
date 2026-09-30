import logging
import os
import subprocess

from . import agents
from .llm import CONFIG
from .tools.sandbox import Sandbox

log = logging.getLogger("orchestrator")


def sh(cmd: str, cwd: str) -> str:
    r = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True)
    return r.stdout + r.stderr


class Job:
    def __init__(self, job_id: str, repo: str, instruction: str, base_dir: str, log_fn):
        self.id = job_id
        self.repo = repo
        self.instruction = instruction
        self.dir = os.path.join(base_dir, job_id)
        self.log = log_fn
        self.sandbox = Sandbox(self.dir, log_fn=log_fn)
        self.status = "pending"
        self.error = None
        self.result = None
        self.cancelled = False

    def _check_cancel(self):
        if self.cancelled:
            raise InterruptedError("job cancelado pelo usuario")


def run_pipeline(job: Job):
    gcfg = CONFIG["git"]
    log = job.log
    job.status = "running"

    log(f"=== JOB {job.id} ===")
    log(f"instrucao: {job.instruction[:500]}")

    os.makedirs(job.dir, exist_ok=True)
    if job.repo:
        if os.path.isdir(os.path.join(job.dir, ".git")):
            log("repo ja clonado, fazendo pull")
            sh("git pull --ff-only", job.dir)
        else:
            log(f"clonando {job.repo}")
            out = sh(f'git clone --depth 50 "{job.repo}" .', job.dir)
            if not os.path.isdir(os.path.join(job.dir, ".git")):
                raise RuntimeError(f"clone falhou: {out}")

    tree = job.sandbox.list_tree()
    job._check_cancel()

    log("--- FASE 1: PLANEJAMENTO ---")
    plan = agents.plan(job.instruction, tree, workdir=job.dir, log_fn=log)
    tasks = plan.get("tasks", [])
    log(f"plano: {len(tasks)} tarefas | analise: {plan.get('analysis', '')[:300]}")
    for t in tasks:
        log(f"  [{t['id']}] {t['title']}")

    test_command = CONFIG["pipeline"]["test_command"] or plan.get("test_command") or ""

    branch = f"{gcfg['branch_prefix']}{job.id}"
    if os.path.isdir(os.path.join(job.dir, ".git")):
        sh(f"git checkout -B {branch}", job.dir)

    summaries = []
    for t in tasks:
        job._check_cancel()
        log(f"--- FASE 2: CODANDO tarefa #{t['id']}: {t['title']} ---")
        context = job.instruction + "\n\nPlano:\n" + "\n".join(
            f"- {x['title']}" for x in tasks) + "\n\nTarefas ja concluidas:\n" + "\n".join(summaries)
        summary = agents.code_task(t, job.sandbox, context)
        summaries.append(f"#{t['id']}: {summary[:500]}")
        log(f"tarefa #{t['id']} concluida: {summary[:300]}")

    if test_command:
        log("--- FASE 3: TESTES + CORRECAO ---")
        for attempt in range(1, CONFIG["limits"]["max_fix_attempts"] + 1):
            job._check_cancel()
            ok, out = agents.run_tests(test_command, job.sandbox)
            if ok:
                log(f"testes passaram (tentativa {attempt})")
                break
            log(f"testes falharam (tentativa {attempt}), corrigindo...")
            agents.fix_failures(out, job.sandbox, attempt)
        else:
            job.status = "failed"
            job.error = f"testes nao passaram apos {CONFIG['limits']['max_fix_attempts']} tentativas"
            return

    if os.path.isdir(os.path.join(job.dir, ".git")):
        diff = sh("git diff HEAD", job.dir) + sh("git status --porcelain", job.dir)
        job._check_cancel()
        log("--- FASE 4: REVISAO ---")
        rv = agents.review(diff, job.instruction, workdir=job.dir, log_fn=log)
        if not rv.get("approved", True) and rv.get("fix_instruction"):
            log(f"revisor pediu ajustes: {rv['issues']}")
            agents.code_task({"id": "fix", "title": "Ajustes da revisao",
                              "detail": rv["fix_instruction"], "verify": "rodar os testes"},
                             job.sandbox, job.instruction)
            if test_command:
                ok, out = agents.run_tests(test_command, job.sandbox)
                if not ok:
                    agents.fix_failures(out, job.sandbox, 1)

        if gcfg["auto_commit"]:
            log("--- FASE 5: COMMIT ---")
            sh("git add -A", job.dir)
            msg = f"ai({job.id}): {job.instruction[:72].replace(chr(34), '')}"
            sh(f'git -c user.name=ai-autodev -c user.email=ai@autodev.local commit -m "{msg}"', job.dir)
            if gcfg.get("create_pr"):
                sh(f"git push -u origin {branch}", job.dir)
                pr = sh(f'gh pr create --fill --base main --head {branch}', job.dir)
                log(f"PR: {pr[-500:]}")

    job.status = "done"
    job.result = {"tasks": len(tasks), "summaries": summaries, "test_command": test_command}
    log(f"=== JOB {job.id} CONCLUIDO ===")
