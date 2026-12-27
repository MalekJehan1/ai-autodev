import json
import logging
import os

from .cli_backend import RateLimitError, agy_exec, claude_exec, codex_exec, extract_json, json_with, opencode_run
from .llm import CONFIG, chat, chat_json, model_for, msg_to_dict
from .tools.sandbox import TOOLS_SCHEMA, Sandbox, execute_tool
from .routing import routes, difficulty, available, exhausted, live
from .rules import SHARED_INFRA_RULE

log = logging.getLogger("agents")

BACKEND = CONFIG.get("backend", "api")
CLI = CONFIG.get("cli", {})


def _cli_call(stage: str, workdir: str, prompt: str, log_fn=None,
              backend: str | None = None, model: str | None = None, level: str | None = None,
              attempt: int = 1, parse=None, avoid=(), used: set | None = None):
    """Try profile candidates in order (cheap first). `parse` validates the output;
    a parse failure moves on to the next candidate instead of failing the job.
    Candidates with `min_attempt` (expensive models) only run on later fix attempts.
    Backends in `avoid` go to the end of the line (a reviewer should not be who coded);
    the backend that answered is added to `used`."""
    logf = log_fn or log.info
    parse = parse or (lambda out: out)
    candidates = routes(live(CONFIG), stage, level)
    if candidates:
        last, no_quota = None, False
        for candidate in sorted(candidates, key=lambda c: c["backend"] in avoid):
            be = candidate["backend"]
            if attempt < candidate.get("min_attempt", 1):
                continue
            if not available(be):
                logf(f"{be}: quota em cooldown; usando alternativa")
                no_quota = True
                continue
            md = candidate["model"]
            effort = candidate.get("effort")
            logf(f"perfil {level or stage}: {be}/{md} esforco={effort or 'padrao'}")
            try:
                if be == "codex":
                    out = codex_exec(workdir, prompt, model=md, log_fn=logf, effort=effort)
                elif be == "opencode":
                    out = opencode_run(workdir, prompt, model=md, log_fn=logf)
                elif be == "claude":
                    out = claude_exec(workdir, prompt, model=md, log_fn=logf, effort=effort)
                elif be == "antigravity":
                    out = agy_exec(workdir, prompt, model=md, log_fn=logf, effort=effort)
                else:
                    raise ValueError("backend de perfil desconhecido")
                out = parse(out)
                if used is not None:
                    used.add(be)
                return out
            except RateLimitError as exc:
                last, no_quota = exc, True
                exhausted(be, CONFIG.get("routing", {}).get("quota_cooldown_seconds", 1800))
                logf(f"{be}: quota esgotada; cooldown ativado")
            except (RuntimeError, OSError, ValueError) as exc:
                last = exc
                logf(f"{be}/{md} falhou ({type(exc).__name__}: {str(exc)[:200]}); usando alternativa")
        if CONFIG.get("openrouter", {}).get("enabled") and os.getenv("OPENROUTER_API_KEY"):
            from .openrouter_backend import openrouter_run
            return parse(openrouter_run(stage, workdir, prompt, logf))
        if no_quota and not isinstance(last, RateLimitError):
            # Someone was skipped for quota: waiting can still solve this, so say so.
            raise RateLimitError(f"provedores sem quota; ultima falha: {last}")
        raise last or RateLimitError("provedores em cooldown de quota")
    backend = backend or CLI.get(f"{stage}_backend", "codex")
    model = model if model is not None else (CLI.get(f"{stage}_model") or None)
    if backend == "gemini":
        from .google_backend import google_run
        try:
            return google_run(stage, workdir, prompt, logf)
        except Exception as exc:
            logf(f"AVISO: Google indisponivel ({type(exc).__name__}); usando opencode/Codex")
            backend = "opencode"
            model = CLI.get("planner_model") or None
    if backend == "openrouter":
        from .openrouter_backend import openrouter_run
        return openrouter_run(stage, workdir, prompt, logf)
    if backend == "codex":
        fallback = ("opencode", CLI.get("planner_model") or None)
    else:
        fallback = ("codex", None)
    last = None
    for be, md in ((backend, model), fallback):
        try:
            if be == "codex":
                return codex_exec(workdir, prompt, model=md, log_fn=logf)
            return opencode_run(workdir, prompt, model=md, log_fn=logf)
        except (RuntimeError, OSError) as e:
            last = e
            logf(f"AVISO: backend '{be}' indisponivel ({type(e).__name__}); tentando alternativa")
    if CONFIG.get("openrouter", {}).get("enabled") and os.getenv("OPENROUTER_API_KEY"):
        from .openrouter_backend import openrouter_run
        logf("AVISO: backends CLI sem quota -> OpenRouter gratuito")
        return openrouter_run(stage, workdir, prompt, logf)
    raise last


