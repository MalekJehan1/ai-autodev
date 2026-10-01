import json
import logging
import os

from .cli_backend import RateLimitError, claude_exec, codex_exec, extract_json, opencode_run
from .llm import CONFIG, chat, chat_json, model_for, msg_to_dict
from .tools.sandbox import TOOLS_SCHEMA, Sandbox, execute_tool
from .routing import routes, difficulty, available, exhausted, live
from .rules import SHARED_INFRA_RULE

log = logging.getLogger("agents")

BACKEND = CONFIG.get("backend", "api")
CLI = CONFIG.get("cli", {})


def _cli_call(stage: str, workdir: str, prompt: str, log_fn=None,
              backend: str | None = None, model: str | None = None, level: str | None = None,
              attempt: int = 1, parse=None):
    """Try profile candidates in order (cheap first). `parse` validates the output;
    a parse failure moves on to the next candidate instead of failing the job.
    Candidates with `min_attempt` (expensive models) only run on later fix attempts."""
    logf = log_fn or log.info
    parse = parse or (lambda out: out)
    candidates = routes(live(CONFIG), stage, level)
    if candidates:
        last = None
        for candidate in candidates:
            be = candidate["backend"]
            if attempt < candidate.get("min_attempt", 1):
                continue
            if not available(be):
                logf(f"{be}: quota em cooldown; usando alternativa")
                continue
            md = candidate["model"]
            effort = candidate.get("effort")
            logf(f"perfil {level or stage}: {be}/{md} esforco={effort or 'padrao'}")
            try:
                if be == "codex":
                    return parse(codex_exec(workdir, prompt, model=md, log_fn=logf, effort=effort))
                if be == "opencode":
                    return parse(opencode_run(workdir, prompt, model=md, log_fn=logf))
                if be == "claude":
                    return parse(claude_exec(workdir, prompt, model=md, log_fn=logf, effort=effort))
                raise ValueError("backend de perfil desconhecido")
            except RateLimitError as exc:
                last = exc
                exhausted(be, CONFIG.get("routing", {}).get("quota_cooldown_seconds", 1800))
                logf(f"{be}: quota esgotada; cooldown ativado")
            except (RuntimeError, OSError, ValueError) as exc:
                last = exc
                logf(f"{be}/{md} falhou ({type(exc).__name__}: {str(exc)[:200]}); usando alternativa")
        if CONFIG.get("openrouter", {}).get("enabled") and os.getenv("OPENROUTER_API_KEY"):
            from .openrouter_backend import openrouter_run
            return parse(openrouter_run(stage, workdir, prompt, logf))
        raise last or RateLimitError("provedores em cooldown de quota")
    backend = backend or CLI.get(f"{stage}_backend", "codex")
    model = model if model is not None else (CLI.get(f"{stage}_model") or None)
    if backend == "gemini":
        from .google_backend import google_run
        try:
            return google_run(stage, workdir, prompt, logf)
        except Exception as exc:
            logf(f"AVISO: Google indisponivel ({type(exc).__name__}); usando opencode/Codex")
            backend = "opencode"
            model = CLI.get("planner_model") or None
    if backend == "openrouter":
        from .openrouter_backend import openrouter_run
        return openrouter_run(stage, workdir, prompt, logf)
    if backend == "codex":
        fallback = ("opencode", CLI.get("planner_model") or None)
    else:
        fallback = ("codex", None)
    last = None
    for be, md in ((backend, model), fallback):
        try:
            if be == "codex":
                return codex_exec(workdir, prompt, model=md, log_fn=logf)
            return opencode_run(workdir, prompt, model=md, log_fn=logf)
        except (RuntimeError, OSError) as e:
            last = e
            logf(f"AVISO: backend '{be}' indisponivel ({type(e).__name__}); tentando alternativa")
    if CONFIG.get("openrouter", {}).get("enabled") and os.getenv("OPENROUTER_API_KEY"):
        from .openrouter_backend import openrouter_run
        logf("AVISO: backends CLI sem quota -> OpenRouter gratuito")
        return openrouter_run(stage, workdir, prompt, logf)
    raise last


def _is_easy(task: dict) -> bool:
    return str(task.get("difficulty", "")).strip().lower() == "easy"


