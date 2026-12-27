<h1 align="center">🤖 ai-autodev</h1>

<p align="center">
  <b>Orquestrador autônomo de desenvolvimento com IA.</b><br/>
  Você envia um repositório e uma instrução, e ele planeja, codifica, testa, corrige, revisa e faz o commit sozinho.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/LiteLLM-multi--provider-6E56CF" alt="LiteLLM" />
  <img src="https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white" alt="Docker" />
  <img src="https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white" alt="SQLite" />
</p>

---

## ⚙️ Como funciona

```mermaid
flowchart LR
    A[📥 Job<br/>repo + instrução] --> B[🧭 Planejar<br/>divide em tarefas<br/>e classifica a dificuldade]
    B --> C[💻 Codificar<br/>agente com tools<br/>shell · ler · escrever]
    C --> D[🧪 Testar]
    D -- falhou --> E[🔧 Corrigir]
    E --> D
    D -- passou --> F[🔍 Revisar<br/>o diff completo]
    F --> G[🚀 Commit + push<br/>ou Pull Request]
```

1. **Planejar**: o planner lê o repositório, divide a instrução em tarefas e classifica cada uma como `easy`, `medium` ou `hard`.
2. **Codificar**: um agente com ferramentas (shell, leitura e escrita de arquivos) implementa cada tarefa dentro de uma sandbox.
3. **Testar e corrigir**: roda a suíte de testes. Se falhar, o fixer tenta corrigir, até um limite de tentativas.
4. **Revisar**: um modelo revisor analisa o diff completo antes de aprovar.
5. **Publicar**: faz o commit e o push direto na branch, ou abre um PR. Nada é publicado sem testes e revisão aprovados.

## ✨ Destaques

