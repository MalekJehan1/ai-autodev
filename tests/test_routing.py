import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import agents, routing
from app.llm import CONFIG
from app.cli_backend import RateLimitError, extract_json

assert routing.difficulty({'difficulty':'easy'})=='easy'
assert routing.difficulty({'difficulty':'medium'})=='medium'
assert routing.difficulty({})=='hard'
assert routing.routes(CONFIG,'coder','easy')[0]['model']=='opencode-go/mimo-v2.6-flash'
assert [c['model'] for c in routing.routes(CONFIG,'planner_confirm')]==['sonnet','gpt-6.1-sol','opus']
with patch.object(agents,'opencode_run',side_effect=RateLimitError('quota')), patch.object(agents,'codex_exec',return_value='OK') as codex, patch.object(agents,'claude_exec') as claude:
    assert agents._cli_call('coder','.', 'test', level='easy')=='OK'
    assert codex.call_args.kwargs['model']=='gpt-6-luna'
    assert codex.call_args.kwargs['effort']=='low'
    claude.assert_not_called()
assert not routing.available('opencode')
with patch.object(agents,'opencode_run') as go, patch.object(agents,'codex_exec',return_value='OK') as codex:
    assert agents._cli_call('coder','.', 'test', level='hard')=='OK'
    go.assert_not_called()
    assert codex.call_args.kwargs['effort']=='medium'
routing.COOLDOWNS.clear()

# Planner: Sonnet primeiro (uma chamada por ciclo, define todo o resto).
with patch.object(agents,'codex_exec',side_effect=RateLimitError('quota')), patch.object(agents,'claude_exec',return_value='{"tasks": []}') as claude:
    assert agents._cli_call('planner','.', 'x', parse=extract_json)=={'tasks': []}
    assert claude.call_args.kwargs['model']=='sonnet'
routing.COOLDOWNS.clear()

# JSON invalido/vazio passa para o proximo candidato em vez de derrubar o job.
with patch.object(agents,'codex_exec',return_value=''), patch.object(agents,'claude_exec',return_value='{"approved": true}') as claude:
    assert agents._cli_call('reviewer','.', 'x', parse=extract_json)=={'approved': True}
    assert claude.call_args.kwargs['model']=='sonnet'
try:
    extract_json(None)
    raise AssertionError('extract_json(None) deveria falhar com ValueError')
except ValueError:
    pass

# Opus so entra no fixer a partir da 3a tentativa.
def models_tried(attempt):
    tried=[]
    def fail(*a,**k):
        tried.append(k['model']); raise RuntimeError('x')
    with patch.object(agents,'codex_exec',side_effect=fail), patch.object(agents,'opencode_run',side_effect=fail), patch.object(agents,'claude_exec',side_effect=fail), patch.dict(CONFIG['openrouter'],{'enabled':False}):
        try: agents._cli_call('fixer','.', 'x', attempt=attempt)
        except RuntimeError: pass
    return tried
assert 'opus' not in models_tried(1)
assert models_tried(2)[:2]==['gpt-6.1-sol','opus']
assert [c['model'] for c in routing.routes(CONFIG,'coder','hard')][:2]==['gpt-6.1-sol','opus']
# Quota do Codex: sem geracao anterior (gpt-6-sol) e sem esforco high/xhigh no Codex.
profiles=routing.live(CONFIG)['routing']['profiles'].values()
assert not any(c['backend']=='codex' and (c['model']=='gpt-6-sol' or c.get('effort') in ('high','xhigh','max')) for p in profiles for c in p)
assert routing.routes(CONFIG,'planner')[0]['model']=='sonnet'
routing.COOLDOWNS.clear()
print('PASS: classification, economical models, claude fallback, opus escalation, invalid JSON fallback')

# A segunda opiniao sobre "nada a fazer" so pode apontar itens existentes do TODO.
prompts=[]
with patch.object(agents,'_cli_call',side_effect=lambda stage,wd,prompt,**k: prompts.append((stage,prompt)) or {'tasks':[]}):
    agents.plan('instr','tree',stage='planner'); agents.plan('instr','tree',stage='planner_confirm')
assert 'SEGUNDA OPINIAO' not in prompts[0][1]
assert prompts[1][0]=='planner_confirm' and 'SEGUNDA OPINIAO' in prompts[1][1] and 'tasks: []' in prompts[1][1]
print('PASS: planner_confirm only revives existing TODO items')

# Toda chamada de codigo/correcao leva a regra de infraestrutura compartilhada.
from app.rules import SHARED_INFRA_RULE
from app.tools.sandbox import Sandbox
sent=[]
with patch.object(agents,'_cli_call',side_effect=lambda stage,wd,prompt,**k: sent.append(prompt) or 'ok'):
    agents.code_task({'id':1,'title':'t','detail':'d'}, Sandbox('.'), 'ctx')
    agents.fix_failures('falhou', Sandbox('.'), 1)
assert all(SHARED_INFRA_RULE in p and 'down -v' in p for p in sent) and len(sent)==2
print('PASS: coder and fixer prompts forbid wiping shared Docker volumes and databases')
