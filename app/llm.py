import json
import logging
import os
import time

import litellm
import yaml

log = logging.getLogger("llm")

litellm.drop_params = True
litellm.suppress_debug_info = True

CONFIG = yaml.safe_load(open(os.path.join(os.path.dirname(__file__), "..", "config.yaml"), encoding="utf-8"))
# Per-host test suite (e.g. the Linux container, where the repo only ships test.cmd).
if os.getenv("AUTODEV_TEST_COMMAND"):
    CONFIG.setdefault("pipeline", {})["test_command"] = os.environ["AUTODEV_TEST_COMMAND"]


def model_for(stage: str) -> str:
    return CONFIG["models"][stage]


class LLMError(Exception):
    pass


def chat(model: str, messages: list, tools: list | None = None,
         json_mode: bool = False, temperature: float = 0.2, retries: int = 4):
    kwargs = dict(model=model, messages=messages, temperature=temperature)
    if model.startswith("gemini/"):
        if model != "gemini/gemini-2.5-flash-lite":
            raise LLMError("Google: somente Flash-Lite autorizado para tarefas simples")
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise LLMError("GEMINI_API_KEY nao configurada")
        kwargs.update(api_key=key, timeout=CONFIG["limits"].get("shell_timeout", 600))
    if model.startswith("openrouter/"):
        if model != "openrouter/openrouter/free":
            raise LLMError("OpenRouter: modelo pago ou nao autorizado bloqueado")
        key = os.getenv("OPENROUTER_API_KEY")
        if not key:
            raise LLMError("OPENROUTER_API_KEY nao configurada")
        kwargs.update(api_key=key, api_base="https://openrouter.ai/api/v1",
                      timeout=CONFIG["limits"].get("shell_timeout", 600))
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    last = None
    for attempt in range(retries):
        try:
            resp = litellm.completion(**kwargs)
            usage = getattr(resp, "usage", None)
            if usage:
                log.info("tokens model=%s in=%s out=%s", model,
                         usage.prompt_tokens, usage.completion_tokens)
            return resp.choices[0].message
        except Exception as e:
            last = e
            wait = 2 ** attempt
            log.warning("falha (%s) tentativa %d/%d, aguardando %ds", type(e).__name__, attempt + 1, retries, wait)
            time.sleep(wait)
    raise LLMError(f"todas as tentativas falharam: {type(last).__name__}") from None


def chat_json(model: str, messages: list) -> dict:
    msg = chat(model, messages, json_mode=True)
    return json.loads(msg.content)


def msg_to_dict(msg) -> dict:
    d = {"role": msg.role, "content": msg.content or ""}
    if getattr(msg, "tool_calls", None):
        d["tool_calls"] = [
            {"id": tc.id, "type": "function",
             "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
            for tc in msg.tool_calls
        ]
    return d
