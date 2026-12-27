"""The page: job progress from log lines, the queue with reasons, and nothing beyond reading."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import panel
from app.issues import GitHub

assert panel.model_name('claude-opus-5-6') == 'Claude Opus 5.6' and panel.model_name('gpt-6.3-astra') == 'GPT 6.3 Astra'

lines = lambda *ls: [{'line': l, 'ts': 100 + i} for i, l in enumerate(ls)]
start = ['--- BASE: testando', '--- FASE 1: PLANEJAMENTO ---', 'perfil planner: claude/claude-opus-5-6 esforco=medium',
         'plano: 2 tarefas', '  [1] Abrir a porta', '  [2] Pintar', '--- FASE 2: CODANDO tarefa #1: Abrir a porta ---',
         'perfil medium: claude/claude-sonnet-5-6 esforco=medium']
p = panel.progress(lines(*start))
assert panel.STEPS[p['step']] == 'Programar' and p['who'] == 'Claude Sonnet 5.6' and p['since'] == 106
assert [t['state'] for t in p['tasks']] == ['fazendo', 'espera']
p = panel.progress(lines(*start, 'tarefa #1 concluida: ok'))
assert [t['state'] for t in p['tasks']] == ['feita', 'fazendo']
p = panel.progress(lines(*start, '--- FASE 3: TESTES + CORRECAO ---', '$ npm test'))
assert panel.STEPS[p['step']] == 'Testar' and p['command'] and p['who'] is None and p['tasks'][1]['state'] == 'feita'
p = panel.progress(lines(*start, '--- FASE 3: CONFERENCIA VISUAL ---', 'visual: porta torta', '  [9] nao e tarefa'))
assert panel.STEPS[p['step']] == 'Conferir os prints' and p['looks'] == ['porta torta'] and len(p['tasks']) == 2
assert panel.progress([])['step'] == 0
assert panel.issue_of({'instruction': '[[issue:7]] ISSUE #7 do GitHub (a/b): Um: dois\n\nx'}) == (7, 'Um: dois')
assert panel.issue_of({'instruction': 'faça isso'}) == (None, 'faça isso')

class Client:
    calls = 0
    def candidates(self):
        self.calls += 1
        if self.calls == 2: raise RuntimeError('sem rede')
        yield {'number': 3, 'title': 't'}, 'Espera a #2'
client = Client()
want = [{'number': 3, 'title': 't', 'wait': 'Espera a #2'}]
assert panel.github_queue({}, client, 1000)['items'] == want
panel.github_queue({}, client, 1030); assert client.calls == 1
broken = panel.github_queue({}, client, 1100); assert broken['items'] == want and 'sem rede' in broken['error']
assert panel.github_queue({}, client, 1200)['error'] is None

from app.main import app
assert {m for r in panel.router.routes for m in r.methods} <= {'GET', 'HEAD'}
assert {'/', '/painel.json', '/prints'} <= {getattr(r, 'path', None) for r in app.routes}
html = (Path(panel.__file__).parent / 'panel.html').read_text(encoding='utf-8')
assert 'innerHTML' not in html
print('PASS: progress, names, queue cache, read-only routes')