def plan(instruction: str, tree: str, workdir: str = None, log_fn=None, stage: str = "planner") -> dict:
    fmt = ('{"analysis": "...", "test_command": "comando que valida o projeto (ou vazio)", '
           '"tasks": [{"id": 1, "title": "...", "detail": "criterios de aceite objetivos", '
           '"verify": "como verificar", "difficulty": "easy|medium|hard"}]}\n'
           'difficulty: "easy" = tarefa mecanica, poucos arquivos, sem decisoes de arquitetura '
           '(docs, marcacao de TODO, wiring simples, renomear, ajustes de configuracao); '
           '"medium" = implementacao localizada e testes comuns; '
           '"hard" = seguranca, arquitetura, logica nova, tempo real, concorrencia, testes complexos ou multi-arquivos.')
    system = (
        "Voce e um tech lead. Receba uma instrucao e a arvore de arquivos de um projeto "
        "e produza um plano de execucao autonomo. Quebre em tarefas pequenas, ordenadas e "
        "independentes o suficiente para um agente executar uma a uma.\n"
        f"Responda SOMENTE um objeto JSON valido, sem markdown, no formato:\n{fmt}"
    )
    if stage == "planner_confirm":
        # Second opinion on "nothing left": it must catch a missed TODO item, not invent work.
        system += (
            "\nSEGUNDA OPINIAO: outro planner concluiu que nao resta trabalho implementavel. "
            "Retorne tarefas SOMENTE se corresponderem a itens [ ] ja existentes no TODO que possam ser "
            "implementados e validados aqui; cite o numero do item no title. Nao crie funcionalidades, "
            "ferramentas, modos, alertas ou documentacao que o TODO nao peca, nem amplie itens genericos "
            "(ex.: hardening) com novas ideias. Na duvida, retorne tasks: []."
        )
    user = f"INSTRUCAO:\n{instruction}\n\nARVORE DO PROJETO:\n{tree[:15000]}"
    if BACKEND == "cli":
        out = _cli_call(stage, workdir or ".",
                        f"{system}\n\n{user}\n\nIMPORTANTE: sua resposta final deve conter APENAS o JSON.",
                        log_fn=log_fn, parse=extract_json)
        return out if isinstance(out, dict) else extract_json(out)
    return chat_json(model_for("planner"), [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])


def code_task(task: dict, sandbox: Sandbox, context: str) -> str:
    if BACKEND == "cli":
        easy = _is_easy(task)
        be = CLI.get("easy_coder_backend") if easy else None
        md = CLI.get("easy_coder_model") if easy else None
        if easy:
            sandbox.log(f"tarefa #{task['id']} easy -> backend {be or 'opencode'}/{md or 'go'}")
        prompt = (
            "Voce e um engenheiro de software senior trabalhando de forma 100% autonoma neste repositorio.\n"
            "Regras: siga o estilo e as convencoes do codigo existente (leia README/TODO e arquivos vizinhos); "
            "nao saia do escopo da tarefa; nao faca git commit; rode os testes relevantes do modulo antes de terminar.\n"
            f"{SHARED_INFRA_RULE}\n\n"
            f"CONTEXTO GERAL:\n{context}\n\n"
            f"TAREFA #{task['id']}: {task['title']}\n"
            f"DETALHES: {task['detail']}\n"
            f"VERIFICACAO: {task.get('verify', 'rodar os testes do projeto')}\n\n"
            "Ao final, resuma em poucas linhas o que foi feito e como foi verificado."
        )
        return _cli_call("coder", sandbox.workdir, prompt, log_fn=sandbox.log,
                         backend=be, model=md, level=difficulty(task))[:4000]

    system = (
        "Voce e um engenheiro de software senior trabalhando de forma 100% autonoma. "
        "Use as tools para explorar o projeto, editar arquivos e rodar comandos. "
        "Regras: siga o estilo do codigo existente; rode os testes relevantes antes de terminar; "
        "nao commite (o orquestrador faz isso); se algo estiver ambiguo, tome a decisao mais razoavel "
        "e registre-a no resumo. Chame `done` quando a tarefa estiver completa e verificada. "
        + SHARED_INFRA_RULE
    )
    user = (
        f"CONTEXTO GERAL:\n{context}\n\n"
        f"TAREFA #{task['id']}: {task['title']}\n"
        f"DETALHES: {task['detail']}\n"
        f"VERIFICACAO: {task.get('verify', 'rodar os testes do projeto')}"
    )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    max_iter = CONFIG["limits"]["max_agent_iterations"]

    for i in range(max_iter):
        msg = chat(model_for("coder"), messages, tools=TOOLS_SCHEMA, temperature=0.1)
        messages.append(msg_to_dict(msg))
        tool_calls = getattr(msg, "tool_calls", None)
        if not tool_calls:
            if msg.content:
                messages.append({"role": "user", "content": "Continue. Use as tools ou chame `done` com o resumo."})
            continue
        for tc in tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            result = execute_tool(sandbox, tc.function.name, args)
            if result.startswith("DONE:"):
                log.info("tarefa #%s concluida em %d iteracoes", task["id"], i + 1)
                return result[5:]
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
    return "LIMITE_DE_ITERACOES: tarefa pode estar incompleta"


