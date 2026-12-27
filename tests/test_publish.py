"""Real git repositories, fake agents: branch protection, updating before push, conflicts, resume."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import agents, config, orchestrator as o
from app.llm import CONFIG

def g(cwd, *a):
    return subprocess.run(['git', *a], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()

assert config.merge({'a': {'b': 1, 'c': [1]}}, {'a': {'c': [2]}}) == {'a': {'b': 1, 'c': [2]}}
assert o.commit_message('feat(ui): botão\n\n- x', '', {'commit_types': ['feat', 'fix']}, 7) == 'feat: botão (#7)\n\n- x'
assert o.commit_message('Melhora tudo', '', {'commit_types': ['feat']}) == 'feat: Melhora tudo'
assert o.commit_message('docs: a', '', {'commit_types': ['feat', 'chore']}) == 'chore: a'
assert o.commit_message('docs(x): a', '', {}) == 'docs(x): a'

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    tmp = Path(tmp)
    remote, mate = tmp / 'r.git', tmp / 'mate'
    g(tmp, 'init', '-q', '--bare', '-b', 'main', str(remote)); g(tmp, 'clone', '-q', str(remote), str(mate))
    for k, v in (('user.name', 'm'), ('user.email', 'm@m'), ('core.autocrlf', 'false')): g(mate, 'config', k, v)
    (mate / 'a.txt').write_text('um\n'); g(mate, 'add', '-A'); g(mate, 'commit', '-qm', 'i')
    g(mate, 'push', '-q', 'origin', 'HEAD:main'); g(mate, 'switch', '-qc', 'dev'); g(mate, 'push', '-q', 'origin', 'dev')
    main = g(remote, 'rev-parse', 'main')
    url = remote.as_uri()

    def teammate(name, text):
        g(mate, 'pull', '-q', '--rebase', 'origin', 'dev')
        (mate / name).write_text(text); g(mate, 'add', '-A'); g(mate, 'commit', '-qm', name); g(mate, 'push', '-q', 'origin', 'dev')

    project = {'git': {'base_branch': 'dev', 'protected_branches': ['main'], 'direct_push': True,
                       'commit_types': ['feat'], 'user_name': 'A', 'user_email': 'a@a'},
               'pipeline': {'test_command': 'git --version', 'setup_command': '', 'check_baseline': True},
               'limits': {'max_fix_attempts': 2}}
    suites, reviews = [], []

    def run(job_id, code, resume=False, review=None, suite=None, resolve=None, rejected='', fixes=1, **git_over):
        cfg = {**project, 'limits': {'max_fix_attempts': 2, 'max_review_fixes': fixes}, 'git': {**project['git'], **git_over}}
        with patch.dict(CONFIG, {'projects': {url: cfg}}):
            job = o.Job(job_id, url, f'[[issue:7]] faz', str(tmp / 'ws'), lambda l: None)
        def coder(task, sandbox, ctx):
            code(Path(sandbox.workdir)); sandbox.used.add('claude'); return 'ok'
        def rev(diff, ctx, **k):
            reviews.append((diff, set(k['avoid']))); return {'approved': True, 'commit_message': 'feat(x): coisa', 'summary': 's'}
        with patch.object(agents, 'plan', return_value={'tasks': [{'id': 1, 'title': 't'}]}), \
             patch.object(agents, 'code_task', coder), patch.object(agents, 'review', review or rev), \
             patch.object(agents, 'run_tests', suite or (lambda *a: (suites.append(1), (True, ''))[1])), \
             patch.object(agents, 'fix_failures', lambda *a: ''), \
             patch.object(agents, 'resolve_conflicts', resolve or (lambda *a: '')):
            (o.resume_pipeline(job, 'x', rejected) if resume else o.run_pipeline(job))
        return job

    # New file reaches the reviewer with content; the reviewer avoids who coded; lands on dev only.
    job = run('j1', lambda d: (d / 'novo.txt').write_text('conteudo\n'))
    assert '+conteudo' in reviews[-1][0] and reviews[-1][1] == {'claude'}
    assert g(remote, 'rev-parse', 'dev') == job.result['commit'] and g(remote, 'rev-parse', 'main') == main
    assert g(remote, 'log', '-1', '--format=%s', 'dev') == 'feat: coisa (#7)'
    assert len(suites) == 2  # baseline + after coding; nothing changed in review, no third run
    # An agent's own `git push` cannot reach the remote.
    assert subprocess.run(['git', 'push', 'origin', 'HEAD:main'], cwd=job.dir, capture_output=True).returncode

    # Protected branch: refuses before spending any model call.
    try: run('j2', lambda d: 1 / 0, base_branch='main'); raise SystemExit('deveria recusar')
    except RuntimeError as e: assert 'branch protegida' in str(e)

    # Someone pushed meanwhile: rebases, tests again, keeps both.
    suites.clear()
    run('j3', lambda d: ((d / 'b.txt').write_text('b\n'), teammate('c.txt', 'c\n')))
    assert {'b.txt', 'c.txt', 'novo.txt'} <= set(g(remote, 'ls-tree', '--name-only', 'dev').split()) and len(suites) == 3

    # Conflict: resolved by an agent and reviewed again.
    n = len(reviews)
    run('j4', lambda d: ((d / 'a.txt').write_text('nosso\n'), teammate('a.txt', 'deles\n')),
        resolve=lambda files, sb, ctx: Path(sb.workdir, files[0]).write_text('deles e nosso\n'))
    assert g(remote, 'show', 'dev:a.txt') == 'deles e nosso' and len(reviews) == n + 2
    # Left unresolved: nothing is pushed.
    before = None
    def clash(d):
        global before
        (d / 'a.txt').write_text('x\n'); teammate('a.txt', 'y\n'); before = g(remote, 'rev-parse', 'dev')
    try: run('j5', clash); raise SystemExit('deveria falhar')
    except RuntimeError as e: assert 'conflito nao resolvido' in str(e)
    assert g(remote, 'rev-parse', 'dev') == before
    # Resuming it publishes the commit that had been left behind.
    job = run('j5', None, resume=True, resolve=lambda f, sb, c: Path(sb.workdir, f[0]).write_text('xy\n'))
    assert g(remote, 'show', 'dev:a.txt') == 'xy' and job.result['commit'] and job.sandbox.used == {'claude'}

    # Accents saved as ANSI are caught even though the suite is green.
    try: run('j7', lambda d: (d / 'fala.json').write_bytes('"olá"'.encode('cp1252'))); raise SystemExit('deveria falhar')
    except RuntimeError as e: assert 'testes nao passaram' in str(e)

    # The review may refuse more than once; when it still refuses, resuming starts from what it said.
    todo = []
    def picky(times):
        left = [times]
        def review(diff, ctx, **k):
            left[0] -= 1
            return {'approved': left[0] < 0, 'issues': ['torto'], 'fix_instruction': 'arrume', 'commit_message': 'feat: y'}
        return review
    step = lambda d: (todo.append(1), (d / 'r.txt').write_text(str(len(todo)) + chr(10)))
    run('j8', step, review=picky(2), fixes=2); assert len(todo) == 3
    before = g(remote, 'rev-parse', 'dev')
    try: run('j9', step, review=picky(9), fixes=2); raise SystemExit('deveria falhar')
    except RuntimeError as e: assert str(e).startswith(o.REJECTED) and g(remote, 'rev-parse', 'dev') == before
    n = len(todo); run('j9', step, resume=True, rejected="['torto']")
    assert len(todo) == n + 1 and g(remote, 'rev-parse', 'dev') != before

    # Broken branch: stops before planning.
    try: run('j6', lambda d: 1 / 0, suite=lambda *a: (False, 'vermelho')); raise SystemExit('deveria falhar')
    except RuntimeError as e: assert 'base quebrada' in str(e)
print('PASS: protected main, dev target, rebase and retest, conflicts, resume, broken base')
