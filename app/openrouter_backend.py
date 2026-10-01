"""Additional API backend, constrained to OpenRouter's free router."""
import json

from .llm import CONFIG, chat, msg_to_dict
from .rules import SHARED_INFRA_RULE
from .tools.sandbox import Sandbox, TOOLS_SCHEMA, execute_tool


def openrouter_run(stage, workdir, prompt, log_fn):
    config = CONFIG.get("openrouter", {})
    model = config.get("model", "openrouter/free")
    # Deliberately allow only the free router, never auto or a paid model.
    if model != "openrouter/free":
        raise RuntimeError("OpenRouter restrito a openrouter/free")
    model = "openrouter/" + model  # LiteLLM provider prefix
    log_fn(f"OpenRouter gratuito: {stage}")
    return tool_agent_run(model, stage, workdir, prompt, log_fn)


def tool_agent_run(model, stage, workdir, prompt, log_fn):
    messages = [{"role": "user", "content": prompt}]
    if stage in ("planner", "reviewer"):
        # The free router may pick a reasoning model that returns content=None.
        for _ in range(3):
            content = chat(model, messages, json_mode=True).content
            if content and content.strip():
                return content
            log_fn("OpenRouter: resposta vazia; tentando novamente")
        raise RuntimeError("OpenRouter retornou resposta vazia")
    sandbox = Sandbox(workdir, log_fn=log_fn)
    messages.insert(0, {"role": "system", "content":
        "Use as ferramentas para implementar e verificar a tarefa. Nao faca commit, push ou PR. "
        "Chame done somente apos concluir. Se faltar contexto, leia os arquivos do projeto. "
        + SHARED_INFRA_RULE})
    for _ in range(CONFIG["limits"]["max_agent_iterations"]):
        msg = chat(model, messages, tools=TOOLS_SCHEMA, temperature=0.1)
        messages.append(msg_to_dict(msg))
        calls = getattr(msg, "tool_calls", None)
        if not calls:
            messages.append({"role": "user", "content": "Use as ferramentas ou conclua com done."})
            continue
        summary = None
        for tc in calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
                if not isinstance(args, dict):
                    raise ValueError("argumentos devem ser um objeto")
            except (json.JSONDecodeError, ValueError, TypeError):
                result = "ERRO: argumentos invalidos. Repita a ferramenta com um objeto JSON valido e completo."
            else:
                result = execute_tool(sandbox, tc.function.name, args)
            if result.startswith("DONE:"):
                summary = result[5:]
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
        if summary is not None:
            return summary
    raise RuntimeError("API: limite de iteracoes sem concluir a tarefa")
