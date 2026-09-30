import json
import logging

from .cli_backend import codex_exec, extract_json, opencode_run
from .llm import CONFIG, chat, chat_json, model_for, msg_to_dict
from .tools.sandbox import TOOLS_SCHEMA, Sandbox, execute_tool

log = logging.getLogger("agents")

BACKEND = CONFIG.get("backend", "api")
CLI = CONFIG.get("cli", {})


def _cli_call(stage: str, workdir: str, prompt: str, log_fn=None) -> str:
    backend = CLI.get(f"{stage}_backend", "codex")
    model = CLI.get(f"{stage}_model") or None
    if backend == "codex":
        return codex_exec(workdir, prompt, model=model, log_fn=log_fn)
    return opencode_run(workdir, prompt, model=model, log_fn=log_fn)


def plan(instruction: str, tree: str, workdir: str = None, log_fn=None) -> dict:
    fmt = ('{"analysis": "...", "test_command": "comando que valida o projeto (ou vazio)", '
           '"tasks": [{"id": 1, "title": "...", "detail": "criterios de aceite objetivos", "verify": "como verificar"}]}')
    system = (
        "Voce e um tech lead. Receba uma instrucao e a arvore de arquivos de um projeto "
        "e produza um plano de execucao autonomo. Quebre em tarefas pequenas, ordenadas e "
        "independentes o suficiente para um agente executar uma a uma.\n"
        f"Responda SOMENTE um objeto JSON valido, sem markdown, no formato:\n{fmt}"
    )
    user = f"INSTRUCAO:\n{instruction}\n\nARVORE DO PROJETO:\n{tree[:15000]}"
    if BACKEND == "cli":
        out = _cli_call("planner", workdir or ".",
                        f"{system}\n\n{user}\n\nIMPORTANTE: sua resposta final deve conter APENAS o JSON.",
                        log_fn=log_fn)
        return extract_json(out)
    return chat_json(model_for("planner"), [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])


def code_task(task: dict, sandbox: Sandbox, context: str) -> str:
    if BACKEND == "cli":
        prompt = (
            "Voce e um engenheiro de software senior trabalhando de forma 100% autonoma neste repositorio.\n"
            "Regras: siga o estilo e as convencoes do codigo existente (leia README/TODO e arquivos vizinhos); "
            "nao saia do escopo da tarefa; nao faca git commit; rode os testes relevantes do modulo antes de terminar.\n\n"
            f"CONTEXTO GERAL:\n{context}\n\n"
            f"TAREFA #{task['id']}: {task['title']}\n"
            f"DETALHES: {task['detail']}\n"
            f"VERIFICACAO: {task.get('verify', 'rodar os testes do projeto')}\n\n"
            "Ao final, resuma em poucas linhas o que foi feito e como foi verificado."
        )
        return _cli_call("coder", sandbox.workdir, prompt, log_fn=sandbox.log)[:4000]

    system = (
        "Voce e um engenheiro de software senior trabalhando de forma 100% autonoma. "
        "Use as tools para explorar o projeto, editar arquivos e rodar comandos. "
        "Regras: siga o estilo do codigo existente; rode os testes relevantes antes de terminar; "
        "nao commite (o orquestrador faz isso); se algo estiver ambiguo, tome a decisao mais razoavel "
        "e registre-a no resumo. Chame `done` quando a tarefa estiver completa e verificada."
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
            "Rode os testes novamente ate passarem. Nao faca git commit.\n\n"
            f"SAIDA DA FALHA (tentativa {attempt}):\n{test_output[-12000:]}"
        )
        return _cli_call("fixer", sandbox.workdir, prompt, log_fn=sandbox.log)[:4000]

    system = (
        "Voce e um engenheiro autonomo. Os testes do projeto falharam. Use as tools para "
        "diagnosticar e CORRIGIR o codigo (nao os testes, a menos que o teste esteja objetivamente errado). "
        "Rode os testes novamente ate passarem, depois chame `done`."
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
        '{"approved": true/false, "issues": ["..."], "fix_instruction": "..."}'
    )
    user = f"INSTRUCAO:\n{instruction}\n\nDIFF:\n{diff[:60000]}"
    if BACKEND == "cli":
        out = _cli_call("reviewer", workdir or ".", f"{system}\n\n{user}", log_fn=log_fn)
        return extract_json(out)
    return chat_json(model_for("reviewer"), [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])
