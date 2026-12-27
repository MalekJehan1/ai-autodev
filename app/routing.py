"""Task profiles and provider quota cooldowns."""
import time

import yaml

from . import config as config_files

COOLDOWNS = {}
_live = {"version": None, "routing": None}


def live(config):
    """Routing profiles re-read when a config file changes, so a model
    swap applies to the next call without restarting a running cycle."""
    try:
        version = config_files.version()
        if version != _live["version"]:
            _live["routing"] = config_files.load().get("routing")
            _live["version"] = version
    except (OSError, yaml.YAMLError):
        pass  # keep the last good profiles (or the startup ones)
    return {**config, "routing": _live["routing"] or config.get("routing", {})}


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
