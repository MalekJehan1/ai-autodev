import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
os.makedirs(os.path.join(BASE, "data"), exist_ok=True)

stream = open(os.path.join(BASE, "data", "server.log"), "a", buffering=1, encoding="utf-8", errors="replace")
sys.stdout = stream
sys.stderr = stream

import uvicorn

# The API has no auth and runs agents with shell access: local only by default.
uvicorn.run("app.main:app", host=os.getenv("AUTODEV_HOST", "127.0.0.1"), port=8000, access_log=False)