def _is_easy(task: dict) -> bool:
    return str(task.get("difficulty", "")).strip().lower() == "easy"


def plan(instruction: str, tree: str, workdir: str = None, log_fn=None, stage: str = "planner",
         issue: bool = False) -> dict:
    fmt = ('{"analysis": "...", "test_command": "comando que valida o projeto (ou vazio)", '
           '"tasks": [{"id": 1, "title": "...", "detail": "criterios de aceite objetivos", '
           '"verify": "como verificar", "difficulty": "easy|medium|hard"}]}\n'
           'difficulty: "easy" = tarefa mecanica, poucos arquivos, sem decisoes de arquitetura '
           '(docs, marcacao de TODO, wiring simples, renomear, ajustes de configuracao); '
           '"medium" = o normal: funcionalidade com caminho claro, mesmo em varios arquivos e com testes novos; '
           '"hard" = so quando o caminho e incerto ou um erro sai caro: bug sem causa conhecida, fisica, concorrencia, '
           'tempo real, seguranca, mudanca de arquitetura. Hard usa o modelo mais caro: na duvida, medium.')
    if "visual" in live(CONFIG).get("routing", {}).get("profiles", {}):
        fmt += (' "visual" = o resultado depende de ficar bonito ou parecido com o real: modelo 3D, fachada, luz, '
                'cor, textura, cenario.')
    system = (
        "Voce e um tech lead. Receba uma instrucao e a arvore de arquivos de um projeto "
        "e produza um plano de execucao autonomo. Quebre em tarefas pequenas, ordenadas e "
        "independentes o suficiente para um agente executar uma a uma.\n"
        "Nao altere nenhum arquivo nesta etapa. No detail, cite os arquivos e funcoes que voce ja "
        "localizou, para o executor nao procurar de novo.\n"
        f"Responda SOMENTE um objeto JSON valido, sem markdown, no formato:\n{fmt}"
    )
    if stage == "planner_confirm" and issue:
        system += (
            "\nSEGUNDA OPINIAO: outro planner concluiu que esta issue nao tem trabalho implementavel. "
            "Retorne tarefas SOMENTE se algum criterio da issue ainda nao estiver atendido no codigo e puder "
            "ser implementado e validado aqui. Nao amplie a issue. Se realmente nao der, retorne tasks: [] "
            "e explique em analysis, em linguagem simples, o que falta e quem precisa agir."
        )
    elif stage == "planner_confirm":
        # Second opinion on "nothing left": it must catch a missed TODO item, not invent work.
        system += (
            "\nSEGUNDA OPINIAO: outro planner concluiu que nao resta trabalho implementavel. "
            "Retorne tarefas SOMENTE se corresponderem a itens [ ] ja existentes no TODO que possam ser "
            "implementados e validados aqui; cite o numero do item no title. Nao crie funcionalidades, "
            "ferramentas, modos, alertas ou documentacao que o TODO nao peca, nem amplie itens genericos "
            "(ex.: hardening) com novas ideias. Na duvida, retorne tasks: []."
        )
    user = f"INSTRUCAO:\n{instruction}\n\nARVORE DO PROJETO:\n{tree[:15000]}"
    if BACKEND == "cli":
        out = _cli_call(stage, workdir or ".",
                        f"{system}\n\n{user}\n\nIMPORTANTE: sua resposta final deve conter APENAS o JSON.",
                        log_fn=log_fn, parse=extract_json)
        return out if isinstance(out, dict) else extract_json(out)
    return chat_json(model_for("planner"), [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])


