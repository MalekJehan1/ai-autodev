from .llm import CONFIG
from .openrouter_backend import tool_agent_run


def google_run(stage, workdir, prompt, log_fn):
    config = CONFIG.get("google_ai_studio", {})
    if not config.get("enabled"):
        raise RuntimeError("Google AI Studio desativado")
    if stage != "coder":
        raise RuntimeError("Google AI Studio reservado ao coder de tarefas simples")
    model = config.get("model", "gemini/gemini-2.5-flash-lite")
    if model != "gemini/gemini-2.5-flash-lite":
        raise RuntimeError("Google restrito ao Flash-Lite")
    log_fn("Google AI Studio: tarefa simples com Gemini Flash-Lite")
    return tool_agent_run(model, stage, workdir, prompt, log_fn)
