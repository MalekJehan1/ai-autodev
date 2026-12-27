"""Visual stage: take pictures of what changed, have a model that sees look at them, fix, repeat.

Per project (`projects.<repo>.visual`):
  command: tool that takes the pictures; receives {requests} (JSON file) and {out} (folder)
  requires: file that must exist in the repo for the stage to run (older branches skip it)
  paths: changed-file prefixes that can alter the picture
  max_rounds, max_views, guide (how to choose views, for the planner of the pictures)
"""
import html
import json
import os
import re
import shutil
import subprocess
import urllib.request

from . import agents
from .config import BASE

GALLERY = os.path.join(BASE, "data", "visual")
# Photos that stay on this PC (never on GitHub nor in the commit): issue-N/*.png|jpg|webp
LOCAL_REFERENCES = os.path.join(BASE, "data", "referencias")
POINT = re.compile(r"^-?\d{1,3}(\.\d+)?,-?\d{1,3}(\.\d+)?(,\d{1,3}(\.\d+)?)?$")
WEATHER = {"", "sol", "nublado", "chuva", "cerracao", "geada"}
# Only GitHub's own attachment hosts: the login token goes there and nowhere else.
IMAGE = re.compile(r"https://(?:github\.com/user-attachments/assets/[\w-]+"
                   r"|(?:private-)?user-images\.githubusercontent\.com/[^\s\"')<>]+)")


def image_urls(text, limit=6):
    return list(dict.fromkeys(IMAGE.findall(text or "")))[:limit]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _download(url, token):
    """GitHub answers with a redirect to storage; the token must not follow it there."""
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if "//github.com/" in url else {})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=30) as r:
            return r.read(20_000_000)
    except urllib.error.HTTPError as exc:
        if exc.code not in (301, 302, 303, 307, 308) or not exc.headers["Location"].startswith("https://"):
            raise
        with urllib.request.urlopen(exc.headers["Location"], timeout=30) as r:
            return r.read(20_000_000)


def fetch_references(text, folder, log, download=_download):
    urls = image_urls(text)
    if not urls:
        return []
    os.makedirs(folder, exist_ok=True)
    token = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True).stdout.strip()
    found = []
    for i, url in enumerate(urls, 1):
        try:
            data = download(url, token)
        except Exception as exc:
            log(f"foto de referencia {i} nao baixou: {type(exc).__name__}")
            continue
        kind = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpg", b"RIFF": "webp"}
        ext = next((e for magic, e in kind.items() if data.startswith(magic)), None)
        if not ext:
            log(f"foto de referencia {i} nao e imagem; ignorada")
            continue
        path = os.path.join(folder, f"referencia-{i}.{ext}")
        with open(path, "wb") as f:
            f.write(data)
        found.append(path)
    return found


def references(job):
    """Photos of the real place, copied inside .git: every agent can open them and they never reach the commit."""
    folder = os.path.join(job.dir, ".git", "autodev-visual", "referencias")
    shutil.rmtree(folder, ignore_errors=True)
    found = fetch_references(job.instruction, folder, job.log)
    local = os.path.join(LOCAL_REFERENCES, f"issue-{job.issue}")
    if job.issue and os.path.isdir(local):
        os.makedirs(folder, exist_ok=True)
        for name in sorted(os.listdir(local))[:12]:
            if name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                found.append(shutil.copyfile(os.path.join(local, name), os.path.join(folder, f"local-{name}")))
    return found


def brief(job):
    """Whoever plans and codes sees the photos too, not only whoever judges the result."""
    if not job.cfg.get("visual"):
        return ""
    photos = references(job)
    if not photos:
        return ""
    job.log(f"{len(photos)} fotos de referencia para quem programa")
    return ("\n\nFOTOS DE REFERENCIA (abra antes de planejar e de programar; servem de inspiracao, nao de copia exata; "
            "nao as inclua no repositorio nem reproduza marcas):\n" + "\n".join(f"- {p}" for p in photos))


