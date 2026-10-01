import logging
import os
import subprocess

from . import agents
from .llm import CONFIG
from .tools.sandbox import Sandbox

log = logging.getLogger("orchestrator")

# Logged at the start of phase 3 so a resume reruns the real suite, not an agent command.
TEST_COMMAND_MARK = "comando de teste: "


def sh(cmd: str, cwd: str) -> str:
    # Explicit UTF-8: the Windows default (cp1252) cannot decode every byte of a diff,
    # which left stdout as None and crashed the review phase.
    r = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return (r.stdout or "") + (r.stderr or "")


def pending_changes(cwd: str) -> list[str]:
    """Uncommitted paths that matter; Flutter regenerates plugin registrants on every pub get."""
    if not os.path.isdir(os.path.join(cwd, ".git")):
        return []
    paths = [line[3:].strip() for line in sh("git status --porcelain", cwd).splitlines() if line.strip()]
    return [p for p in paths if "generated_plugin" not in p]


def git(args: list[str], cwd: str) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise RuntimeError(f"git {args[0]} falhou: {r.stdout}{r.stderr}")
    return r.stdout.strip()


def base_branch(cwd):
    configured = CONFIG["git"].get("base_branch")
    if configured:
        return configured
    ref = git(["symbolic-ref", "refs/remotes/origin/HEAD"], cwd)
    return ref.removeprefix("refs/remotes/origin/")


def resume_pipeline(job, test_command):
    job.status = "running"
    job.log("RETOMADA: preservando codigo, repetindo testes e revisao antes de publicar")
    if not os.path.isdir(os.path.join(job.dir, ".git")):
        raise RuntimeError("workspace original ausente")
    gcfg = CONFIG["git"]
    branch = base_branch(job.dir) if gcfg.get("direct_push") else git(["branch", "--show-current"], job.dir)
    git(["checkout", branch], job.dir)
    for field, setting in (("user_name", "user.name"), ("user_email", "user.email")):
        if gcfg.get(field):
            git(["config", setting, gcfg[field]], job.dir)
    finish_pipeline(job, test_command, branch, [], [])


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
            if git(["status", "--porcelain"], job.dir):
                log("workspace com alteracoes preservadas; replanejando sobre o estado atual sem pull")
                job.instruction += "\nRECUPERACAO: existem alteracoes locais de uma tentativa anterior. Inspecione e complete o trabalho pendente, preserve o que esta correto e valide o conjunto."
            else:
                log("repo ja clonado, fazendo pull")
                git(["pull", "--ff-only"], job.dir)
        else:
            log(f"clonando {job.repo}")
            git(["clone", "--depth", "50", "--", job.repo, "."], job.dir)

    tree = job.sandbox.list_tree()
    job._check_cancel()

    log("--- FASE 1: PLANEJAMENTO ---")
    plan = agents.plan(job.instruction, tree, workdir=job.dir, log_fn=log)
    tasks = plan.get("tasks", [])
    if not tasks and CONFIG.get("routing", {}).get("profiles", {}).get("planner_confirm"):
        # "Nothing left" stops the continuous loop: never trust the cheap planner alone.
        log(f"planner sem tarefas ({plan.get('analysis', '')[:200]}); confirmando com modelo mais forte")
        plan = agents.plan(job.instruction, tree, workdir=job.dir, log_fn=log, stage="planner_confirm")
        tasks = plan.get("tasks", [])
    job.no_tasks_planned = not tasks
    log(f"plano: {len(tasks)} tarefas | analise: {plan.get('analysis', '')[:300]}")
    for t in tasks:
        log(f"  [{t['id']}] {t['title']}")

    test_command = CONFIG["pipeline"]["test_command"] or plan.get("test_command") or ""

    if not tasks and not pending_changes(job.dir):
        # Nothing planned and nothing to validate: going on to review let the reviewer
        # demand "the missing implementation" and an agent code outside any plan.
        log("sem tarefas e sem alteracoes pendentes: nada a validar ou publicar")
        job.status = "done"
        job.result = {"tasks": 0, "summaries": [], "test_command": test_command,
                      "no_tasks_planned": True}
        log(f"=== JOB {job.id} CONCLUIDO ===")
        return

    branch = f"{gcfg['branch_prefix']}{job.id}"
    if os.path.isdir(os.path.join(job.dir, ".git")):
        if gcfg.get("direct_push", False):
            branch = base_branch(job.dir)
            if not branch:
                raise RuntimeError("configure git.base_branch para um checkout detached")
            git(["check-ref-format", "--branch", branch], job.dir)
            git(["checkout", branch], job.dir)
        else:
            git(["checkout", "-B", branch], job.dir)
        if gcfg.get("user_name"):
            git(["config", "user.name", gcfg["user_name"]], job.dir)
        if gcfg.get("user_email"):
            git(["config", "user.email", gcfg["user_email"]], job.dir)
        if gcfg.get("auto_commit"):
            git(["var", "GIT_AUTHOR_IDENT"], job.dir)
            git(["var", "GIT_COMMITTER_IDENT"], job.dir)

    summaries = []
    for t in tasks:
        job._check_cancel()
        log(f"--- FASE 2: CODANDO tarefa #{t['id']}: {t['title']} ---")
        context = job.instruction + "\n\nPlano:\n" + "\n".join(
            f"- {x['title']}" for x in tasks) + "\n\nTarefas ja concluidas:\n" + "\n".join(summaries)
        summary = agents.code_task(t, job.sandbox, context)
        summaries.append(f"#{t['id']}: {summary[:500]}")
        log(f"tarefa #{t['id']} concluida: {summary[:300]}")

    finish_pipeline(job, test_command, branch, tasks, summaries)


