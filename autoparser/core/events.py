"""Event bus: every step is an event, appended to data/events.jsonl and pushed to SSE subscribers.

Producers run in worker threads; subscribers are asyncio queues, fed with loop.call_soon_threadsafe.
"""
import collections
import itertools
import json
import os
import threading
import time

from . import settings
from .secrets_env import redact

LOG = os.path.join(settings.DATA, "events.jsonl")
_lock = threading.Lock()
_seq = itertools.count(1)
_recent = collections.deque(maxlen=400)
_subs = []  # (loop, queue)


def emit(type_, **fields):
    ev = {"id": next(_seq), "ts": round(time.time(), 3), "type": type_, **fields}
    line = redact(json.dumps(ev, ensure_ascii=False, default=str))
    ev = json.loads(line)
    with _lock:
        _recent.append(ev)
        os.makedirs(settings.DATA, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        subs = list(_subs)
    for loop, qu in subs:
        try:
            loop.call_soon_threadsafe(_put, qu, ev)
        except RuntimeError:
            pass  # loop closed
    return ev


def _put(qu, ev):
    if qu.qsize() < 2000:
        qu.put_nowait(ev)


def subscribe(loop, qu):
    with _lock:
        _subs.append((loop, qu))
        return list(_recent)


def unsubscribe(qu):
    with _lock:
        _subs[:] = [(l, x) for l, x in _subs if x is not qu]


def recent(n=100):
    with _lock:
        return list(_recent)[-n:]