def valid_views(views, limit):
    """Model output reaches a command: keep only what is really a view."""
    good, names = [], set()
    for v in views if isinstance(views, list) else []:
        if not isinstance(v, dict):
            continue
        name = re.sub(r"[^a-z0-9]+", "-", str(v.get("nome", "")).lower()).strip("-")[:40] or f"vista-{len(good) + 1}"
        point, target = (str(v.get(k, "")).replace(" ", "") for k in ("vista", "alvo"))
        hour, weather = str(v.get("hora") or "14:00"), str(v.get("clima") or "")
        if not (POINT.match(point) and POINT.match(target) and re.match(r"^([01]?\d|2[0-3]):[0-5]\d$", hour)):
            continue
        while name in names:
            name += "-b"
        names.add(name)
        good.append({"nome": name, "vista": point, "alvo": target, "hora": hour,
                     "clima": weather if weather in WEATHER else "", "mostra": str(v.get("mostra", ""))[:200]})
    return good[:limit]


def shoot(job, views, folder):
    """Pictures of the current code. Returns the tool's report, one entry per view."""
    cfg = job.cfg["visual"]
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    requests = os.path.join(folder, "pedidos.json")
    with open(requests, "w", encoding="utf-8") as f:
        json.dump(views, f, ensure_ascii=False)
    command = cfg["command"].replace("{requests}", f'"{requests}"').replace("{out}", f'"{folder}"')
    out = job.sandbox.run(command, timeout=120 * len(views) + 60)
    report = os.path.join(folder, "vistas.json")
    if not os.path.isfile(report):
        job.log(f"prints nao sairam: {out[-600:]}")
        return []
    with open(report, encoding="utf-8") as f:
        return json.load(f)


def _wants(job, base, git):
    cfg = job.cfg.get("visual")
    if not cfg:
        return False
    if cfg.get("requires") and not os.path.exists(os.path.join(job.dir, cfg["requires"])):
        job.log("etapa visual: esta copia do projeto ainda nao tem a ferramenta de prints")
        return False
    changed = git(["diff", "--name-only", base], job.dir).splitlines()
    return any(f.startswith(tuple(cfg["paths"])) and not re.search(r"\.test\.\w+$", f) for f in changed)


def run(job, diff, base, git):
    """Returns None when nothing on screen changed, or a dict for the issue comment. Raises on a serious defect."""
    if not _wants(job, base, git):
        return None
    cfg, log = job.cfg["visual"], job.log
    log("--- FASE 3: CONFERENCIA VISUAL ---")
    plan = agents.visual_plan(diff, job.context, cfg.get("guide", ""), cfg.get("max_views", 4),
                              workdir=job.dir, log_fn=log)
    views = valid_views(plan.get("views"), cfg.get("max_views", 4))
    if not views:
        reason = str(plan.get("reason") or "nada mudou na aparencia da cidade")
        log(f"sem prints: {reason[:300]}")
        return {"status": "sem prints", "reason": reason, "views": []}
    # Inside .git: agents can open them and they can never end up in the commit.
    work = os.path.join(job.dir, ".git", "autodev-visual")
    photos = references(job)
    log(f"{len(views)} prints, {len(photos)} fotos de referencia")
    rounds, verdict = [], {}
    limit = cfg.get("max_rounds", 3)
    for number in range(1, limit + 1):
        job._check_cancel()
        folder = os.path.join(work, f"rodada-{number}")
        shots = shoot(job, views, folder)
        if not shots:
            save_gallery(job, rounds, photos)
            return {"status": "sem prints", "reason": "a ferramenta de prints falhou", "views": views}
        seen = [s for s in shots if s.get("png")]
        verdict = agents.visual_review(shots, views, photos, job.context, workdir=job.dir, log_fn=log,
                                       avoid=job.sandbox.used) if seen else \
            {"approved": False, "problems": [{"what": "o jogo nao abriu: " + "; ".join(
                f"{s['nome']}: {s.get('erro')} {s.get('avisos') or ''}" for s in shots), "serious": True}]}
        rounds.append({"folder": folder, "shots": shots, "verdict": verdict})
        problems = [p for p in verdict.get("problems") or [] if isinstance(p, dict)]
        for p in problems:
            log(f"visual: {'GRAVE ' if p.get('serious') else ''}{p.get('view', '')} {str(p.get('what'))[:300]}")
        if (verdict.get("approved") and not problems) or number == limit:
            break
        # A blocked angle is the photographer's fault, not the building's.
        moved = {v["nome"]: v for v in valid_views(verdict.get("better_views"), 99)}
        views = [{**v, **{k: moved[v["nome"]][k] for k in ("vista", "alvo")}} if v["nome"] in moved else v for v in views]
        if problems:
            pictures = "\n".join(f"- {s['nome']}: {s['png']}" for s in seen)
            agents.code_task({
                "id": "visual", "title": "Corrigir o que apareceu errado nos prints", "difficulty": "visual",
                "detail": "Abra os prints e corrija a causa no codigo ou no modelo. Problemas:\n"
                          + "\n".join(f"- [{p.get('view', '')}] {p.get('what')} | sugestao: {p.get('fix', '')}" for p in problems)
                          + f"\n\nPrints atuais:\n{pictures}\n"
                          + ("Fotos do lugar real:\n" + "\n".join(photos) if photos else ""),
                "verify": "tirar os mesmos prints de novo e olhar; rodar os testes do que mudou"}, job.sandbox, job.context)
            job.remember_backends()
        elif not moved:
            break
    save_gallery(job, rounds, photos)
    left = [p for p in verdict.get("problems") or [] if isinstance(p, dict)]
    serious = [str(p.get("what")) for p in left if p.get("serious")]
    if serious:
        raise RuntimeError("visual nao aprovado: " + "; ".join(serious)[:1500])
    return {"status": "aprovado" if not left else "com ressalvas", "rounds": len(rounds),
            "references": len(photos), "problems": [str(p.get("what")) for p in left],
            "looks": verdict.get("looks") or "",
            "views": [{k: v[k] for k in ("nome", "vista", "alvo", "hora", "clima")} for v in views]}


