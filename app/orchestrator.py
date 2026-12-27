import json
import logging
import os
import re
import subprocess

from . import agents, visual
from . import config as config_files
from .llm import CONFIG
from .tools.sandbox import Sandbox

log = logging.getLogger("orchestrator")

# Logged at the start of phase 3 so a resume reruns the real suite, not an agent command.
TEST_COMMAND_MARK = "comando de teste: "
BROKEN_BASE = "base quebrada"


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


def try_git(args: list[str], cwd: str) -> tuple[bool, str]:
    try:
        return True, git(args, cwd)
    except RuntimeError as exc:
        return False, str(exc)


def base_branch(cwd, gcfg=None):
    configured = (gcfg or CONFIG["git"]).get("base_branch")
    if configured:
        return configured
    ref = git(["symbolic-ref", "refs/remotes/origin/HEAD"], cwd)
    return ref.removeprefix("refs/remotes/origin/")


def target_branch(job):
    """Branch this job commits to; refuses the protected ones before any work is done."""
    gcfg = job.cfg["git"]
    if not gcfg.get("direct_push"):
        return f"{gcfg['branch_prefix']}{job.id}"
    branch = base_branch(job.dir, gcfg)
    if not branch:
        raise RuntimeError("configure git.base_branch para um checkout detached")
    if branch in (gcfg.get("protected_branches") or []):
        raise RuntimeError(f"branch protegida: o AutoDev nao envia para {branch}")
    return branch


def clone(job):
    gcfg = job.cfg["git"]
    args = ["clone", "--depth", "50"]
    if gcfg.get("base_branch"):
        args += ["--branch", gcfg["base_branch"]]  # --depth only brings the branch it clones
    git([*args, "--", job.repo, "."], job.dir)


def prepare_repo(job):
    gcfg = job.cfg["git"]
    for field, setting in (("user_name", "user.name"), ("user_email", "user.email")):
        if gcfg.get(field):
            git(["config", setting, gcfg[field]], job.dir)
    if job.repo and not os.path.isdir(job.repo):
        # A plain `git push` by an agent fails; the orchestrator pushes to job.repo explicitly.
        git(["remote", "set-url", "--push", "origin", "bloqueado-pelo-autodev"], job.dir)


def run_setup(job):
    command = job.cfg["pipeline"].get("setup_command")
    if not command:
        return
    ok, out = agents.run_tests(command, job.sandbox, job.cfg["limits"]["shell_timeout"])
    if not ok:
        raise RuntimeError(f"preparacao falhou ({command}): {out[-2000:]}")


TEXT_FILES = (".ts", ".tsx", ".js", ".json", ".css", ".html", ".md", ".py", ".yml", ".yaml", ".dart", ".go", ".sql")


def broken_text(job):
    """Changed text files that are not UTF-8 (agents writing through PowerShell save accents as ANSI)."""
    if not os.path.isdir(os.path.join(job.dir, ".git")):
        return []
    git(["add", "-A", "-N"], job.dir)
    bad = []
    for name in git(["diff", "--name-only", "-z", diff_base(job)], job.dir).split("\0"):
        path = os.path.join(job.dir, name)
        if name.lower().endswith(TEXT_FILES) and os.path.isfile(path):
            with open(path, "rb") as f:
                try:
                    f.read().decode("utf-8")
                except UnicodeDecodeError:
                    bad.append(name)
    return bad


def run_suite(job, test_command):
    bad = broken_text(job)
    if bad:
        return False, ("Arquivos com codificacao errada: os acentos nao estao em UTF-8. Regrave em UTF-8 sem BOM, "
                       "com os acentos certos: " + ", ".join(bad))
    return agents.run_tests(test_command, job.sandbox, job.cfg["limits"]["shell_timeout"])


