"""Runs every test file at the same time: python tests/run.py"""
import os
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
env = {**os.environ, 'AUTODEV_CONFIG': str(here.parent / 'config.example.yaml'), 'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1'}
runs = [(f.name, subprocess.Popen([sys.executable, str(f)], cwd=here.parent, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding='utf-8', env={**env, 'PYTHONPATH': str(here.parent)}))
        for f in sorted(here.glob('test_*.py'))]
failed = 0
for name, p in runs:
    out = p.communicate()[0]
    failed += bool(p.returncode)
    print(('ok   ' if not p.returncode else 'FALHA'), name, '' if not p.returncode else '\n' + out[-2500:])
sys.exit(bool(failed))