def gallery_path(job):
    return os.path.join(GALLERY, f"issue-{job.issue}" if job.issue else job.id)


def save_gallery(job, rounds, references):
    """data/visual/issue-N/index.html: every round side by side, kept after the workspace is gone."""
    target = gallery_path(job)
    shutil.rmtree(target, ignore_errors=True)
    os.makedirs(target)
    e = html.escape
    parts = []

    def add(path, name, caption):
        shutil.copyfile(path, os.path.join(target, name))
        return f'<figure><a href="{e(name)}"><img src="{e(name)}" alt="{e(caption)}" loading="lazy"></a><figcaption>{e(caption)}</figcaption></figure>'
    for i in range(len(rounds), 0, -1):
        r = rounds[i - 1]
        shots = [add(s["png"], f"r{i}-{os.path.basename(s['png'])}", f"{s['nome']} · {s.get('hora')} {s.get('clima') or ''}")
                 for s in r["shots"] if s.get("png") and os.path.isfile(s["png"])]
        problems = "".join(f"<li>{e(str(p.get('what')))}</li>" for p in r["verdict"].get("problems") or [] if isinstance(p, dict))
        title = "Como ficou" if i == len(rounds) else f"Rodada {i}"
        parts.append(f"<h2>{title}</h2><p>{e(str(r['verdict'].get('looks') or ''))}</p>"
                     f"{'<ul>' + problems + '</ul>' if problems else ''}<div>{''.join(shots)}</div>")
        if i == len(rounds) and references:
            parts.append("<h2>Fotos de referência</h2><div>" + "".join(
                add(p, os.path.basename(p), os.path.basename(p)) for p in references) + "</div>")
    name = f"Issue #{job.issue}" if job.issue else job.id
    with open(os.path.join(target, "index.html"), "w", encoding="utf-8") as f:
        f.write(f"""<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>{e(name)}: prints</title>
<style>body{{font:16px system-ui;margin:24px;background:#14171a;color:#eee}}div{{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(100%,460px),1fr))}}
figure{{margin:0}}img{{width:100%;border-radius:6px}}figcaption{{color:#aaa;font-size:14px}}</style><h1>{e(name)}</h1>{''.join(parts)}</html>""")
    job.log(f"prints guardados em {target}")