- 🔀 **Roteamento por dificuldade**: tarefas fáceis vão para modelos rápidos e baratos, e as difíceis para os mais fortes. Cada etapa tem uma lista de alternativas.
- 🛟 **Fallback automático**: se um provedor esgota a quota, recusa a chave ou devolve resposta inválida, o job segue para o próximo candidato. O provedor sem quota fica suspenso por 30 minutos.
- 💸 **Custo baixo**: dá para usar assinaturas já pagas (Codex, opencode, Claude Code) em vez de API por token, e como última opção o OpenRouter gratuito e o free tier do Gemini.
- 🔁 **Modo contínuo**: um controlador próprio segue o `TODO.md` do projeto e emenda um ciclo de desenvolvimento no outro. Em caso de falha ele para e preserva o workspace.
- 📱 **Notificações push** via [ntfy](https://ntfy.sh): job bloqueado, aguardando quota, retomado ou concluído.
- 🔒 **Sandbox**: as ferramentas de arquivo ficam presas ao diretório do job, e ler ou escrever fora dele é bloqueado. Há também proteção contra truncar arquivos grandes.
- 🐳 **Pronto para nuvem**: o Docker Compose sobe tudo e reinicia sozinho, em qualquer VPS.

## 🧠 Provedores suportados

| Backend | Uso |
|---|---|
| **Codex CLI** | Tarefas difíceis e correções (plano OpenAI) |
| **opencode** | Tarefas fáceis, planejamento e revisão |
| **Claude Code CLI** | Haiku → Sonnet → Opus em escalonamento de custo, usando a assinatura em vez da API |
| **Google AI Studio** | Gemini 2.5 Flash-Lite para tarefas `easy`, no free tier |
| **OpenRouter** | Somente o roteador gratuito, como último recurso |
| **LiteLLM** (`backend: api`) | Qualquer provedor por chave de API: OpenAI, Anthropic, Gemini, Groq, Ollama… |

## 🚀 Começando

### Com Docker (recomendado)

```bash
git clone https://github.com/MalekJehan1/ai-autodev.git
cd ai-autodev
cp .env.example .env              # preencha as chaves dos provedores que for usar
cp config.example.yaml config.yaml # ajuste modelos, limites, git e repositório alvo
docker compose up -d --build
```

A imagem já traz Codex, opencode, Claude Code, Go e Flutter. O compose também sobe PostgreSQL e Redis para as suítes de teste que precisarem deles.

### Sem Docker

```bash
pip install -r requirements.txt
cp config.example.yaml config.yaml
uvicorn app.main:app --port 8000
```

### Credenciais

| Provedor | Como configurar |
|---|---|
| Claude Code | `claude setup-token` → `CLAUDE_CODE_OAUTH_TOKEN` no `.env` |
| GitHub (push) | `GITHUB_TOKEN` no `.env` (fine-grained, *Contents: read/write*) |
| Codex | `docker compose exec -it autodev codex login --device-auth` |
| opencode | `docker compose exec -it autodev opencode auth login` |
| OpenRouter / Gemini | `OPENROUTER_API_KEY` / `GEMINI_API_KEY` no `.env` |
| ntfy | `NTFY_TOPIC` (e, opcionalmente, `NTFY_URL` e `NTFY_TOKEN`) |

## 📡 API

| Método | Rota | Descrição |
|---|---|---|
| `GET` | `/health` | Status do servidor |
| `POST` | `/jobs` | Envia um job (`repo` + `instruction`) |
| `GET` | `/jobs` | Lista os jobs |
| `GET` | `/jobs/{id}/logs?since=N` | Logs completos ou incrementais |
| `POST` | `/jobs/{id}/cancel` | Cancela um job |
| `POST` | `/jobs/{id}/resume` | Retoma um job parado |
| `POST` | `/jobs/{id}/retry` | Tenta de novo um job que falhou |
| `GET` | `/continuous` | Estado do modo contínuo |

Exemplo:

```bash
curl -X POST http://localhost:8000/jobs -H "Content-Type: application/json" -d '{
  "repo": "https://github.com/voce/projeto.git",
  "instruction": "Adicionar autenticação JWT na API, com testes de login, refresh e rotas protegidas"
}'
```

O resultado de cada job fica em `workspace/<job_id>/`.

## 🔧 Configuração (`config.yaml`)

O `config.yaml` é local e não vai para o Git. Copie de `config.example.yaml`; sem ele, o app usa o exemplo.

| Campo | Descrição |
|---|---|
| `backend` | `cli` (Codex, opencode e Claude por assinatura) ou `api` (LiteLLM com chaves) |
| `routing.profiles` | Alternativas de modelo por etapa e dificuldade (`easy` / `medium` / `hard`) |
| `limits.max_agent_iterations` | Passos máximos do agente por tarefa |
| `limits.max_fix_attempts` | Ciclos de teste → correção antes de o job falhar |
| `pipeline.test_command` | Comando de teste fixo (vazio = o planner descobre) |
| `git.direct_push` / `git.create_pr` | Push direto na branch base ou abertura de PR via `gh` |
| `git.base_branch` | Branch de destino (vazio = branch padrão do clone) |
| `continuous.*` | Modo contínuo: repositório, instrução, retenção de workspaces, espera de quota |
| `openrouter.enabled` / `google_ai_studio.enabled` | Liga os provedores gratuitos |

Reinicie o servidor depois de alterar o `config.yaml`. O modo contínuo é exceção: ele relê `continuous.enabled` sozinho.

## 🤖 Issues do GitHub como fila

Com `continuous.source: issues`, o AutoDev pega uma issue por vez, a que tiver a etiqueta `auto`:

```
escolher issue -> marcar como sua -> testar a branch -> planejar -> programar -> testar/corrigir
   -> revisar (outra empresa) -> atualizar com a branch -> testar -> enviar -> comentar -> proxima
```

- **Escolha:** pula issue de outra pessoa, com etiqueta de `skip_labels` ou com "Depende de: #n" ainda aberta
  (dependencia com `done_label` conta como pronta). `first_labels` passam na frente; depois, a de menor numero.
- **Entrega:** comenta o que mudou e o que conferir, troca `auto` por `done_label` e deixa a issue aberta.
- **Nao conseguiu:** comenta o motivo, poe `auto-travada` e segue para a proxima. Tire a etiqueta e ele continua do trabalho guardado,
  comecando pelo que a revisao recusou e lendo os comentarios novos.
- **Tres falhas seguidas:** pausa de 6 horas, porque o problema deve ser geral.
- **Quota esgotada:** espera e continua do ponto em que parou, quantas vezes precisar.
- **Branch ja quebrada:** devolve a issue e espera alguem consertar, em vez de mexer no que nao e dela.
- **Confianca:** so entram na instrucao comentarios de dono, membro ou colaborador. So quem pode etiquetar escolhe o trabalho.

```
.venv\Scripts\python autodev.py            # estado
.venv\Scripts\python autodev.py painel     # pagina em http://localhost:8000: tarefa atual, etapa, fila e prints
.venv\Scripts\python autodev.py pausar     # o job atual termina e nada novo comeca
.venv\Scripts\python autodev.py continuar
.venv\Scripts\python autodev.py log        # acompanha o job atual
.venv\Scripts\python autodev.py proxima    # qual issue seria a proxima
.venv\Scripts\python autodev.py reiniciar  # espera o job atual e sobe com codigo/config novos
```

Precisa do `gh` com login feito. As etiquetas sao criadas sozinhas.

### Configuracao por maquina e por projeto

`config.local.yaml` (ignorado pelo git) vale por cima do `config.yaml`. Em `projects.<url do repo>` ficam `git`,
`pipeline`, `limits` e `rules` de cada projeto:

```yaml
continuous:
  enabled: true
  source: issues
  repo: https://github.com/voce/projeto.git
  issues: {label: auto, done_label: teste, skip_labels: [sem codigo], first_labels: [bug]}
projects:
  https://github.com/voce/projeto.git:
    git:
      base_branch: dev
      protected_branches: [main]     # recusa trabalhar ou enviar para elas
      commit_types: [feat, fix, chore]
    pipeline:
      setup_command: npm ci
      test_command: npm test && npm run build
      check_baseline: true           # testa a branch antes de mudar
      # Se a base falhar, repete so os arquivos que falharam (vitest) e o que a falha impediu de rodar.
      retry_command: npx --no-install vitest run {files} && npm run build
    rules: |
      - Regras do projeto, enviadas a todos os agentes.
```

Para mudar a ordem dos modelos so por uns dias, use `routing.temporary` com `until: AAAA-MM-DD` e os `profiles` que
mudam. Depois da data, os normais voltam sozinhos.

### Conferencia visual

Com `projects.<repo>.visual`, depois dos testes o AutoDev tira prints do que mudou, um modelo que enxerga julga, outro
corrige, ate `max_rounds` vezes. Defeito grave que sobra trava a issue; ressalva pequena vai no comentario.

- O projeto fornece a ferramenta: `command` recebe `{requests}` (JSON com nome, vista, alvo, hora, clima) e `{out}` (pasta
  onde ela grava os PNG e o `vistas.json`). `paths` diz que arquivos mudam a tela.
- **Fotos de referencia:** imagens anexadas na issue ou em comentario do time, ou guardadas so neste PC em `data/referencias/issue-N/`. Quem planeja e programa tambem as recebe. Sem foto, so se procuram defeitos.
- Perfis: `visual_plan` escolhe os angulos, `visual_review` olha e `visual` corrige.
- `autodev.py prints N` abre os prints da issue N, guardados em `data/visual/`.

### Protecoes

- `git push` simples de um agente falha (`pushurl` bloqueada) e o `gh` dele fica sem login. Isso evita acidente, mas nao
  e isolamento: os agentes rodam com acesso total ao computador. Para isolar, use o container ou uma VM.
- As chaves do `.env` nao chegam aos agentes, so a do proprio provedor.
- Um comando que passa do tempo tem todos os processos filhos encerrados.
- Arquivo de texto fora de UTF-8 conta como teste falho.

### Antigravity

O backend `antigravity` usa o CLI `agy` (PATH, `~/.gemini/bin` ou `antigravity.exe` no config). Modelos: `agy models`.
O container ainda nao traz esse CLI. `cli_args.<backend>` acrescenta argumentos a cada CLI.

## 🏗️ Arquitetura

```
app/
├── main.py               # API FastAPI: jobs, logs, cancelar, retomar
├── queue.py              # Fila de jobs em SQLite + worker em thread
├── orchestrator.py       # Pipeline de 5 fases com loop teste → correção
├── agents.py             # Planner, coder (tool loop), fixer e reviewer
├── routing.py            # Dificuldade → lista de modelos candidatos, com suspensão por quota
├── llm.py                # Wrapper LiteLLM com retry e fallback
├── cli_backend.py        # Execução de Codex, opencode e Claude Code
├── google_backend.py     # Gemini (AI Studio)
├── openrouter_backend.py # OpenRouter gratuito
├── continuous.py         # Controlador do modo contínuo
├── notify.py             # Notificações ntfy
└── tools/sandbox.py      # Ferramentas do agente, presas ao diretório do job
```

## 🧪 Testes

```bash
python tests/run.py   # todos ao mesmo tempo, sem rede e sem gastar quota
```

Cobrem o roteamento e o fallback entre provedores, a sandbox (bloqueio de acesso fora do diretório), o modo contínuo, a retomada de jobs e a codificação de saída.

## 🔐 Segurança

- A API **não tem autenticação**. No compose ela escuta só em `127.0.0.1`; acesse por túnel SSH (`ssh -L 8000:localhost:8000 vm`) ou Tailscale.
- O agente roda comandos shell e faz `git push`. **Não aponte para repositórios de produção** sem proteção de branch.
- Para isolamento total, rode os jobs em containers efêmeros (gVisor, firejail) ou numa VM dedicada.
- Se o push for recusado pela proteção da branch, o job falha e conserva o commit local.

---

<p align="center">Feito por <a href="https://github.com/MalekJehan1">Malek Jehani</a></p>
