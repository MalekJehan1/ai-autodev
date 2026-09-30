import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
os.makedirs(os.path.join(BASE, "data"), exist_ok=True)

stream = open(os.path.join(BASE, "data", "server.log"), "a", buffering=1, encoding="utf-8", errors="replace")
sys.stdout = stream
sys.stderr = stream

import uvicorn

uvicorn.run("app.main:app", host="0.0.0.0", port=8000, access_log=False)
