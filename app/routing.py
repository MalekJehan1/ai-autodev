"""Task profiles and provider quota cooldowns."""
import os
import time

import yaml

COOLDOWNS = {}
CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "config.yaml")
_live = {"mtime": None, "routing": None}


def live(config):
    """Routing profiles re-read from config.yaml when it changes, so a model
    swap applies to the next call without restarting a running cycle."""
    try:
        mtime = os.path.getmtime(CONFIG_PATH)
        if mtime != _live["mtime"]:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                _live["routing"] = (yaml.safe_load(f) or {}).get("routing")
            _live["mtime"] = mtime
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
