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

import yaml

BASE = Path(__file__).resolve().parent.parent
STATE = BASE / 'data' / 'continuous.json'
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


def tick(config, state, request=api):
    jobs = request('/jobs')
    if any(j['status'] in ('running', 'queued') for j in jobs):
        state['status'] = 'working'
        state['error'] = None
        return
    job_id = state.get('job_id') or config['anchor_job_id']
    current = next((j for j in jobs if j['id'] == job_id), None)
    if current is None:
        state.update(status='blocked', error='Job acompanhado nao encontrado')
        return
    state['job_id'] = job_id
    if current['status'] != 'done':
        error = current.get('error') or current['status']
        transient = any(word in error.lower() for word in
                        ('timeout', 'timed out', '429', '503', 'rate limit', 'quota', 'limite de uso',
                         'jsondecodeerror', 'sem objeto json', 'api: limite de iteracoes',
                         'resposta vazia', 'ratelimiterror'))
        # Every provider out of quota: wait out the quota window instead of minutes.
        quota = any(word in error.lower() for word in ('ratelimiterror', 'quota', 'rate limit', '429'))
        retries = state.setdefault('retries', {})
        retry = retries.setdefault(job_id, {'count': 0, 'after': 0})
        if transient and current['status'] == 'failed' and retry['count'] < 3:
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
                if phases and any(f'FASE {n}:' in phases[-1] for n in (1, 2)):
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


def start_controller():
    cfg = yaml.safe_load((BASE / 'config.yaml').read_text(encoding='utf-8'))
    if not cfg.get('continuous', {}).get('enabled'):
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
    state = json.loads(STATE.read_text(encoding='utf-8')) if STATE.exists() else {}
    log.info('Controlador nativo iniciado')
    while True:
        cfg = yaml.safe_load((BASE / 'config.yaml').read_text(encoding='utf-8')).get('continuous', {})
        if not cfg.get('enabled'):
            state['status'] = 'disabled'; save(state); return
        try:
            # Recheck blocked jobs: they can complete after recovery without a controller restart.
            tick(cfg, state)
            state['updated'] = time.time()
            save(state)
        except Exception as exc:
            log.warning('Controlador aguardando API: %s', type(exc).__name__)
        time.sleep(10)