def failed_test_files(out, workdir):
    """Files vitest says failed, or [] when the output does not let us be sure we have them all."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", out)
    total = re.search(r"^\s*Test Files\s+(\d+) failed", text, re.MULTILINE)
    if not total or re.search(r"^\s*Errors\s+\d+ error", text, re.MULTILINE):
        return []
    # These go into a shell command: plain paths of files that exist, nothing else.
    files = sorted({f for f in re.findall(r"^\s*FAIL\s+(\w[\w./@-]*\.(?:test|spec)\.\w+)(?=\s|$)", text, re.MULTILINE)
                    if ".." not in f and os.path.isfile(os.path.join(workdir, f))})
    return files if len(files) == int(total[1]) else []


def retry_command(job, test_command, out):
    """Only the failed files plus whatever the failure kept from running; the whole suite when in doubt."""
    short = job.cfg["pipeline"].get("retry_command")
    files = failed_test_files(out, job.dir) if short else []
    return short.replace("{files}", " ".join(files)) if files else test_command


def check_baseline(job, test_command):
    """The untouched branch must pass, or every task would try to fix someone else's break."""
    if not test_command or not job.cfg["pipeline"].get("check_baseline"):
        return
    job.log("--- BASE: testando a branch antes de mudar ---")
    ok, out = run_suite(job, test_command)
    if not ok:
        again = retry_command(job, test_command, out)
        job.log("base falhou; repetindo " + ("tudo" if again == test_command else "so o que falhou")
                + " para descartar teste instavel")
        ok, out = run_suite(job, again)
    if not ok:
        raise RuntimeError(f"{BROKEN_BASE}: {out[-2500:]}")


def test_until_green(job, test_command):
    limit = job.cfg["limits"]["max_fix_attempts"]
    for attempt in range(1, limit + 1):
        job._check_cancel()
        ok, out = run_suite(job, test_command)
        if ok:
            job.log(f"testes passaram (tentativa {attempt})")
            return
        job.log(f"testes falharam (tentativa {attempt}), corrigindo...")
        agents.fix_failures(out, job.sandbox, attempt, job.context)
        job.remember_backends()
    raise RuntimeError(f"testes nao passaram apos {limit} tentativas")


def diff_base(job):
    """Where this job's work starts: also counts commits a failed push left behind."""
    try:
        return git(["merge-base", "HEAD", f"origin/{base_branch(job.dir, job.cfg['git'])}"], job.dir)
    except RuntimeError:  # local repository without a remote
        return git(["rev-parse", "HEAD"], job.dir)


def full_diff(job, base):
    git(["add", "-A", "-N"], job.dir)  # new files show their content, not just their name
    return git(["diff", "--stat", base], job.dir) + "\n\n" + git(
        ["diff", base, "--", ".", ":(exclude,glob)**/package-lock.json"], job.dir)


def commit_message(message, fallback, gcfg, issue=None):
    """Reviewer's message, with the subject forced into the project's convention."""
    message = (message or "").strip() or fallback
    subject, _, body = message.partition("\n")
    types = gcfg.get("commit_types")
    if types:
        m = re.match(r"^(\w+)(?:\([^)]*\))?!?:\s*(.+)$", subject.strip())
        kind, text = (m[1].lower(), m[2]) if m else ("feat", subject.strip())
        subject = f"{kind if kind in types else 'chore' if m else 'feat'}: {text}"
    if issue and f"#{issue}" not in subject:
        subject += f" (#{issue})"
    return subject + (f"\n\n{body.strip()}" if body.strip() else "")


def rebase_on(job, upstream):
    """Replay our commits on top of upstream. True if an agent had to resolve conflicts."""
    git(["reset", "--hard", "HEAD"], job.dir)  # everything ours is committed; drop test leftovers
    ok, out = try_git(["-c", "core.editor=true", "rebase", upstream], job.dir)
    resolved = False
    for _ in range(5):
        if ok:
            return resolved
        files = git(["diff", "--name-only", "--diff-filter=U"], job.dir).splitlines()
        if not files:
            break
        job.log(f"conflito com a branch: {', '.join(files)}")
        agents.resolve_conflicts(files, job.sandbox, job.context)
        job.remember_backends()
        resolved = True
        if any(has_conflict_markers(os.path.join(job.dir, f)) for f in files):
            break
        git(["add", "-A"], job.dir)
        ok, out = try_git(["-c", "core.editor=true", "rebase", "--continue"], job.dir)
    if ok:
        return resolved
    try_git(["rebase", "--abort"], job.dir)
    raise RuntimeError(f"conflito nao resolvido ao atualizar com {upstream}: {out[-800:]}")