def code_task(task: dict, sandbox: Sandbox, context: str) -> str:
    if BACKEND == "cli":
        easy = _is_easy(task)
        be = CLI.get("easy_coder_backend") if easy else None
        md = CLI.get("easy_coder_model") if easy else None
        if easy and not routes(live(CONFIG), "coder", "easy"):  # profiles log their own choice
            sandbox.log(f"tarefa #{task['id']} easy -> backend {be or 'opencode'}/{md or 'go'}")
        prompt = (
            "Voce e um engenheiro de software senior trabalhando de forma 100% autonoma neste repositorio.\n"
            "Regras: siga o estilo e as convencoes do codigo existente (leia README/TODO e arquivos vizinhos); "
            "nao saia do escopo da tarefa; rode so os testes relevantes do modulo antes de terminar "
            "(a suite completa roda depois, sozinha); encerre todo servidor ou processo que abrir; "
            "grave todo arquivo de texto em UTF-8 sem BOM (o PowerShell nao faz isso sozinho).\n"
            "O orquestrador cuida do git e do GitHub: nao faca commit, push, troca de branch, PR nem use gh.\n"
            f"{SHARED_INFRA_RULE}\n\n"
            f"CONTEXTO GERAL:\n{context}\n\n"
            f"TAREFA #{task['id']}: {task['title']}\n"
            f"DETALHES: {task['detail']}\n"
            f"VERIFICACAO: {task.get('verify', 'rodar os testes do projeto')}\n\n"
            "Ao final, resuma em poucas linhas o que foi feito e como foi verificado."
        )
        return _cli_call("coder", sandbox.workdir, prompt, log_fn=sandbox.log,
                         backend=be, model=md, level=difficulty(task), used=sandbox.used)[:4000]

    system = (
        "Voce e um engenheiro de software senior trabalhando de forma 100% autonoma. "
        "Use as tools para explorar o projeto, editar arquivos e rodar comandos. "
        "Regras: siga o estilo do codigo existente; rode os testes relevantes antes de terminar; "
        "nao commite (o orquestrador faz isso); se algo estiver ambiguo, tome a decisao mais razoavel "
        "e registre-a no resumo. Chame `done` quando a tarefa estiver completa e verificada. "
        + SHARED_INFRA_RULE
    )
    user = (
        f"CONTEXTO GERAL:\n{context}\n\n"
        f"TAREFA #{task['id']}: {task['title']}\n"
        f"DETALHES: {task['detail']}\n"
        f"VERIFICACAO: {task.get('verify', 'rodar os testes do projeto')}"
    )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    max_iter = CONFIG["limits"]["max_agent_iterations"]

    for i in range(max_iter):
        msg = chat(model_for("coder"), messages, tools=TOOLS_SCHEMA, temperature=0.1)
        messages.append(msg_to_dict(msg))
        tool_calls = getattr(msg, "tool_calls", None)
        if not tool_calls:
            if msg.content:
                messages.append({"role": "user", "content": "Continue. Use as tools ou chame `done` com o resumo."})
            continue
        for tc in tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            result = execute_tool(sandbox, tc.function.name, args)
            if result.startswith("DONE:"):
                log.info("tarefa #%s concluida em %d iteracoes", task["id"], i + 1)
                return result[5:]
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
    return "LIMITE_DE_ITERACOES: tarefa pode estar incompleta"


def run_tests(test_command: str, sandbox: Sandbox, timeout: int | None = None) -> tuple[bool, str]:
    out = sandbox.run(test_command, timeout=timeout or CONFIG["limits"]["shell_timeout"])
    ok = out.startswith("exit_code=0")
    return ok, out


