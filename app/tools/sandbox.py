import os
import subprocess
import re
import shutil
import tempfile

from .. import proc
from ..llm import CONFIG


class Sandbox:
    def __init__(self, workdir: str, log_fn=None):
        self.workdir = os.path.abspath(workdir)
        self.log = log_fn or (lambda *a: None)
        # Files read only partially: overwriting them from a truncated view loses content.
        self._partial = set()
        # Backends that wrote code here, so the review can go to a different one.
        self.used = set()

    def _safe_path(self, path: str) -> str:
        p = os.path.abspath(os.path.join(self.workdir, path))
        if p != self.workdir and not p.startswith(self.workdir + os.sep):
            raise PermissionError(f"caminho fora do projeto: {path}")
        return p

    def run(self, command: str, timeout: int | None = None) -> str:
        timeout = timeout or CONFIG["limits"]["shell_timeout"]
        max_chars = CONFIG["limits"]["max_output_chars"]
        self.log(f"$ {command}")
        script_path = None
        try:
            argv = command
            use_shell = True
            if os.name == "nt" and re.search(
                r"\$(?:env:|ErrorActionPreference|LASTEXITCODE)|\b(?:Push-Location|Pop-Location|Write-Host|Set-Location)\b",
                command, re.IGNORECASE,
            ) and not re.match(r"^\s*(?:powershell|pwsh)(?:\.exe)?\s", command, re.IGNORECASE):
                # Preserve multiline scripts and quoting without Windows argv limits.
                with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False,
                                                 encoding="utf-8-sig") as script:
                    script.write(command + "\nif ($LASTEXITCODE) { exit $LASTEXITCODE }\n")
                    script_path = script.name
                argv = [shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe",
                        "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-File", script_path]
                use_shell = False
            r = proc.run(argv, shell=use_shell, cwd=self.workdir, timeout=timeout)
            out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
            if len(out) > max_chars:
                # Test runners print the failures and the summary last: keep mostly the tail.
                head = max_chars // 4
                out = f"{out[:head]}\n[... {len(out) - max_chars} caracteres cortados ...]\n{out[head - max_chars:]}"
            self.log(f"[exit={r.returncode}] {out[-2000:]}")
            return f"exit_code={r.returncode}\n{out}"
        except subprocess.TimeoutExpired as exc:
            self.log(f"[timeout {timeout}s]")
            return f"ERRO: comando excedeu {timeout}s (timeout)\n{(exc.output or '')[-3000:]}"
        finally:
            if script_path:
                os.unlink(script_path)

    def read(self, path: str, offset: int = 0) -> str:
        max_chars = CONFIG["limits"]["max_output_chars"]
        p = self._safe_path(path)
        if os.path.isdir(p):
            return "\n".join(sorted(os.listdir(p)))[:max_chars]
        with open(p, encoding="utf-8", errors="replace") as f:
            text = f.read()
        offset = max(0, int(offset or 0))
        chunk = text[offset:offset + max_chars]
        end = offset + len(chunk)
        if end >= len(text):
            self._partial.discard(p)
            return chunk if offset == 0 else chunk + f"\n[FIM: caracteres {offset}-{end} de {len(text)}]"
        self._partial.add(p)
        return chunk + (f"\n[TRUNCADO: caracteres {offset}-{end} de {len(text)}. "
                        f"Leia o resto com read_file offset={end}. Nao sobrescreva este arquivo "
                        "com write_file a partir de uma leitura parcial; para editar trechos use shell.]")

    def write(self, path: str, content: str) -> str:
        p = self._safe_path(path)
        if p in self._partial:
            return ("ERRO: arquivo lido apenas parcialmente; write_file apagaria o conteudo nao lido. "
                    "Leia todos os trechos (offset) ou edite o trecho via shell.")
        if os.path.isfile(p):
            size = os.path.getsize(p)
            if size > CONFIG["limits"]["max_output_chars"] and len(content.encode("utf-8")) < size * 0.7:
                return (f"ERRO: write_file reduziria {path} de {size} para {len(content)} caracteres; "
                        "provavel perda de conteudo. Edite o trecho via shell em vez de reescrever o arquivo.")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        self.log(f"write {path} ({len(content)} chars)")
        return f"ok: {path} gravado"

    def list_tree(self) -> str:
        lines = []
        skip = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
        for root, dirs, files in os.walk(self.workdir):
            dirs[:] = [d for d in dirs if d not in skip]
            depth = root[len(self.workdir):].count(os.sep)
            if depth > 4:
                dirs.clear()
                continue
            for f in files:
                lines.append(os.path.join(root, f)[len(self.workdir) + 1:])
            if len(lines) > 2000:
                break
        return "\n".join(lines[:2000])


TOOLS_SCHEMA = [
    {"type": "function", "function": {
        "name": "shell",
        "description": "Executa comando shell na raiz do projeto. Use para instalar deps, rodar testes, git, buscas (rg/grep).",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"},
        }, "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Le um arquivo (ou lista um diretorio). Caminho relativo a raiz do projeto. "
                       "Arquivos grandes vem em trechos: use offset para continuar.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "offset": {"type": "integer", "description": "caractere inicial (padrao 0)"},
        }, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Cria ou sobrescreve um arquivo com o conteudo completo.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
        }, "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "list_tree",
        "description": "Lista a arvore de arquivos do projeto.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "done",
        "description": "Chame quando a tarefa estiver completa, com um resumo do que foi feito.",
        "parameters": {"type": "object", "properties": {
            "summary": {"type": "string"},
        }, "required": ["summary"]}}},
]


def execute_tool(sandbox: Sandbox, name: str, args: dict) -> str:
    try:
        if name == "shell":
            return sandbox.run(args["command"])
        if name == "read_file":
            return sandbox.read(args["path"], args.get("offset", 0))
        if name == "write_file":
            return sandbox.write(args["path"], args["content"])
        if name == "list_tree":
            return sandbox.list_tree()
        if name == "done":
            return "DONE:" + args.get("summary", "")
        return f"ERRO: tool desconhecida {name}"
    except Exception as e:
        return f"ERRO: {e}"
