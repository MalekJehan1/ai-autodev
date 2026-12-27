"""config.yaml (or the versioned example) + config.local.yaml on top + per-repo overrides.
Both config.yaml and config.local.yaml are git-ignored."""
import copy
import os

import yaml

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def paths():
    if os.getenv("AUTODEV_CONFIG"):  # tests: a fixed file, never the machine's own settings
        return [os.environ["AUTODEV_CONFIG"]]
    main = os.path.join(BASE, "config.yaml")
    if not os.path.isfile(main):
        main = os.path.join(BASE, "config.example.yaml")
    return [main, os.path.join(BASE, "config.local.yaml")]


def merge(base, extra):
    """Dicts merge key by key; anything else (lists included) is replaced."""
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load():
    config = {}
    for path in paths():
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                config = merge(config, yaml.safe_load(f))
    return config


def version():
    """Changes whenever any config file does."""
    return tuple(os.path.getmtime(p) if os.path.isfile(p) else None for p in paths())


def _key(repo):
    return (repo or "").strip().lower().rstrip("/").removesuffix(".git")


def for_repo(config, repo):
    """Config with `projects.<repo url>` applied on top (git, pipeline, limits, rules)."""
    for url, override in (config.get("projects") or {}).items():
        if _key(url) == _key(repo):
            return merge(config, override)
    return config