def fix_failures(test_output: str, sandbox: Sandbox, attempt: int, context: str = "") -> str:
    if BACKEND == "cli":
        prompt = (
            "Os testes deste repositorio falharam. Diagnostique e CORRIJA o codigo "
            "(nao os testes, a menos que um teste esteja objetivamente errado). "
            "Rode primeiro so o teste que falhou; se ele passar sozinho, trate como teste instavel e corrija a "
            "causa sem apagar nem enfraquecer a verificacao. Nao faca git commit, push nem use gh.\n"
            f"{SHARED_INFRA_RULE}\n\n"
            + (f"O QUE ESTA SENDO FEITO (contexto):\n{context[:6000]}\n\n" if context else "") +
            f"SAIDA DA FALHA (tentativa {attempt}):\n{test_output[-12000:]}"
        )
        return _cli_call("fixer", sandbox.workdir, prompt, log_fn=sandbox.log, attempt=attempt,
                         used=sandbox.used)[:4000]

    system = (
        "Voce e um engenheiro autonomo. Os testes do projeto falharam. Use as tools para "
        "diagnosticar e CORRIGIR o codigo (nao os testes, a menos que o teste esteja objetivamente errado). "
        "Rode os testes novamente ate passarem, depois chame `done`. "
        + SHARED_INFRA_RULE
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"FALHA (tentativa {attempt}):\n{test_output[-12000:]}"},
    ]
    max_iter = CONFIG["limits"]["max_agent_iterations"]
    for i in range(max_iter):
        msg = chat(model_for("tester"), messages, tools=TOOLS_SCHEMA, temperature=0.1)
        messages.append(msg_to_dict(msg))
        tool_calls = getattr(msg, "tool_calls", None)
        if not tool_calls:
            messages.append({"role": "user", "content": "Continue ate os testes passarem, entao chame `done`."})
            continue
        for tc in tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            result = execute_tool(sandbox, tc.function.name, args)
            if result.startswith("DONE:"):
                return result[5:]
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
    return "LIMITE_DE_ITERACOES"


def resolve_conflicts(files: list[str], sandbox: Sandbox, context: str = "") -> str:
    task = {"id": "conflito", "title": "Resolver conflitos de um git rebase", "difficulty": "medium",
            "detail": "Outra pessoa enviou mudancas para a mesma branch. Resolva os marcadores de conflito "
                      "(<<<<<<<, =======, >>>>>>>) mantendo o que os DOIS lados queriam; na duvida, preserve o "
                      "que ja estava na branch e adapte o nosso. Edite somente o necessario e nao rode "
                      "comandos git que alterem o repositorio.\nArquivos: " + ", ".join(files),
            "verify": "nenhum marcador de conflito restante; testes dos arquivos afetados"}
    return code_task(task, sandbox, context)


def visual_plan(diff: str, instruction: str, guide: str, limit: int, workdir: str = None, log_fn=None) -> dict:
    prompt = (
        "Voce escolhe os angulos para fotografar, dentro do jogo, o que um diff mudou na tela.\n"
        f"Escolha de 1 a {limit} vistas que deixem ver tudo o que mudou: pelo menos uma do chao e, em predio ou praca, "
        "uma do alto; se mudou luz ou letreiro, uma de noite. Tire as coordenadas do codigo e dos dados do "
        "repositorio, nunca de memoria. Se nada do que mudou aparece na cidade (so regra, texto de menu, teste, som), "
        "responda views: [].\nNao altere nenhum arquivo.\n"
        f"{guide}\n"
        'Responda SOMENTE JSON: {"views": [{"nome": "fachada-dia", "vista": "lat,lon,altura", "alvo": "lat,lon,altura", '
        '"hora": "14:00", "clima": "sol", "mostra": "o que deve aparecer"}], "reason": "por que, se views for vazio"}\n\n'
        f"PEDIDO:\n{instruction[:8000]}\n\nDIFF:\n{diff[:30000]}")
    return _cli_call("visual_plan", workdir or ".", prompt, log_fn=log_fn, parse=lambda out: json_with(out, "views"))


