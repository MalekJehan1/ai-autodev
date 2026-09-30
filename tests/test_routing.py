import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import agents, routing
from app.llm import CONFIG
from app.cli_backend import RateLimitError

assert routing.difficulty({'difficulty':'easy'})=='easy'
assert routing.difficulty({'difficulty':'medium'})=='medium'
assert routing.difficulty({})=='hard'
assert routing.routes(CONFIG,'coder','easy')[0]['model']=='opencode-go/mimo-v2.6-flash'
with patch.object(agents,'opencode_run',side_effect=RateLimitError('quota')), patch.object(agents,'codex_exec',return_value='OK') as codex:
    assert agents._cli_call('coder','.', 'test', level='easy')=='OK'
    assert codex.call_args.kwargs['model']=='gpt-6-luna'
    assert codex.call_args.kwargs['effort']=='low'
assert not routing.available('opencode')
with patch.object(agents,'opencode_run') as go, patch.object(agents,'codex_exec',return_value='OK') as codex:
    assert agents._cli_call('coder','.', 'test', level='hard')=='OK'
    go.assert_not_called()
    assert codex.call_args.kwargs['effort']=='high'
routing.COOLDOWNS.clear()
print('PASS: classification, economical models, effort, quota fallback and cooldown')
