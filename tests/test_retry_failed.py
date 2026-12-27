import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from app import agents, orchestrator as o

FULL, SHORT = 'npm test && npm run build', 'npx vitest run {files} && npm run build'
A, B = 'src/a.test.ts', 'tools/b.test.ts'
RED = '\x1b[41m\x1b[1m FAIL \x1b[22m\x1b[49m '


def output(files, total, extra=''):
    return ('exit_code=1\n' + ''.join(f'{RED}{f}\x1b[2m > \x1b[22mfaz algo\n' for f in files)
            + f'\x1b[2m Test Files \x1b[22m \x1b[1m\x1b[31m{total} failed\x1b[39m\x1b[22m | 9 passed (11)\n{extra}')


with tempfile.TemporaryDirectory() as d:
    for f in (A, B):
        (Path(d) / f).parent.mkdir(exist_ok=True); (Path(d) / f).write_text('')

    def baseline(first, second=(True, ''), short=SHORT):
        """Commands the baseline check runs."""
        ran, answers = [], [(False, first), second]
        job = SimpleNamespace(dir=d, log=lambda l: None, sandbox=None, cfg={
            'pipeline': {'check_baseline': True, 'retry_command': short}, 'limits': {'shell_timeout': 1}})
        with patch.object(agents, 'run_tests', lambda cmd, *a: (ran.append(cmd), answers.pop(0))[1]), \
             patch.object(o, 'broken_text', lambda job: []):
            try: o.check_baseline(job, FULL)
            except RuntimeError as e: assert o.BROKEN_BASE in str(e); ran.append('quebrada')
        return ran

    # The same file listed twice counts once; the build that the failure skipped still runs.
    assert baseline(output([A, B, A], 2)) == [FULL, f'npx vitest run {A} {B} && npm run build']
    assert baseline(output([A], 1), (False, 'vermelho'))[-1] == 'quebrada'
    # In doubt, everything again: cut output, error outside a test, unknown file, build failure, not configured.
    for out in (output([A], 2), output([A], 1, '     Errors  1 error\n'), output(['src/x.test.ts'], 1),
                output(['src/$(calc).test.ts'], 1), output(['../a.test.ts'], 1), 'exit_code=1\nerror TS2304'):
        assert baseline(out) == [FULL, FULL], out
    assert baseline(output([A], 1), short=None) == [FULL, FULL]
print('PASS: retry runs only the failed files, or everything when in doubt')
