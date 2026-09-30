"""Task profiles and provider quota cooldowns."""
import time

COOLDOWNS = {}


def difficulty(task):
    level = str(task.get('difficulty', 'hard')).lower().strip()
    return {'low':'easy','light':'easy','medium':'medium','high':'hard'}.get(level, level) if level in ('easy','medium','hard','low','light','high') else 'hard'


def routes(config, stage, level=None):
    routing = config.get('routing', {})
    key = level if stage == 'coder' and level else stage
    return routing.get('profiles', {}).get(key, [])


def available(backend):
    return time.time() >= COOLDOWNS.get(backend, 0)


def exhausted(backend, seconds):
    COOLDOWNS[backend] = time.time() + seconds
