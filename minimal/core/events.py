"""Event bus: every step is an event, appended to data/events.jsonl (AP_EVENTS_LOG=0 turns the file off) and kept in
memory for subscribers (the demo UI's SSE stream is not part of this copy).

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
WRITE = os.environ.get("AP_EVENTS_LOG", "1") != "0"  # 0: events stay in memory only (the file grows ~1-2 KB per request)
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
        if WRITE:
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
