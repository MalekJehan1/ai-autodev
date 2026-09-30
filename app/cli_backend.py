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


def _claude_exe() -> str:
    """Claude Code CLI: config, PATH, or the copy bundled with the desktop app."""
    import glob
    configured = CONFIG.get("claude", {}).get("exe")
    if configured and os.path.isfile(configured):
        return configured
    if shutil.which("claude"):
        return _exe("claude")
    # Native installer location (install.ps1); PATH may be stale in a running server.
    native = os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe")
    if os.path.isfile(native):
        return native
    pattern = os.path.join(os.getenv("APPDATA", ""), "Claude", "claude-code", "*", "claude.exe")

    def version(path):
        name = os.path.basename(os.path.dirname(path))
        return tuple(int(p) if p.isdigit() else 0 for p in name.split("."))
    found = sorted(glob.glob(pattern), key=version)
    if not found:
        raise RuntimeError("CLI 'claude' nao encontrada (PATH, claude.exe no config ou app desktop)")
    return found[-1]


def claude_exec(workdir: str, prompt: str, model: str | None = None,
                timeout: int | None = None, log_fn=None, effort: str | None = None) -> str:
    import json as _json
    timeout = timeout or CONFIG["limits"]["agent_timeout"]
    argv = [_claude_exe(), "-p", "--output-format", "json", "--no-session-persistence",
            "--dangerously-skip-permissions"]
    if model:
        argv += ["--model", model]
    if effort:
        if effort not in ("low", "medium", "high"):
            raise ValueError("esforco Claude invalido")
        argv += ["--effort", effort]
    # Force the subscription login (CLAUDE_CODE_OAUTH_TOKEN / claude login), never paid API billing.
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "CLAUDECODE") and not k.startswith("CLAUDE_CODE_ENTRYPOINT")}
    (log_fn or log.info)(f"claude -p ({model or 'default'}) em {workdir}")
    try:
        r = subprocess.run(argv, cwd=workdir, capture_output=True, text=True, timeout=timeout,
                           input=prompt, encoding="utf-8", errors="replace", env=env)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"claude -p excedeu {timeout}s")
    out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
    try:
        data = _json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        data = None
    if not isinstance(data, dict):
        _raise_for_failure("claude -p falhou", r.returncode, out)
    result = data.get("result") or ""
    if data.get("is_error") or r.returncode != 0:
        if "not logged in" in result.lower() or "/login" in result:
            raise RuntimeError("claude -p sem login: rode 'claude setup-token' e defina CLAUDE_CODE_OAUTH_TOKEN no .env")
        _raise_for_failure("claude -p falhou", r.returncode, f"{result}\n{out}")
    if not result.strip():
        raise RuntimeError("claude -p retornou resposta vazia")
    return result.strip()


def extract_json(text: str | None) -> dict:
    import json as _json
    if not text or not text.strip():
        raise ValueError("resposta vazia do modelo (sem JSON)")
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
