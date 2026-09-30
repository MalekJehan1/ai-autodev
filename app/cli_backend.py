import logging
import os
import shutil
import subprocess
import tempfile

from .llm import CONFIG

log = logging.getLogger("cli")

_RATE_PATTERNS = (
    "rate limit", "usage limit", "quota", "429", "credit balance",
    "limit reached", "exceeded your", "too many requests", "insufficient_quota",
)


class RateLimitError(RuntimeError):
    pass


def _raise_for_failure(prefix: str, code: int, out: str):
    low = out.lower()
    if any(p in low for p in _RATE_PATTERNS):
        raise RateLimitError(f"{prefix} (exit {code}): limite de uso detectado: {out[-1500:]}")
    raise RuntimeError(f"{prefix} (exit {code}): {out[-3000:]}")


def _exe(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"CLI '{name}' nao encontrada no PATH")
    if path.lower().endswith((".cmd", ".bat")):
        real = _resolve_shim(path)
        if real:
            return real
    return path


def _resolve_shim(shim_path: str) -> str | None:
    import re
    try:
        with open(shim_path, encoding="utf-8", errors="replace") as f:
            content = f.read()
        m = re.search(r'"%dp0%\\([^"]+\.exe)"', content)
        if m:
            candidate = os.path.join(os.path.dirname(shim_path), m.group(1))
            if os.path.isfile(candidate):
                return candidate
    except OSError:
        pass
    return None


def _run(argv: list, cwd: str, timeout: int, stdin_text: str | None = None) -> tuple[int, str]:
    r = subprocess.run(
        argv, cwd=cwd, capture_output=True, text=True,
        timeout=timeout, input=stdin_text, encoding="utf-8", errors="replace",
    )
    return r.returncode, (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")


def codex_exec(workdir: str, prompt: str, model: str | None = None,
               timeout: int | None = None, log_fn=None, effort: str | None = None) -> str:
    timeout = timeout or CONFIG["limits"]["agent_timeout"]
    argv = [_exe("codex"), "exec", "--dangerously-bypass-approvals-and-sandbox",
            "--skip-git-repo-check", "--color", "never", "-C", os.path.abspath(workdir)]
    if model:
        argv += ["-m", model]
    if effort:
        if effort not in ("low", "medium", "high"):
            raise ValueError("esforco Codex invalido")
        argv += ["-c", f'model_reasoning_effort="{effort}"']
    last = tempfile.NamedTemporaryFile("r", suffix=".md", delete=False, encoding="utf-8")
    last.close()
    argv += ["-o", last.name, "-"]
    (log_fn or log.info)(f"codex exec ({model or 'default'}) em {workdir}")
    try:
        code, out = _run(argv, workdir, timeout, stdin_text=prompt)
        try:
            with open(last.name, encoding="utf-8") as f:
                final = f.read().strip()
        except OSError:
            final = ""
        if code != 0:
            _raise_for_failure("codex exec falhou", code, out)
        return final or out[-5000:]
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"codex exec excedeu {timeout}s")
    finally:
        os.unlink(last.name)


def opencode_run(workdir: str, prompt: str, model: str | None = None,
                 timeout: int | None = None, log_fn=None) -> str:
    timeout = timeout or CONFIG["limits"]["agent_timeout"]
    argv = [_exe("opencode"), "run", "--standalone", "--auto"]
    if model:
        argv += ["-m", model]
    prompt_file = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
    with prompt_file:
        prompt_file.write(prompt)
    argv += ["--file", prompt_file.name,
             "Execute as instrucoes completas do arquivo anexado. Respeite o formato de resposta solicitado."]
    (log_fn or log.info)(f"opencode run ({model or 'default'}) em {workdir}")
    try:
        code, out = _run(argv, workdir, timeout)
        if code != 0:
            _raise_for_failure("opencode run falhou", code, out)
        return out.strip()
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"opencode run excedeu {timeout}s")
    finally:
        os.unlink(prompt_file.name)


def extract_json(text: str) -> dict:
    import json as _json
    t = text.strip()
    if t.startswith("```"):
        lines = t.splitlines()
        lines = [l for l in lines if not l.strip().startswith("```")]
        t = "\n".join(lines)
    decoder = _json.JSONDecoder()
    candidates = []
    offset = 0
    while offset < len(t):
        start = t.find("{", offset)
        if start < 0:
            break
        try:
            obj, length = decoder.raw_decode(t[start:])
        except _json.JSONDecodeError:
            offset = start + 1
            continue
        if isinstance(obj, dict):
            candidates.append(obj)
        offset = start + length
    # Ignore CLI metadata and quoted tool output; prefer the final stage response.
    for obj in reversed(candidates):
        if isinstance(obj.get("approved"), bool) or isinstance(obj.get("tasks"), list):
            return obj
    if len(candidates) == 1:
        return candidates[0]
    raise ValueError("sem objeto JSON de planejamento/revisao valido na resposta")
