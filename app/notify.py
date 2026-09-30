"""Push notifications via ntfy (phone app or browser at ntfy.sh/app).

Set NTFY_TOPIC in .env (a long random name: anyone who knows it can read it).
NTFY_URL overrides the server (self-hosted); NTFY_TOKEN for protected topics.
"""
import json
import logging
import os
import urllib.request

log = logging.getLogger("notify")

PRIORITY = {"min": 1, "low": 2, "default": 3, "high": 4, "urgent": 5}


def notify(title, message, priority="default", tags=()):
    topic = os.getenv("NTFY_TOPIC")
    if not topic:
        return False
    # JSON publishing keeps UTF-8 titles intact (headers would need encoding).
    body = {"topic": topic, "title": title, "message": message[:3500],
            "priority": PRIORITY.get(priority, 3), "tags": list(tags)}
    headers = {"Content-Type": "application/json"}
    if os.getenv("NTFY_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["NTFY_TOKEN"]
    request = urllib.request.Request(os.getenv("NTFY_URL", "https://ntfy.sh").rstrip("/"),
                                     data=json.dumps(body).encode("utf-8"), headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10):
            return True
    except Exception as exc:
        log.warning("ntfy indisponivel: %s", type(exc).__name__)
        return False
