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

O resultado fica em `workspace/<job_id>/` com commit no branch `ai/<job_id>` (e PR se `git.create_pr: true` + `GITHUB_TOKEN`).

## Configuração (config.yaml)

| Campo | Descrição |
|---|---|
| `models.planner/coder/reviewer/tester` | modelo de cada estágio — use modelos fortes no coder, baratos no tester |
| `limits.max_agent_iterations` | passos máximos do agente por tarefa |
| `limits.max_fix_attempts` | ciclos teste→correção antes de falhar |
| `pipeline.test_command` | força o comando de teste (vazio = o planner descobre) |
| `git.create_pr` | cria PR via `gh` ao final |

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