def has_conflict_markers(path):
    if not os.path.isfile(path):
        return False
    with open(path, encoding="utf-8", errors="replace") as f:
        return any(line.startswith(("<<<<<<< ", ">>>>>>> ")) for line in f)


def publish(job, branch, test_command):
    """Push to a branch other people also push to: update, retest, push; again if someone got in first."""
    remote = job.repo or "origin"
    upstream = f"origin/{branch}"
    for _ in range(6):
        job._check_cancel()
        git(["fetch", "origin", f"+refs/heads/{branch}:refs/remotes/{upstream}"], job.dir)
        if not try_git(["merge-base", "--is-ancestor", upstream, "HEAD"], job.dir)[0]:
            job.log(f"{branch} andou; atualizando e testando de novo")
            resolved = rebase_on(job, upstream)
            before = full_diff(job, upstream)
            run_setup(job)
            if test_command:
                test_until_green(job, test_command)
            if resolved or full_diff(job, upstream) != before:
                rv = agents.review(full_diff(job, upstream), job.context, workdir=job.dir,
                                   log_fn=job.log, avoid=job.sandbox.used)
                if not rv.get("approved", False):
                    raise RuntimeError(f"{REJECTED}{rv.get('issues', '')}")
            git(["add", "-A"], job.dir)
            if git(["diff", "--cached", "--name-only"], job.dir):
                git(["commit", "--amend", "--no-edit"], job.dir)
            continue  # someone may have pushed while the suite ran
        ok, out = try_git(["push", remote, f"HEAD:refs/heads/{branch}"], job.dir)
        if ok:
            job.log(f"commit enviado automaticamente para {branch}")
            return git(["rev-parse", "HEAD"], job.dir)
        if not any(w in out for w in ("rejected", "fetch first", "non-fast-forward", "cannot lock ref")):
            raise RuntimeError(out)
    raise RuntimeError(f"{branch} recebeu envios seguidos; tentar de novo mais tarde")


def resume_pipeline(job, test_command, rejected=""):
    """rejected: what the last review refused, so the work goes on from there instead of being judged again as it was."""
    job.status = "running"
    job.log("RETOMADA: preservando codigo, repetindo testes e revisao antes de publicar")
    if not os.path.isdir(os.path.join(job.dir, ".git")):
        raise RuntimeError("workspace original ausente")
    job.recall_backends()
    if any(os.path.isdir(os.path.join(job.dir, ".git", d)) for d in ("rebase-merge", "rebase-apply")):
        git(["rebase", "--abort"], job.dir)
    branch = target_branch(job)
    if git(["branch", "--show-current"], job.dir) != branch:
        git(["checkout", branch], job.dir)
    prepare_repo(job)
    run_setup(job)
    if rejected:
        job.log(f"corrigindo primeiro o que a ultima revisao recusou: {rejected}")
        review_fix(job, "A ultima revisao recusou o trabalho por estes problemas. Corrija todos, com teste:\n" + rejected)
    finish_pipeline(job, test_command, branch, [], [])


REJECTED = "revisao nao aprovou as alteracoes: "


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
        self.cfg = config_files.for_repo(CONFIG, repo)
        issue = re.search(r"\[\[issue:(\d+)\]\]", instruction)
        self.issue = int(issue[1]) if issue else None

    @property
    def context(self):
        rules = (self.cfg.get("rules") or "").strip()
        return self.instruction + (f"\n\nREGRAS DO PROJETO:\n{rules}" if rules else "")

    def _backends_file(self):
        return os.path.join(self.dir, ".git", "autodev-backends.json")

    def remember_backends(self):
        """Who coded survives a restart, so the review still goes to someone else."""
        if os.path.isdir(os.path.join(self.dir, ".git")):
            with open(self._backends_file(), "w", encoding="utf-8") as f:
                json.dump(sorted(self.sandbox.used), f)

    def recall_backends(self):
        if os.path.isfile(self._backends_file()):
            with open(self._backends_file(), encoding="utf-8") as f:
                self.sandbox.used |= set(json.load(f))

    def _check_cancel(self):
        if self.cancelled:
            raise InterruptedError("job cancelado pelo usuario")


