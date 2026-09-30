# ai-autodev

Orquestrador autônomo de desenvolvimento com IA. Você envia um repositório + uma instrução, e o pipeline executa sem supervisão:

```
PLANEJAR → CODIFICAR (agente com tools) → TESTAR → CORRIGIR → REVISAR → COMMIT/PR
```

Multi-provider via [LiteLLM](https://docs.litellm.ai): OpenAI, Anthropic, Google/Gemini, Groq, Ollama (local), etc.

## Setup

```bash
cp .env.example .env        # preencha as chaves dos providers
# edite config.yaml para escolher o modelo de cada estagio

docker compose up -d --build
```

Sem Docker: `pip install -r requirements.txt && uvicorn app.main:app --port 8000`

## Uso

Enviar um job:

```bash
curl -X POST http://localhost:8000/jobs -H "Content-Type: application/json" -d '{
  "repo": "https://github.com/voce/projeto.git",
  "instruction": "Adicionar autenticacao JWT na API, com testes cobrindo login, refresh e rotas protegidas"
}'
```

`repo` pode ser vazio se você já colocou o projeto em `workspace/<job_id>/`, ou um caminho de um volume montado.

Acompanhar:

```bash
curl http://localhost:8000/jobs                    # lista todos
curl http://localhost:8000/jobs/<id>/logs          # logs completos
curl http://localhost:8000/jobs/<id>/logs?since=42 # log incremental (polling)
curl -X POST http://localhost:8000/jobs/<id>/cancel
```

O resultado fica em `workspace/<job_id>/`. A configuracao atual faz commit como
`Malek Jehani <malek.r.j@hotmail.com>` e push direto na branch base, sem abrir PR.
`git.base_branch` vazio usa a branch padrao do clone; preencha para escolher outra.
O push usa a autenticacao Git ja configurada no host. Protecoes da branch continuam
sendo respeitadas: se o push for recusado, o job falha e conserva o commit local.
Testes finais e revisao automatica devem passar antes do commit.
Para voltar ao fluxo de PR, use `direct_push: false` e `create_pr: true`.
Reinicie o servidor apos alterar o codigo ou o config.yaml.

## Configuração (config.yaml)

| Campo | Descrição |
|---|---|
| `models.planner/coder/reviewer/tester` | modelo de cada estágio — use modelos fortes no coder, baratos no tester |
| `limits.max_agent_iterations` | passos máximos do agente por tarefa |
| `limits.max_fix_attempts` | ciclos teste→correção antes de falhar |
| `pipeline.test_command` | força o comando de teste (vazio = o planner descobre) |
| `git.create_pr` | cria PR via `gh` quando `direct_push` esta desativado |
| `git.direct_push` | envia o commit automaticamente para a branch base, sem PR |
| `git.base_branch` | branch destino; vazio usa a branch do clone |
| `git.user_name/user_email` | identidade do autor e committer |

## Arquitetura

- `app/main.py` — API FastAPI (submissão, logs, cancelamento)
- `app/queue.py` — fila de jobs com SQLite + worker em thread
- `app/orchestrator.py` — pipeline de 5 fases com loop de correção
- `app/agents.py` — planner, agente coder (tool loop), fixer, reviewer
- `app/llm.py` — wrapper LiteLLM com retry/fallback e roteamento por estágio
- `app/tools/sandbox.py` — tools do agente (shell, read, write) confinadas ao diretório do job

## Rodando na nuvem

O compose funciona igual em qualquer VPS (EC2, Hetzner, Fly.io):

```bash
git clone <este-repo> && cd ai-autodev
cp .env.example .env  # chaves
docker compose up -d --build
```

Proteja a porta 8000 (firewall/reverse proxy com auth) — a API não tem autenticação própria.

## Segurança

- Tools de arquivo são presas ao diretório do job (path traversal bloqueado)
- O container isola o shell do host; para isolamento total, rode jobs em containers ephemera (ex.: firejail/gVisor) ou uma VM dedicada
- **Não aponte para produção**: o agente roda `git push` e comandos shell arbitrários dentro do workspace

## OpenRouter gratuito

Configure `OPENROUTER_API_KEY` no `.env` (ignorado pelo Git).
`openrouter.enabled: true` adiciona o OpenRouter como terceiro recurso quando
Codex e opencode atingirem limites. O backend usa exclusivamente `openrouter/free`
e bloqueia outros modelos. Planejamento/revisao usam JSON; codigo/correcao usam
as ferramentas locais do AutoDev. Para selecionar diretamente em uma etapa,
defina `cli.<etapa>_backend: openrouter` (planner, reviewer, coder ou fixer).
Os limites e a disponibilidade do plano gratuito continuam sendo aplicados.
Reinicie o servidor para carregar a integracao e a chave.

## Google AI Studio para tarefas simples

`GEMINI_API_KEY` fica no `.env`. Somente tarefas classificadas exatamente como
`easy` pelo planner usam o Gemini 2.5 Flash-Lite. Tarefas complexas continuam no
Codex. Se o Google recusar a chave ou atingir quota, a tarefa volta para
opencode/Codex (e o OpenRouter gratuito continua como alternativa).
O Flash-Lite oferece free tier, mas a cobranca depende do projeto Google:
mantenha o projeto sem billing para usar somente a quota gratuita.
Reinicie o servidor para carregar essa configuracao.

## Desenvolvimento continuo nativo

`continuous.enabled` ativa o controlador do proprio AutoDev. Ele acompanha o job
atual e inicia o proximo ciclo imediatamente apos concluir, com ate tres tarefas
implementaveis do TODO. Nao depende do Codex aberto nem de agendamentos externos.
Estado persistente: `data/continuous.json`; logs: `data/continuous.log`.
O controlador inicia junto do servidor e usa lock para evitar instancias duplicadas.
Em falha, pausa com status `blocked` preservando o workspace; nao repete jobs
automaticamente nem sobrescreve codigo. Sem trabalho implementavel, fica `complete`.
Depois de resolver um bloqueio, ajuste o estado para `working` com o job retomado.
Consulta: `GET /continuous` (apos reiniciar o servidor). Desative com
`continuous.enabled: false` sem reiniciar; o controlador rele o arquivo.

## Perfis de modelos

O planner classifica tarefas como easy, medium ou hard. `routing.profiles` define
uma lista de alternativas por tarefa/etapa. Tarefas desconhecidas usam hard.
Easy: MiMo Flash/Qwen Flash e Codex Luna low. Medium: Codex Sol medium/Qwen Plus.
Hard e fixer: Codex 6.1 Sol high/DeepSeek Pro. Planner: Luna medium/Qwen Flash.
Revisao: 6.1 Sol medium/Qwen Plus. GO usa esforco padrao porque variantes por modelo
nao foram confirmadas; Codex recebe model_reasoning_effort explicitamente.
Quota esgotada suspende chamadas ao provedor por 30 minutos no processo, evitando
tentativas repetidas por tarefa. OpenRouter continua exclusivamente gratuito como
ultima alternativa. Modelos novos dependem da disponibilidade da conta e do CLI;
falhas de modelo usam a proxima alternativa. Testes/revisao continuam obrigatorios.

## Claude (assinatura) via Claude Code CLI

O backend `claude` roda `claude -p` com a assinatura do Claude, sem API paga:
`ANTHROPIC_API_KEY` e removida do ambiente do processo. Autenticacao unica:

```
claude setup-token
```

Coloque o token gerado em `CLAUDE_CODE_OAUTH_TOKEN` no `.env` e reinicie o servidor.
Instale o CLI nativo (`irm https://claude.ai/install.ps1 | iex`). O executavel vem do PATH,
de `~/.local/bin/claude.exe`, de `claude.exe` no config ou da copia do app desktop.
Sem login, o candidato falha com aviso e a rota segue para a proxima alternativa.

Escalonamento de custo em `routing.profiles`: Haiku para easy/planner, Sonnet para
medium/hard/reviewer/fixer; Opus so como ultimo recurso em hard e no fixer a partir da
3a tentativa (`min_attempt: 3`). Resposta vazia ou JSON invalido no planner/reviewer
passa para o proximo candidato em vez de derrubar o job.

`read_file` pagina arquivos maiores que `max_output_chars` (parametro `offset`) e
`write_file` recusa sobrescrever arquivo lido so parcialmente, ou encolher em mais de 30%
um arquivo grande. Isso evita truncar arquivos como o TODO.md.

## Notificacoes no celular/PC (ntfy)

`NTFY_TOPIC` no `.env` ativa avisos push: parado (`blocked`, prioridade alta), aguardando
quota, retomado, sem trabalho (`complete`) e cada ciclo publicado. Para receber, instale o app
**ntfy** (Android/iOS) ou abra `https://ntfy.sh/app` no PC e assine o topico. O nome do topico
funciona como senha: quem souber le as mensagens. `NTFY_URL`/`NTFY_TOKEN` para servidor proprio.

## Container (local ou VM na nuvem)

A imagem traz Codex, opencode, Claude Code, Go e Flutter. O compose sobe Postgres e Redis
para a suite do LMI e reinicia tudo sozinho (`restart: unless-stopped`).

```
docker compose up -d --build
```

Uma unica instancia pode rodar o loop continuo por repositorio. Pare a instancia do Windows
antes de subir o container, porque as duas fariam push na main. Para subir so a API, use
`AUTODEV_CONTINUOUS: "0"`. `AUTODEV_TEST_COMMAND` define a suite no Linux, ja que o LMI so
tem `test.cmd`.

Credenciais (uma vez; ficam em volumes):

| Provedor | Como |
|---|---|
| Claude | `CLAUDE_CODE_OAUTH_TOKEN` no `.env` |
| GitHub (push) | `GITHUB_TOKEN` no `.env` (fine-grained, Contents: read/write no repo) |
| Codex | `docker compose exec -it autodev codex login --device-auth` |
| opencode | `docker compose exec -it autodev opencode auth login` |
| OpenRouter/Gemini | chaves no `.env` |

Na VM (ex.: Hetzner CPX31, 4 vCPU/8 GB), instale Docker, clone este repo, copie `.env` e rode
o mesmo comando. Nao exponha a porta 8000: ela so escuta em 127.0.0.1. Acesse por
`ssh -L 8000:localhost:8000 vm` ou Tailscale. Logs: `docker compose logs -f autodev`;
controlador em `data/continuous.log` (volume `autodev-data`).
