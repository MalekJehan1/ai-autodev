import logging
import os
import shutil
import subprocess
import tempfile

from .llm import CONFIG

log = logging.getLogger("cli")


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
               timeout: int | None = None, log_fn=None) -> str:
    timeout = timeout or CONFIG["limits"]["agent_timeout"]
    argv = [_exe("codex"), "exec", "--dangerously-bypass-approvals-and-sandbox",
            "--skip-git-repo-check", "--color", "never", "-C", os.path.abspath(workdir)]
    if model:
        argv += ["-m", model]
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
            raise RuntimeError(f"codex exec falhou (exit {code}): {out[-3000:]}")
        return final or out[-5000:]
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"codex exec excedeu {timeout}s")
    finally:
        os.unlink(last.name)


def opencode_run(workdir: str, prompt: str, model: str | None = None,
                 timeout: int | None = None, log_fn=None) -> str:
    timeout = timeout or CONFIG["limits"]["agent_timeout"]
    argv = [_exe("opencode"), "run", "--auto"]
    if model:
        argv += ["-m", model]
    argv.append(prompt)
    (log_fn or log.info)(f"opencode run ({model or 'default'}) em {workdir}")
    try:
        code, out = _run(argv, workdir, timeout)
        if code != 0:
            raise RuntimeError(f"opencode run falhou (exit {code}): {out[-3000:]}")
        return out.strip()
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"opencode run excedeu {timeout}s")


def extract_json(text: str) -> dict:
    import json as _json
    t = text.strip()
    if t.startswith("```"):
        lines = t.splitlines()
        lines = [l for l in lines if not l.strip().startswith("```")]
        t = "\n".join(lines)
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"sem JSON na resposta: {text[:500]}")
    return _json.loads(t[start:end + 1])