def run_pipeline(job: Job):
    log = job.log
    job.status = "running"

    log(f"=== JOB {job.id} ===")
    log(f"instrucao: {job.instruction[:500]}")

    os.makedirs(job.dir, exist_ok=True)
    fresh = True
    if job.repo:
        if os.path.isdir(os.path.join(job.dir, ".git")):
            if git(["status", "--porcelain"], job.dir):
                fresh = False
                job.recall_backends()
                log("workspace com alteracoes preservadas; replanejando sobre o estado atual sem pull")
                job.instruction += "\nRECUPERACAO: existem alteracoes locais de uma tentativa anterior. Inspecione e complete o trabalho pendente, preserve o que esta correto e valide o conjunto."
            else:
                log("repo ja clonado, fazendo pull")
                git(["pull", "--ff-only"], job.dir)
        else:
            log(f"clonando {job.repo}")
            clone(job)
    has_git = os.path.isdir(os.path.join(job.dir, ".git"))
    branch = None
    if has_git:
        branch = target_branch(job)  # fails here, before spending any model call
        prepare_repo(job)
    run_setup(job)
    if fresh:
        check_baseline(job, job.cfg["pipeline"]["test_command"])

    if has_git:
        job.instruction += visual.brief(job)
    tree = job.sandbox.list_tree()
    job._check_cancel()

    log("--- FASE 1: PLANEJAMENTO ---")
    plan = agents.plan(job.context, tree, workdir=job.dir, log_fn=log, issue=bool(job.issue))
    tasks = plan.get("tasks", [])
    if not tasks and CONFIG.get("routing", {}).get("profiles", {}).get("planner_confirm"):
        # "Nothing left" stops the continuous loop: never trust the cheap planner alone.
        log(f"planner sem tarefas ({plan.get('analysis', '')[:200]}); confirmando com modelo mais forte")
        plan = agents.plan(job.context, tree, workdir=job.dir, log_fn=log, stage="planner_confirm",
                           issue=bool(job.issue))
        tasks = plan.get("tasks", [])
    job.no_tasks_planned = not tasks
    log(f"plano: {len(tasks)} tarefas | analise: {plan.get('analysis', '')[:300]}")
    for t in tasks:
        log(f"  [{t['id']}] {t['title']}")

    test_command = job.cfg["pipeline"]["test_command"] or plan.get("test_command") or ""

    if not tasks and not pending_changes(job.dir):
        # Nothing planned and nothing to validate: going on to review let the reviewer
        # demand "the missing implementation" and an agent code outside any plan.
        log("sem tarefas e sem alteracoes pendentes: nada a validar ou publicar")
        job.status = "done"
        job.result = {"tasks": 0, "summaries": [], "test_command": test_command,
                      "no_tasks_planned": True, "analysis": plan.get("analysis", "")}
        log(f"=== JOB {job.id} CONCLUIDO ===")
        return

    if has_git:
        gcfg = job.cfg["git"]
        if gcfg.get("direct_push"):
            git(["check-ref-format", "--branch", branch], job.dir)
            git(["checkout", branch], job.dir)
        else:
            git(["checkout", "-B", branch], job.dir)
        if gcfg.get("auto_commit"):
            git(["var", "GIT_AUTHOR_IDENT"], job.dir)
            git(["var", "GIT_COMMITTER_IDENT"], job.dir)

    summaries = []
    for t in tasks:
        job._check_cancel()
        log(f"--- FASE 2: CODANDO tarefa #{t['id']}: {t['title']} ---")
        context = job.context + "\n\nPlano:\n" + "\n".join(
            f"- {x['title']}" for x in tasks) + "\n\nTarefas ja concluidas:\n" + "\n".join(summaries)
        summary = agents.code_task(t, job.sandbox, context)
        job.remember_backends()
        summaries.append(f"#{t['id']}: {summary[:500]}")
        log(f"tarefa #{t['id']} concluida: {summary[:300]}")

    finish_pipeline(job, test_command, branch, tasks, summaries)


