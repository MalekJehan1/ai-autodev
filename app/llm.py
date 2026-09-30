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


def model_for(stage: str) -> str:
    return CONFIG["models"][stage]


class LLMError(Exception):
    pass


def chat(model: str, messages: list, tools: list | None = None,
         json_mode: bool = False, temperature: float = 0.2, retries: int = 4):
    kwargs = dict(model=model, messages=messages, temperature=temperature)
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
        except litellm.BudgetError as e:
            raise LLMError(f"orcamento excedido: {e}")
        except Exception as e:
            last = e
            wait = 2 ** attempt
            log.warning("falha (%s) tentativa %d/%d, aguardando %ds", e, attempt + 1, retries, wait)
            time.sleep(wait)
    raise LLMError(f"todas as tentativas falharam: {last}")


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
