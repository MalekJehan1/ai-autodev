"""Restart waits through late answers, never cuts a running job, and still works with the server off."""
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from autodev import wait_free

def server(*answers):
    left = list(answers)
    def request(path):
        a = left.pop(0)
        if isinstance(a, Exception): raise a
        return [{'status': a}]
    return request, left

off = lambda: urllib.error.URLError(ConnectionRefusedError())
request, left = server('running', TimeoutError(), urllib.error.URLError(TimeoutError()), 'running', 'done', 'extra')
wait_free(request, 0); assert left == ['extra']
request, left = server(*[TimeoutError()] * 9, 'done'); wait_free(request, 0); assert not left
request, left = server(*[off() for _ in range(5)], 'running', *[off() for _ in range(6)], 'extra')
wait_free(request, 0); assert left == ['extra']
print('PASS: late answers, running job, server off')
