"""One GitHub issue at a time: claim, run the job, report back, next."""
import logging
import time
from pathlib import Path

log = logging.getLogger('continuous')

HOUR = 3600
# (words in the error, how many automatic retries, first wait in seconds)
RETRYABLE = (
    (('servidor reiniciado',), 5, 5),
    (('recebeu envios seguidos', 'could not resolve host', 'unable to access', 'preparacao falhou'), 5, 300),
    (('excedeu', 'jsondecodeerror', 'sem objeto json', 'visual nao aprovado', 'resposta vazia', 'testes nao passaram',
      'testes finais falharam', 'revisao nao aprovou', 'conflito nao resolvido'), 1, 60),
)


def has_work(job_id):
    return (Path(__file__).resolve().parent.parent / 'workspace' / job_id / '.git').is_dir()


def unfinished(jobs, repo, marker):
    """The issue's last job, when it stopped halfway: someone took the 'stuck' label off, so its work goes on."""
    last = max((j for j in jobs if j['repo'] == repo and marker in j['instruction']),
               key=lambda j: j['created'], default=None)
    if last and last['status'] in ('failed', 'interrupted', 'running', 'queued') and has_work(last['id']):
        return last
    return None


def tick_issues(config, state, request, gh, now=None):
    """One step of the loop. An issue that fails is parked and the loop moves on.
    Returns the notifications to send."""
    now = now or time.time()
    current = state.get('issue')
    jobs = request('/jobs')
    if current and not current.get('job_id'):
        # Claimed in an earlier tick (already saved): submit, or adopt what a crash left behind.
        marker = f"[[issue:{current['number']}]]"
        mine = [j for j in jobs if j['repo'] == config['repo'] and marker in j['instruction']
                and j['created'] >= current['claimed_at']]
        old = None if mine else unfinished(jobs, config['repo'], marker)
        if mine:
            current['job_id'] = max(mine, key=lambda j: j['created'])['id']
        elif old:
            if old['status'] in ('failed', 'interrupted'):
                restart_job(old['id'], request, gh.instruction(current['number']))
            current['job_id'] = old['id']
            log.info('Issue #%s: continua o job %s', current['number'], old['id'])
        else:
            created = request('/jobs', {'repo': config['repo'], 'instruction': gh.instruction(current['number'])})
            current['job_id'] = created['job_id']
            log.info('Issue #%s: job %s', current['number'], created['job_id'])
        state.update(status='working', error=None)
        return []
    if any(j['status'] in ('running', 'queued') for j in jobs):
        state.update(status='working', error=None)
        return []
    if current:
        return settle_issue(config, state, request, gh, now)
    if now < state.get('next_poll', 0):
        return []
    issue = gh.pick()
    if not issue:
        before = state.get('status')
        state.update(status='idle', error=None, next_poll=now + config.get('poll_seconds', 120))
        if before == 'working':
            return [('AutoDev sem tarefas', f'Nenhuma issue pronta com a etiqueta {gh.label}.', 'default', ('tada',))]
        return []
    gh.claim(issue)
    state.update(status='working', error=None, next_poll=0,
                 issue={'number': issue['number'], 'title': issue['title'], 'claimed_at': now, 'job_id': None,
                        'assigned_by_us': not issue.get('assignees'), 'retries': {}, 'after': 0})
    return []


def restart_job(job_id, request, instruction=None):
    """Resume from the tests when coding had finished; otherwise plan again on the same workspace."""
    phases = [e['line'] for e in request(f'/jobs/{job_id}/logs') if '--- FASE ' in e['line']]
    coded = bool(phases) and any(f'FASE {n}:' in phases[-1] for n in (3, 4, 5))
    request(f'/jobs/{job_id}/{"resume" if coded else "retry"}',
            {'instruction': instruction} if instruction else {})


def settle_issue(config, state, request, gh, now):
    current = state['issue']
    number, title = current['number'], current['title']
    ours = current.get('assigned_by_us')
    job = request(f"/jobs/{current['job_id']}")
    error = job.get('error') or job['status']
    low = error.lower()

    def close(streak, pause=0, status='working', message=None):
        state.update(issue=None, status=status, error=message, streak=streak, next_poll=now + pause)

    if job['status'] == 'failed' and 'base quebrada' in low:
        # Not this issue's fault: give it back and wait for someone to fix the branch.
        first = not state.get('base_broken')
        gh.release(number, ours)
        close(state.get('streak', 0), config.get('broken_base_wait_seconds', 1800), 'base_quebrada', error[-600:])
        state['base_broken'] = True
        return [('AutoDev esperando a branch passar nos testes', error[-600:], 'high', ('warning',))] if first else []

    if job['status'] == 'done':
        state['base_broken'] = False
        result = job.get('result') or {}
        if result.get('commit'):
            gh.finish(number, result)
            close(0)
            return [(f'AutoDev: #{number} na branch', f"{title}\n{result.get('summary', '')}", 'default',
                     ('white_check_mark',))]
        why = result.get('analysis') or result.get('summary') or 'O codigo atual ja parece atender a issue.'
        gh.park(number, 'Não encontrei o que programar aqui. ' + why, ours)
        close(0)
        return [(f'AutoDev: #{number} sem mudanca', title, 'default', ('grey_question',))]

    if job['status'] in ('failed', 'interrupted'):
        if low.startswith('ratelimiterror'):
            key, limit, wait = 'quota', None, config.get('quota_retry_seconds', 1800)
        else:
            key, limit, wait = next(((words[0], n, w) for words, n, w in RETRYABLE if any(x in low for x in words)),
                                    (None, 0, 0))
        count = current['retries'].get(key, 0)
        if key and (limit is None or count < limit):
            if not current['after']:
                current['after'] = now + wait
            elif now >= current['after']:
                restart_job(current['job_id'], request)
                current['retries'][key] = count + 1
                current['after'] = 0
                state.update(status='working', error=None)
                log.info('Issue #%s: retomada (%s, %s)', number, key, count + 1)
                return []
            first = state.get('status') != 'retry_wait' and key == 'quota' and not count
            state.update(status='retry_wait', error=error[-600:])
            return [('AutoDev sem quota', f'#{number} continua sozinha quando a quota voltar.', 'low',
                     ('hourglass',))] if first else []

    details = error[-1200:].replace('```', '~~~')
    gh.park(number, f"Parei nesta issue sem enviar nada. Motivo:\n\n```\n{details}\n```\n\n"
                    f"O trabalho parcial está no computador do AutoDev, job `{current['job_id']}`.", ours)
    streak = state.get('streak', 0) + 1
    stop = streak >= config.get('max_failed_in_a_row', 3)
    # Several in a row means something general is wrong: do not burn through the whole backlog.
    close(0 if stop else streak, 6 * HOUR if stop else 0, 'pausa' if stop else 'working', error[-600:])
    log.info('Issue #%s travada: %s', number, error[-300:])
    events = [(f'AutoDev travou na #{number}', f'{title}\n{error[-400:]}', 'high', ('rotating_light',))]
    if stop:
        events.append(('AutoDev em pausa por 6 horas', f'{streak} issues seguidas falharam.', 'high',
                       ('octagonal_sign',)))
    return events