def finish_pipeline(job, test_command, branch, tasks, summaries):
    gcfg = CONFIG["git"]
    log = job.log
    if test_command:
        log("--- FASE 3: TESTES + CORRECAO ---")
        log(f"{TEST_COMMAND_MARK}{test_command}")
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
            diff = git(["diff", "HEAD"], job.dir) + git(["status", "--porcelain"], job.dir)
            rv = agents.review(diff, job.instruction, workdir=job.dir, log_fn=log)

        if not rv.get("approved", False):
            raise RuntimeError(f"revisao nao aprovou as alteracoes: {rv.get('issues', '')}")
        # Valida o estado final, incluindo alteracoes feitas pela revisao.
        if test_command:
            ok, out = agents.run_tests(test_command, job.sandbox)
            if not ok:
                raise RuntimeError(f"testes finais falharam: {out[-3000:]}")

        if gcfg["auto_commit"]:
            job._check_cancel()
            log("--- FASE 5: COMMIT ---")
            git(["add", "-A"], job.dir)
            if git(["diff", "--cached", "--name-only"], job.dir):
                msg = (rv.get("commit_message") or "").strip()
                if not msg:
                    titles = "; ".join(str(t.get("title", ""))[:50] for t in tasks[:3])
                    msg = f"feat: {titles or job.instruction[:60]}"[:120]
                log(git(["commit", "-m", msg], job.dir))
                if gcfg.get("direct_push", False):
                    job._check_cancel()
                    git(["push", "origin", f"HEAD:refs/heads/{branch}"], job.dir)
                    log(f"commit enviado automaticamente para {branch}")
                elif gcfg.get("create_pr"):
                    git(["push", "-u", "origin", branch], job.dir)
                    pr = subprocess.run(
                        ["gh", "pr", "create", "--fill", "--base", gcfg.get("base_branch") or "main",
                         "--head", branch], cwd=job.dir, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", check=True)
                    log(f"PR: {pr.stdout[-500:]}")
            else:
                log("sem alteracoes para commitar")

    job.status = "done"
    job.result = {"tasks": len(tasks), "summaries": summaries, "test_command": test_command,
                  "no_tasks_planned": getattr(job, "no_tasks_planned", False)}
    log(f"=== JOB {job.id} CONCLUIDO ===")