def run_tests(test_command: str, sandbox: Sandbox) -> tuple[bool, str]:
    out = sandbox.run(test_command, timeout=CONFIG["limits"]["shell_timeout"])
    ok = out.startswith("exit_code=0")
    return ok, out


def fix_failures(test_output: str, sandbox: Sandbox, attempt: int) -> str:
    if BACKEND == "cli":
        prompt = (
            "Os testes deste repositorio falharam. Diagnostique e CORRIJA o codigo "
            "(nao os testes, a menos que um teste esteja objetivamente errado). "
            "Rode os testes novamente ate passarem. Nao faca git commit.\n"
            f"{SHARED_INFRA_RULE}\n\n"
            f"SAIDA DA FALHA (tentativa {attempt}):\n{test_output[-12000:]}"
        )
        return _cli_call("fixer", sandbox.workdir, prompt, log_fn=sandbox.log, attempt=attempt)[:4000]

    system = (
        "Voce e um engenheiro autonomo. Os testes do projeto falharam. Use as tools para "
        "diagnosticar e CORRIGIR o codigo (nao os testes, a menos que o teste esteja objetivamente errado). "
        "Rode os testes novamente ate passarem, depois chame `done`. "
        + SHARED_INFRA_RULE
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"FALHA (tentativa {attempt}):\n{test_output[-12000:]}"},
    ]
    max_iter = CONFIG["limits"]["max_agent_iterations"]
    for i in range(max_iter):
        msg = chat(model_for("tester"), messages, tools=TOOLS_SCHEMA, temperature=0.1)
        messages.append(msg_to_dict(msg))
        tool_calls = getattr(msg, "tool_calls", None)
        if not tool_calls:
            messages.append({"role": "user", "content": "Continue ate os testes passarem, entao chame `done`."})
            continue
        for tc in tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            result = execute_tool(sandbox, tc.function.name, args)
            if result.startswith("DONE:"):
                return result[5:]
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
    return "LIMITE_DE_ITERACOES"


def review(diff: str, instruction: str, workdir: str = None, log_fn=None) -> dict:
    system = (
        "Voce e um code reviewer rigoroso. Analise o diff e a instrucao original. "
        "So reprove por problemas reais: bugs, seguranca, requisitos nao atendidos. Nao reprove por estilo.\n"
        'Responda SOMENTE um objeto JSON valido, sem markdown: '
        '{"approved": true/false, "issues": ["..."], "fix_instruction": "...", '
        '"commit_message": "mensagem conventional commit em portugues descrevendo o diff: '
        'assunto ate 72 chars (tipo(escopo): resumo) + corpo opcional com bullets das principais mudancas"}'
    )
    user = f"INSTRUCAO:\n{instruction}\n\nDIFF:\n{diff[:60000]}"
    if BACKEND == "cli":
        out = _cli_call("reviewer", workdir or ".", f"{system}\n\n{user}", log_fn=log_fn, parse=extract_json)
        return out if isinstance(out, dict) else extract_json(out)
    return chat_json(model_for("reviewer"), [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])
