"""Request metrics since start: counts, errors and latency per endpoint, page type, route and model.

GET /v1/metrics returns them as JSON, or in the Prometheus text format with ?format=prometheus. In memory only: a
restart starts from zero (scrape them into the company's metrics system).
"""
import collections
import threading
import time

STARTED = time.time()
_lock = threading.Lock()
_count = collections.Counter()                                   # (endpoint, page_type, route, model, status) -> n
_lat = collections.defaultdict(lambda: collections.deque(maxlen=2000))  # (endpoint, page_type, route) -> ms


def record(endpoint, page_type, status, ms, route=None, model=None):
    with _lock:
        _count[(endpoint, page_type or "-", route or "-", model or "-", int(status))] += 1
        _lat[(endpoint, page_type or "-", route or "-")].append(ms)


def _pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))] if xs else None


def snapshot():
    with _lock:
        counts = [{"endpoint": e, "page_type": pt, "route": r, "model": m, "status": s, "n": n}
                  for (e, pt, r, m, s), n in sorted(_count.items())]
        lat = [{"endpoint": e, "page_type": pt, "route": r, "n": len(v), "p50_ms": _pct(v, .5), "p95_ms": _pct(v, .95),
                "max_ms": max(v) if v else None} for (e, pt, r), v in sorted(_lat.items())]
    return {"uptime_s": int(time.time() - STARTED), "requests": counts, "latency_last_2000": lat}


def prometheus(extra=None):
    snap = snapshot()
    out = ["# TYPE sdoai_requests_total counter"]
    for c in snap["requests"]:
        out.append('sdoai_requests_total{endpoint="%s",page_type="%s",route="%s",model="%s",status="%d"} %d'
                   % (c["endpoint"], c["page_type"], c["route"], c["model"], c["status"], c["n"]))
    out.append("# TYPE sdoai_latency_ms gauge")
    for x in snap["latency_last_2000"]:
        for q in ("p50", "p95"):
            if x[f"{q}_ms"] is not None:
                out.append('sdoai_latency_ms{endpoint="%s",page_type="%s",route="%s",quantile="%s"} %d'
                           % (x["endpoint"], x["page_type"], x["route"], "0.5" if q == "p50" else "0.95", x[f"{q}_ms"]))
    out.append("# TYPE sdoai_uptime_seconds gauge")
    out.append(f"sdoai_uptime_seconds {snap['uptime_s']}")
    for name, v in (extra or {}).items():
        out.append(f"# TYPE {name} gauge")
        out.append(f"{name} {v}")
    return "\n".join(out) + "\n"
