import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import agents, cli_backend as cli, proc, routing
from app.cli_backend import RateLimitError
from app.tools.sandbox import Sandbox

ROUTES = {'routing': {'profiles': {'reviewer': [{'backend': 'codex', 'model': 'm1'}, {'backend': 'claude', 'model': 'm2'},
                                               {'backend': 'antigravity', 'model': 'm3'}]}}}
def answers(**k): return [patch.object(agents, n, side_effect=v if isinstance(v, Exception) else [v]) for n, v in k.items()]
with patch.object(agents, 'live', lambda c: ROUTES), patch.dict(agents.CONFIG, {'openrouter': {'enabled': False}}):
    a, b, c = answers(codex_exec='codex', claude_exec='claude', agy_exec='agy')
    with a, b, c:
        used = set()
        assert agents._cli_call('reviewer', '.', 'x', avoid={'codex'}, used=used) == 'claude' and used == {'claude'}
        assert agents._cli_call('reviewer', '.', 'x', avoid={'codex', 'claude'}) == 'agy'
        assert agents._cli_call('reviewer', '.', 'x', avoid={'codex', 'claude', 'antigravity'}) == 'codex'
    # One provider without quota and another broken: worth waiting, not a dead end.
    a, b, c = answers(codex_exec=RateLimitError('quota'), claude_exec=RuntimeError('x'), agy_exec=RuntimeError('y'))
    with a, b, c:
        try: agents._cli_call('reviewer', '.', 'x'); raise SystemExit('deveria falhar')
        except RateLimitError: pass
routing.COOLDOWNS.clear()

week = {'profiles': {'easy': 1, 'hard': 2}, 'temporary': {'until': '2027-01-03', 'profiles': {'easy': 9}}}
assert routing.in_force(week, '2027-01-03')['profiles'] == {'easy': 9, 'hard': 2}
assert routing.in_force(week, '2027-01-04')['profiles'] == {'easy': 1, 'hard': 2}

stages = []
with patch.object(agents, '_cli_call', side_effect=lambda stage, *a, **k: stages.append(stage) or {'approved': True}):
    agents.review('d', 'i', easy=True)  # no light profile configured: the normal one
    with patch.object(agents, 'live', lambda c: {'routing': {'profiles': {'reviewer_easy': [{}]}}}):
        agents.review('d', 'i', easy=True); agents.review('d', 'i')
assert stages == ['reviewer', 'reviewer_easy', 'reviewer']

with patch.dict(os.environ, {'NTFY_TOPIC': 's', 'CLAUDE_CODE_OAUTH_TOKEN': 't', 'ANTHROPIC_API_KEY': 'k'}):
    env = cli.agent_env('codex')
    assert not {'NTFY_TOPIC', 'CLAUDE_CODE_OAUTH_TOKEN', 'ANTHROPIC_API_KEY'} & set(env) and 'bloqueado' in env['GH_TOKEN']
    assert cli.agent_env('claude')['CLAUDE_CODE_OAUTH_TOKEN'] == 't'

done = lambda out, code=0: subprocess.CompletedProcess([], code, out, '')
with tempfile.TemporaryDirectory() as d, patch.object(cli, '_agy_exe', return_value='agy'):
    (Path(d) / '.git').mkdir()
    def fake(argv, **k):
        file = next((Path(d) / '.git').glob('autodev-*.md'))
        assert file.read_text(encoding='utf-8') == 'instrução' and str(file) in argv[2]
        return done('aviso\n{"status":"SUCCESS","response":"oi\\n"}')
    with patch.object(proc, 'run', fake): assert cli.agy_exec(d, 'instrução', 'm') == 'oi'
    assert not list((Path(d) / '.git').iterdir())
    for out, kind in (('{"status":"ERROR","error":"quota"}', RateLimitError), ('lixo', RuntimeError)):
        with patch.object(proc, 'run', lambda *a, **k: done(out)):
            try: cli.agy_exec(d, 'x'); raise SystemExit('deveria falhar')
            except RuntimeError as e: assert type(e) is kind

    # A process left open by the command neither blocks us nor survives a timeout.
    leave = f'import subprocess,sys; subprocess.Popen([sys.executable,"-c","import time; time.sleep(6)"]); print("fim")'
    t = time.time(); r = proc.run([sys.executable, '-c', leave], cwd=d); assert 'fim' in r.stdout and time.time() - t < 5
    t = time.time()
    try: proc.run('ping -n 30 127.0.0.1' if os.name == 'nt' else 'sleep 30', shell=True, timeout=1); raise SystemExit('sem timeout')
    except subprocess.TimeoutExpired: assert time.time() - t < 10
    # The end of a long output (where the failures are) is what survives the cut.
    out = Sandbox(d).run(f'"{sys.executable}" -c "print(\'x\'*90000); print(\'FALHA AQUI\')"')
    assert 'FALHA AQUI' in out and 'cortados' in out and len(out) < 21000
    time.sleep(5)  # lets the leftover process release the folder
print('PASS: reviewer from another company, quota vs failure, clean env, antigravity, process cleanup')
