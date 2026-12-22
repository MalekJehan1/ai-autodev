"""Path of the active config: config.yaml (local, not versioned) or the example."""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def config_path() -> Path:
    real = BASE_DIR / "config.yaml"
    return real if real.exists() else BASE_DIR / "config.example.yaml"