def review_fix(job, detail):
    agents.code_task({"id": "fix", "title": "Ajustes da revisao", "detail": detail, "verify": "rodar os testes"},
                     job.sandbox, job.context)
    job.remember_backends()


def finish_pipeline(job, test_command, branch, tasks, summaries):
    gcfg = job.cfg["git"]
    log = job.log
    commit, rv, looks = None, {}, None
    if test_command:
        log("--- FASE 3: TESTES + CORRECAO ---")
        log(f"{TEST_COMMAND_MARK}{test_command}")
        test_until_green(job, test_command)

    if os.path.isdir(os.path.join(job.dir, ".git")):
        base = diff_base(job)
        diff = tested = full_diff(job, base)
        job._check_cancel()
        if diff.strip():
            looks = visual.run(job, diff, base, git)
            if full_diff(job, base) != diff:  # the visual fixes go through the suite like any other code
                if test_command:
                    test_until_green(job, test_command)
                diff = tested = full_diff(job, base)
        log("--- FASE 4: REVISAO ---")
        if not diff.strip():
            rv = {"approved": True}
            log("sem alteracoes para revisar")
        else:
            easy = bool(tasks) and all(agents.difficulty(t) == "easy" for t in tasks)
            rv = agents.review(diff, job.context, workdir=job.dir, log_fn=log, avoid=job.sandbox.used, easy=easy)
        for _ in range(job.cfg["limits"].get("max_review_fixes", 1)):
            if rv.get("approved", True) or not rv.get("fix_instruction"):
                break
            job._check_cancel()
            log(f"revisor pediu ajustes: {rv.get('issues')}")
            review_fix(job, rv["fix_instruction"])
            rv = agents.review(full_diff(job, base), job.context, workdir=job.dir, log_fn=log,
                               avoid=job.sandbox.used)

        if not rv.get("approved", False):
            raise RuntimeError(f"{REJECTED}{rv.get('issues', '')}")
        # Valida o estado final se algo mudou desde a suite (ajustes da revisao, revisor que editou).
        if test_command and full_diff(job, base) != tested:
            ok, out = run_suite(job, test_command)
            if not ok:
                raise RuntimeError(f"testes finais falharam: {out[-3000:]}")

        if gcfg["auto_commit"]:
            job._check_cancel()
            log("--- FASE 5: COMMIT ---")
            git(["add", "-A"], job.dir)
            if git(["diff", "--cached", "--name-only"], job.dir):
                titles = "; ".join(str(t.get("title", ""))[:50] for t in tasks[:3])
                fallback = f"feat: {titles or job.instruction[:60]}"[:120]
                log(git(["commit", "-m", commit_message(rv.get("commit_message"), fallback, gcfg, job.issue)],
                        job.dir))
            if git(["rev-parse", "HEAD"], job.dir) == base:
                log("sem alteracoes para publicar")
            elif gcfg.get("direct_push", False):
                commit = publish(job, branch, test_command)
            elif gcfg.get("create_pr"):
                git(["push", job.repo or "origin", f"HEAD:refs/heads/{branch}"], job.dir)
                pr = subprocess.run(
                    ["gh", "pr", "create", "--fill", "--base", base_branch(job.dir, gcfg),
                     "--head", branch], cwd=job.dir, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", check=True)
                commit = git(["rev-parse", "HEAD"], job.dir)
                log(f"PR: {pr.stdout[-500:]}")

    job.status = "done"
    job.result = {"tasks": len(tasks), "summaries": summaries, "test_command": test_command,
                  "no_tasks_planned": getattr(job, "no_tasks_planned", False),
                  "commit": commit, "summary": rv.get("summary") or "",
                  "manual_checks": rv.get("manual_checks") or [], "backends": sorted(job.sandbox.used), "visual": looks}
    log(f"=== JOB {job.id} CONCLUIDO ===")
