"""Native AutoDev controller: serial cycles, persistent state, no Codex scheduler."""
import json
from contextlib import closing
import logging
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

BASE = Path(__file__).resolve().parent.parent
STATE = BASE / 'data' / 'continuous.json'
PAUSE = BASE / 'data' / 'pausado'  # created/removed by autodev.py
log = logging.getLogger('continuous')


def api(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    request = urllib.request.Request('http://localhost:8000' + path, data=data,
                                     headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def save(state):
    STATE.parent.mkdir(exist_ok=True)
    temporary = STATE.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(STATE)


def settings():
    from app import config
    return config.load().get('continuous') or {}


def tick(config, state, request=api):
    jobs = request('/jobs')
    if any(j['status'] in ('running', 'queued') for j in jobs):
        state['status'] = 'working'
        state['error'] = None
        return
    job_id = state.get('job_id') or config['anchor_job_id']
    current = next((j for j in jobs if j['id'] == job_id), None)
    if current is None:
        if not any(j['repo'] == config['repo'] for j in jobs):
            # Fresh install (new VM/container): no history for the repo yet, start the first cycle.
            created = request('/jobs', {'repo': config['repo'], 'instruction': config['instruction']})
            state.update(job_id=created['job_id'], status='working', error=None)
            log.info('Primeiro ciclo %s', created['job_id'])
            return
        state.update(status='blocked', error='Job acompanhado nao encontrado')
        return
    state['job_id'] = job_id
    if current['status'] == 'cancelled':
        # A manual cancel skips this cycle; stopping the loop is continuous.enabled: false.
        created = request('/jobs', {'repo': config['repo'], 'instruction': config['instruction']})
        state.update(job_id=created['job_id'], status='working', error=None)
        log.info('Ciclo %s cancelado; novo ciclo %s', job_id, created['job_id'])
        return
    if current['status'] != 'done':
        error = current.get('error') or current['status']
        transient = any(word in error.lower() for word in
                        ('timeout', 'timed out', '429', '503', 'rate limit', 'quota', 'limite de uso',
                         'jsondecodeerror', 'sem objeto json', 'api: limite de iteracoes',
                         'resposta vazia', 'ratelimiterror',
                         # Resuming reruns the fix loop through the next providers (Opus included).
                         'testes nao passaram', 'testes finais falharam', 'revisao nao aprovou'))
        # Server restart or machine reboot: the thread died mid-job, the workspace is intact.
        transient = transient or current['status'] == 'interrupted'
        # Every provider out of quota: wait out the quota window instead of minutes.
        quota = any(word in error.lower() for word in ('ratelimiterror', 'quota', 'rate limit', '429'))
        retries = state.setdefault('retries', {})
        retry = retries.setdefault(job_id, {'count': 0, 'after': 0})
        if transient and current['status'] in ('failed', 'interrupted') and retry['count'] < 3:
            if not retry['after']:
                base = config.get('quota_retry_seconds', 1800) if quota else 60
                retry['after'] = time.time() + base * (2 ** retry['count'])
            state.update(status='retry_wait', error=error)
            if time.time() >= retry['after']:
                lines = request(f'/jobs/{job_id}/logs')
                phases = [entry['line'] for entry in lines if '--- FASE ' in entry['line']]
                # Resume only when coding finished; preserve incomplete coding for diagnosis.
                if phases and any(f'FASE {n}:' in phases[-1] for n in (3, 4, 5)):
                    request(f'/jobs/{job_id}/resume', {})
                    retry.update(count=retry['count'] + 1, after=0)
                    state.update(status='working', error=None)
                    log.info('Retomada automatica %s tentativa %s', job_id, retry['count'])
                    return
                if not phases or any(f'FASE {n}:' in phases[-1] for n in (1, 2)):
                    request(f'/jobs/{job_id}/retry', {})
                    retry.update(count=retry['count'] + 1, after=0)
                    state.update(status='working', error=None)
                    log.info('Retomada de programacao %s tentativa %s', job_id, retry['count'])
                    return
                state.update(status='blocked', error=error)
            return
        state.update(status='blocked', error=current.get('error') or current['status'])
        return
    # Recover a submission after a controller crash before state was persisted.
    newer = [j for j in jobs if j['repo'] == config['repo'] and j['created'] > current['created']]
    if newer:
        state.update(job_id=max(newer, key=lambda j: j['created'])['id'], status='working')
        return
    # A zero-task cycle means the planner found no remaining implementable scope.
    import sqlite3
    with closing(sqlite3.connect(BASE / 'data' / 'jobs.db')) as db:
        row = db.execute('SELECT result FROM jobs WHERE id=?', (job_id,)).fetchone()
    result = json.loads(row[0]) if row and row[0] else {}
    if result.get('no_tasks_planned') is True:
        state.update(status='complete', error=None)
        return
    created = request('/jobs', {'repo': config['repo'], 'instruction': config['instruction']})
    state.update(job_id=created['job_id'], status='working', error=None)
    log.info('Novo ciclo %s', created['job_id'])


def announce(before, state, send=None):
    """Notify on controller status transitions and finished cycles."""
    if send is None:
        from app.notify import notify as send
    status, job = state.get('status'), state.get('job_id')
    if before.get('job_id') and job != before.get('job_id') and status == 'working':
        send('AutoDev: ciclo concluido', f'Job {before["job_id"]} publicado; iniciado {job}.',
             'low', ('white_check_mark',))
    if status == before.get('status'):
        return
    if status == 'blocked':
        send('AutoDev parado', f'Job {job} bloqueado: {state.get("error")}', 'high', ('rotating_light',))
    elif status == 'retry_wait':
        send('AutoDev aguardando', f'Job {job} sera retomado automaticamente: {state.get("error")}',
             'low', ('hourglass',))
    elif status == 'complete':
        send('AutoDev sem trabalho', 'O planner nao encontrou mais tarefas implementaveis no TODO.',
             'default', ('tada',))
    elif status == 'working' and before.get('status') in ('blocked', 'retry_wait'):
        send('AutoDev retomado', f'Job {job} voltou a rodar.', 'low', ('arrow_forward',))


def _rmtree(path):
    import shutil
    import stat

    def writable(func, target, _exc):
        os.chmod(target, stat.S_IWRITE)  # git objects are read-only on Windows
        func(target)
    shutil.rmtree(path, onerror=writable)


def cleanup_workspaces(config, jobs, current, now=None):
    """Delete old job workspaces: finished ones quickly, failed ones after a grace period."""
    now = now or time.time()
    day = 86400
    keep_done = config.get('workspace_retention_days', 2) * day
    keep_failed = config.get('failed_workspace_retention_days', 14) * day
    removed = []
    for job in jobs:
        if config.get('repo') and job.get('repo') != config['repo']:
            continue  # another project's workspace: not this loop's to delete
        path = BASE / 'workspace' / job['id']
        if job['id'] == current or job['status'] in ('running', 'queued') or not path.is_dir():
            continue
        age = now - (job.get('updated') or job['created'])
        if age > (keep_done if job['status'] == 'done' else keep_failed):
            _rmtree(path)
            removed.append(job['id'])
    if removed:
        log.info('Workspaces removidos: %s', ', '.join(removed))
    return removed


def start_controller():
    # Started even when disabled: it re-reads the config, so turning it on needs no restart.
    if os.getenv('AUTODEV_CONTINUOUS') == '0':
        return
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    subprocess.Popen([sys.executable, str(BASE / 'run_continuous.py')], cwd=BASE,
                     creationflags=flags)


def run():
    (BASE / 'data').mkdir(exist_ok=True)
    logging.basicConfig(filename=BASE / 'data' / 'continuous.log', level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')
    # Prevent multiple controllers across server restarts and manual starts.
    lock = open(BASE / 'data' / 'continuous.lock', 'a+b')
    lock.seek(0); lock.write(b'0'); lock.flush(); lock.seek(0)
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    from dotenv import load_dotenv
    load_dotenv(BASE / '.env')  # NTFY_TOPIC when started outside the server
    state = json.loads(STATE.read_text(encoding='utf-8')) if STATE.exists() else {}
    log.info('Controlador nativo iniciado')
    last_cleanup = 0
    while True:
        try:
            cfg = settings()
            off = 'disabled' if not cfg.get('enabled') else 'paused' if PAUSE.exists() else None
            if off:
                # The running job, if any, finishes; nothing new starts.
                if state.get('status') != off:
                    state['status'] = off
                    save(state)
                time.sleep(10)
                continue
            if cfg.get('source') == 'issues':
                from app.issue_loop import tick_issues
                from app.issues import GitHub
                from app.notify import notify
                events = tick_issues(cfg, state, api, GitHub(cfg))
                state['updated'] = time.time()
                save(state)
                for event in events:
                    notify(*event)
                if time.time() - last_cleanup > 3600:
                    last_cleanup = time.time()
                    cleanup_workspaces(cfg, api('/jobs'), (state.get('issue') or {}).get('job_id'))
                time.sleep(10)
                continue
            before = dict(state)
            # Recheck blocked jobs: they can complete after recovery without a controller restart.
            tick(cfg, state)
            state['updated'] = time.time()
            save(state)
            announce(before, state)
            if time.time() - last_cleanup > 3600:
                last_cleanup = time.time()
                cleanup_workspaces(cfg, api('/jobs'), state.get('job_id'))
        except Exception as exc:
            log.warning('Controlador tentando de novo: %s: %s', type(exc).__name__, str(exc)[:300])
        time.sleep(10)
