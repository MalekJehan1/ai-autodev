"""GitHub issues as the work queue, through the `gh` CLI (its login, no token here)."""
import json
import os
import re
import subprocess
import tempfile

LABELS = {  # suffix: (color, description)
    "": ("1D76DB", "O AutoDev pode fazer sozinho"),
    "-fazendo": ("FBCA04", "O AutoDev está trabalhando nesta agora"),
    "-travada": ("B60205", "O AutoDev parou aqui. Tire esta etiqueta para ele tentar de novo"),
}
TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")


def dependencies(body):
    """Issue numbers in 'Depende de: #1, #2 e #3' lines."""
    lines = re.findall(r"^[ \t*_>-]*depende de[ \t*_:]*(.*)$", body or "", re.IGNORECASE | re.MULTILINE)
    return sorted({int(n) for line in lines for n in re.findall(r"#(\d+)", line)})


def quiet(text):
    """Model-written text must not ping people nor link other issues by accident."""
    return re.sub(r"@(?=\w)", "@\u200b", str(text or "")).strip()


class GitHub:
    def __init__(self, config, run=None):
        cfg = config.get("issues") or {}
        self.repo = re.sub(r"^https?://github\.com/|\.git$", "", config["repo"])
        self.label = cfg.get("label", "auto")
        self.doing, self.stuck = self.label + "-fazendo", self.label + "-travada"
        self.done_label = cfg.get("done_label", "")
        self.skip = set(cfg.get("skip_labels") or [])
        self.first = cfg.get("first_labels") or []
        self.max_tasks = cfg.get("max_tasks", 4)
        self._run = run or self._gh

    @staticmethod
    def _gh(args):
        r = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60)
        if r.returncode:
            raise RuntimeError(f"gh {' '.join(args[:2])}: {(r.stderr or r.stdout).strip()[:500]}")
        return r.stdout

    def _json(self, *args):
        return json.loads(self._run([*args, "--repo", self.repo]))

    def _view(self, number, fields):
        return self._json("issue", "view", str(number), "--json", fields)

    def ensure_labels(self):
        existing = {l["name"] for l in self._json("label", "list", "--limit", "200", "--json", "name")}
        for suffix, (color, description) in LABELS.items():
            if self.label + suffix not in existing:
                self._run(["label", "create", self.label + suffix, "--color", color,
                           "--description", description, "--repo", self.repo])

    def _ready(self, number):
        dep = self._view(number, "state,labels")
        # Waiting only for a person to test it: the code is already on the branch.
        return dep["state"] == "CLOSED" or self.done_label in {l["name"] for l in dep["labels"]}

    def pick(self):
        """Next issue: labelled, not stuck, free (or ours), dependencies ready."""
        self.ensure_labels()
        return next((issue for issue, wait in self.candidates() if not wait), None)

    def candidates(self):
        """Labelled issues in the order they run, each with why it cannot start yet ('' when it can)."""
        me = json.loads(self._run(["api", "user"]))["login"]
        found = self._json("issue", "list", "--label", self.label, "--state", "open", "--limit", "200",
                           "--json", "number,title,body,labels,assignees")

        def rank(issue):
            names = {l["name"] for l in issue["labels"]}
            return (next((i for i, l in enumerate(self.first) if l in names), len(self.first)), issue["number"])
        for issue in sorted(found, key=rank):
            names = {l["name"] for l in issue["labels"]}
            wait = ""
            if self.stuck in names:
                wait = "Travada: precisa de uma pessoa. O motivo está no comentário."
            elif names & self.skip:
                wait = "Pulada por causa da etiqueta: " + ", ".join(sorted(names & self.skip))
            elif any(a["login"] != me for a in issue["assignees"]):
                wait = "Está com outra pessoa"
            else:
                missing = next((n for n in dependencies(issue["body"]) if not self._ready(n)), None)
                wait = f"Espera a #{missing}" if missing else ""
            yield issue, wait

    def instruction(self, number):
        issue = self._view(number, "title,body,comments")
        comments = [f"[{c['author']['login']}]: {c['body']}" for c in issue["comments"]
                    if c.get("authorAssociation") in TRUSTED][-8:]
        return (
            f"[[issue:{number}]] ISSUE #{number} do GitHub ({self.repo}): {issue['title']}\n\n"
            f"{issue['body']}\n\n"
            + (("COMENTARIOS DO TIME (os mais novos valem mais):\n" + "\n---\n".join(comments))[:8000] + "\n\n"
               if comments else "")
            + "COMO TRABALHAR NESTA ISSUE:\n"
            f"- Faca somente o que ela pede, em no maximo {self.max_tasks} tarefas. Confira antes no codigo o que ja "
            "esta pronto e faca so o que falta.\n"
            "- Criterio que depende de uma pessoa (jogar, medir em aparelho real, gravar som, autorizacao) nao "
            "impede o resto: faca o que da para programar e diga o que ficou para conferir.\n"
            "- Se nada puder ser programado sem uma decisao ou material de fora, responda com tasks: [] e explique "
            "em analysis o que falta.\n"
            "- Todo comportamento novo leva teste automatico. Nunca invente que algo foi testado a mao.\n"
            "- Nao baixe nem inclua modelo, textura, som ou musica sem licenca conferida."
        )

    def _comment(self, number, text):
        # Through a file: long text and quotes do not survive a Windows command line.
        fd, path = tempfile.mkstemp(suffix=".md")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            self._run(["issue", "comment", str(number), "--body-file", path, "--repo", self.repo])
        finally:
            os.unlink(path)

    def _edit(self, number, *args):
        self._run(["issue", "edit", str(number), *args, "--repo", self.repo])

    def claim(self, issue):
        args = ["--add-label", self.doing]
        if not issue.get("assignees"):
            args += ["--add-assignee", "@me"]
        self._edit(issue["number"], *args)

    def release(self, number, unassign=False):
        self._edit(number, "--remove-label", self.doing, *(["--remove-assignee", "@me"] if unassign else []))

    def park(self, number, reason, unassign=False):
        self._edit(number, "--remove-label", self.doing, "--add-label", self.stuck,
                   *(["--remove-assignee", "@me"] if unassign else []))
        self._comment(number, f"🤖 **AutoDev: preciso de uma pessoa aqui**\n\n{quiet(reason)}\n\n"
                              f"Para eu tentar de novo, responda se for preciso e tire a etiqueta `{self.stuck}`.")

    @staticmethod
    def _visual(v):
        if not v:
            return ""
        if not v.get("views"):
            return f"**Visual:** sem prints. {quiet(v.get('reason'))}\n\n"
        lines = [f"**Visual: {v['status']}**" + (f". {quiet(v.get('looks'))}" if v.get("looks") else "")]
        lines += [f"- Ficou diferente do ideal: {quiet(p)}" for p in v.get("problems") or []]
        if v["status"] != "sem prints" and not v.get("references"):
            lines.append("- Não havia foto do lugar real na issue, então a semelhança não foi conferida.")
        lines.append("- Para ver os mesmos ângulos no `npm run dev`, ponha no endereço:")
        lines += [f"  - {x['nome']}: `?vista={x['vista']}&alvo={x['alvo']}&hora={x['hora']}"
                  + (f"&clima={x['clima']}" if x.get("clima") else "") + "`" for x in v["views"]]
        return "\n".join(lines) + "\n\n"

    def finish(self, number, result):
        checks = "\n".join(f"- [ ] {quiet(c)}" for c in result.get("manual_checks") or [])
        self._edit(number, "--remove-label", self.doing, "--remove-label", self.label,
                   *(["--add-label", self.done_label] if self.done_label else []))
        self._comment(number, f"🤖 **AutoDev: enviado, falta alguém testar**\n\n{quiet(result.get('summary'))}\n\n"
                              f"Commit: {result['commit']}\nTestes automáticos e revisão passaram.\n\n"
                              + self._visual(result.get("visual"))
                              + (f"**Para conferir**\n{checks}\n\n" if checks else "")
                              + "Se estiver certo, feche a issue. Se não, comente o que faltou e ponha a etiqueta "
                              f"`{self.label}` de novo.")