def visual_review(shots, views, references, instruction, workdir: str = None, log_fn=None, avoid=()) -> dict:
    shows = {v["nome"]: v.get("mostra", "") for v in views}
    pictures = "\n".join(
        f"- {s['nome']}: {s['png']} | {s.get('hora')} {s.get('clima') or ''} | camera em {s['vista']} olhando para {s['alvo']} "
        f"| deve mostrar: {shows.get(s['nome'], '')}" + (f" | erros do jogo: {s['avisos']}" if s.get("avisos") else "")
        if s.get("png") else f"- {s['nome']}: NAO SAIU ({s.get('erro')})" for s in shots)
    real = ("FOTOS DO LUGAR REAL (referencia, nao copia: compare forma, proporcao, cores e o que da a cara do lugar; so e "
            "problema o que deixa o lugar irreconhecivel, ou o que o pedido exige):\n"
            + "\n".join(f"- {r}" for r in references)) if references else (
        "Nao ha foto do lugar real: nao julgue a fidelidade, so os defeitos que se veem.")
    prompt = (
        "Voce e o diretor de arte do jogo. ABRA cada imagem abaixo com a sua ferramenta de ler arquivos e julgue somente "
        "o que o pedido mudou, no estilo do proprio jogo (simples, poucos poligonos). Nao altere nenhum arquivo.\n"
        "Procure: coisa flutuando, enterrada ou atravessada; face faltando ou piscando; textura esticada; letreiro "
        "cortado, espelhado ou ilegivel; tamanho errado perto de carros e gente; cor ou luz que destoa; e o que foi "
        "pedido e nao aparece. Nao invente defeito para ter o que dizer, e ignore o que ja existia em volta.\n"
        "Angulo tapado ou mal escolhido nao e problema do trabalho: devolva outro em better_views, com o mesmo nome.\n"
        "serious: true so para defeito que qualquer pessoa notaria na hora, ou para o pedido que nao aparece.\n"
        'Responda SOMENTE JSON: {"approved": true/false, "looks": "como ficou, em 1 ou 2 frases simples", '
        '"problems": [{"view": "nome", "what": "defeito, em linguagem simples", "fix": "como corrigir", "serious": false}], '
        '"better_views": [{"nome": "o mesmo nome", "vista": "lat,lon,altura", "alvo": "lat,lon,altura"}]}\n\n'
        f"PEDIDO:\n{instruction[:8000]}\n\nPRINTS DO JOGO:\n{pictures}\n\n{real}")
    return _cli_call("visual_review", workdir or ".", prompt, log_fn=log_fn, avoid=avoid,
                     parse=lambda out: json_with(out, "approved"))


REVIEW_DIFF_LIMIT = 60000


def review(diff: str, instruction: str, workdir: str = None, log_fn=None, avoid=(), easy: bool = False) -> dict:
    system = (
        "Voce e um code reviewer rigoroso. Analise o diff e a instrucao original. "
        "So reprove por problemas reais: bugs, seguranca, requisitos nao atendidos, teste apagado ou "
        "enfraquecido so para passar. Nao reprove por estilo. Um criterio que so uma pessoa pode conferir "
        "(jogar, medir em aparelho real, ouvir) nao reprova: liste em manual_checks. "
        "Voce pode ler o repositorio, mas nao altere nenhum arquivo.\n"
        'Responda SOMENTE um objeto JSON valido, sem markdown: '
        '{"approved": true/false, "issues": ["..."], "fix_instruction": "...", '
        '"commit_message": "mensagem conventional commit em portugues descrevendo o diff: '
        'assunto ate 72 chars (tipo(escopo): resumo) + corpo opcional com bullets das principais mudancas", '
        '"summary": "o que mudou para quem usa, em 1 a 4 frases simples", '
        '"manual_checks": ["o que uma pessoa deve abrir e conferir"]}'
    )
    cut = ("\n[DIFF CORTADO: leia o restante com git diff e nos arquivos do repositorio]"
           if len(diff) > REVIEW_DIFF_LIMIT else "")
    user = f"INSTRUCAO:\n{instruction}\n\nDIFF:\n{diff[:REVIEW_DIFF_LIMIT]}{cut}"
    if BACKEND == "cli":
        # Optional cheaper profile: a text change does not need the strongest reviewer.
        stage = "reviewer_easy" if easy and routes(live(CONFIG), "reviewer_easy") else "reviewer"
        out = _cli_call(stage, workdir or ".", f"{system}\n\n{user}", log_fn=log_fn, parse=extract_json,
                        avoid=avoid)
        return out if isinstance(out, dict) else extract_json(out)
    return chat_json(model_for("reviewer"), [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])
