"""Remote Laya: the playground's public mode reads pages on a RunPod Serverless endpoint instead of loading the models
in this process (lane S, 18 Dec 2026). core/public.py wires this module as live.REMOTE when PG_LAYA_REMOTE is set.

The endpoint's worker (extractAI Laya worker, handler.py on the network volume) runs the same code paths the in-process
mode runs: live._laya_parse with the model's own serving line and the options capture, live.router_scores, and
minimal's listing engine. So the shapes below are exactly what minimal's core returns in process:

  configure(endpoint=None, key=None, writer_endpoint=None)   once at start (key: the endpoint-limited RunPod key)
  parse(html, url, page_type, use_markup=None) -> minimal's core.laya.parse dict + "options" {field: [{value, score}]}
  router(html, url)                            -> {"pick", "confidence", "scores", "ms", ...}
  listing(html, url, page_type="listing_page") -> minimal's core.listing.parse dict
  writer_call(body)                            -> an OpenAI chat.completions JSON from the Qwen endpoint (submit /run,
                                                  poll /status: safe for calls of any length up to the endpoint's
                                                  execution timeout)
  health()                                     -> the endpoints' /health (jobs and workers), no key in it

Each call is one RunPod job: POST /runsync (answers at once when the job finishes within RunPod's sync wait), then
GET /status/<id> every second until the job ends (cold starts, queues). Thread-safe: one pooled HTTP client for every
caller (core/public.py calls from up to 64 threads). Errors raise RemoteError with a plain message, never the key.
"""
import os
import threading
import time

import httpx

API = "https://api.runpod.ai/v2"
_CFG = {"endpoint": None, "key": None, "writer_endpoint": None}
_LOCK = threading.Lock()
_CLIENT = None
STATS = {"calls": 0, "errors": 0, "cold_waits": 0, "total_ms": 0}
LAYA_EXEC_MS = int(os.environ.get("PG_LAYA_REMOTE_EXEC_MS", "120000"))     # one read on the worker
LAYA_DEADLINE_S = float(os.environ.get("PG_LAYA_REMOTE_DEADLINE_S", "420"))  # queue + cold start + read
WRITER_EXEC_MS = int(os.environ.get("PG_WRITER_REMOTE_EXEC_MS", "900000"))
MAX_HTML = 9_000_000  # RunPod takes 10 MB per /run payload and 20 MB per /runsync


class RemoteError(RuntimeError):
    pass


def configure(endpoint=None, key=None, writer_endpoint=None):
    """The Laya endpoint's id and the RunPod key (from the 600 secrets file, never the environment)."""
    _CFG["endpoint"] = endpoint or os.environ.get("PG_LAYA_REMOTE") or None
    _CFG["key"] = key or None
    _CFG["writer_endpoint"] = writer_endpoint or os.environ.get("PG_WRITER_REMOTE") or None


def _client():
    global _CLIENT
    with _LOCK:
        if _CLIENT is None:
            _CLIENT = httpx.Client(timeout=httpx.Timeout(150.0, connect=20.0),
                                   limits=httpx.Limits(max_connections=160, max_keepalive_connections=80))
        return _CLIENT


def _headers():
    if not _CFG["key"]:
        raise RemoteError("remote Laya: no RunPod key configured (DEMO_LAYA_KEY in the secrets file)")
    return {"Authorization": f"Bearer {_CFG['key']}", "Content-Type": "application/json"}


def _scrub(text):
    k = _CFG.get("key")
    s = str(text)
    return s.replace(k, "<key>") if k else s


def _request(method, url, body=None, tries=4):
    """One HTTP call to RunPod with retries on connection errors, 429 and 5xx (never on a 4xx answer)."""
    last = None
    for i in range(tries):
        try:
            r = _client().request(method, url, json=body, headers=_headers())
            if r.status_code == 429 or r.status_code >= 500:
                last = f"HTTP {r.status_code}"
            elif r.status_code >= 400:
                raise RemoteError(_scrub(f"RunPod refused the call: HTTP {r.status_code} {r.text[:200]}"))
            else:
                return r.json()
        except httpx.HTTPError as e:
            last = f"{type(e).__name__}"
        time.sleep(min(8.0, 1.0 * 2 ** i))
    raise RemoteError(_scrub(f"RunPod did not answer ({last})"))


def _job(endpoint, inp, exec_ms, deadline_s, sync=True, poll_s=1.0):
    """Run one job on `endpoint`. -> its output (raises RemoteError)."""
    if not endpoint:
        raise RemoteError("remote Laya: no endpoint configured (PG_LAYA_REMOTE)")
    t0 = time.time()
    body = {"input": inp, "policy": {"executionTimeout": exec_ms, "ttl": int(deadline_s * 1000) + 60000}}
    j = _request("POST", f"{API}/{endpoint}/{'runsync' if sync else 'run'}", body)
    jid = j.get("id")
    waited = False
    while j.get("status") in ("IN_QUEUE", "IN_PROGRESS", None) and jid:
        if time.time() - t0 > deadline_s:
            try:
                _request("POST", f"{API}/{endpoint}/cancel/{jid}", {}, tries=1)
            except RemoteError:
                pass
            raise RemoteError(f"the endpoint did not finish within {int(deadline_s)} s (job cancelled)")
        waited = True
        time.sleep(poll_s)
        j = _request("GET", f"{API}/{endpoint}/status/{jid}")
    with _LOCK:
        STATS["calls"] += 1
        STATS["total_ms"] += int((time.time() - t0) * 1000)
        STATS["cold_waits"] += int(waited)
    if j.get("status") != "COMPLETED":
        with _LOCK:
            STATS["errors"] += 1
        raise RemoteError(_scrub(f"the endpoint's job ended {j.get('status')}: {str(j.get('error') or '')[:300]}"))
    return j.get("output"), {"round_trip_ms": int((time.time() - t0) * 1000), "queue_ms": j.get("delayTime"),
                             "exec_ms": j.get("executionTime")}


def _laya(inp):
    if inp.get("html") is not None and len(inp["html"]) > MAX_HTML:
        raise RemoteError("the page is larger than the remote endpoint takes (9 MB of HTML)")
    out, timing = _job(_CFG["endpoint"], inp, LAYA_EXEC_MS, LAYA_DEADLINE_S)
    if not isinstance(out, dict):
        raise RemoteError("the Laya endpoint answered without a result")
    if out.get("refused"):
        raise RemoteError(str(out["refused"].get("detail") or "refused")[:400])
    worker = out.pop("_worker", None) or {}
    out["remote"] = {**timing, "worker_id": worker.get("worker_id"), "gpu": worker.get("gpu"),
                     "handler_ms": worker.get("handler_ms")}
    return out


def parse(html, url, page_type, use_markup=None):
    return _laya({"op": "parse", "html": html, "url": url, "page_type": page_type, "use_markup": use_markup})


def router(html, url):
    return _laya({"op": "router", "html": html, "url": url})


def listing(html, url, page_type="listing_page"):
    return _laya({"op": "listing", "html": html, "url": url, "page_type": page_type})


def writer_call(body, endpoint=None, deadline_s=None):
    """An OpenAI chat.completions request (the body the `local` provider builds) on the Qwen endpoint through /run and
    /status. -> the chat.completions JSON."""
    ep = endpoint or _CFG["writer_endpoint"]
    out, _timing = _job(ep, {"openai_route": "/v1/chat/completions", "openai_input": body}, WRITER_EXEC_MS,
                        deadline_s or WRITER_EXEC_MS / 1000 + 600, sync=False, poll_s=2.0)
    if isinstance(out, list):
        out = out[0] if out else None
    if not isinstance(out, dict) or "choices" not in out:
        raise RemoteError(_scrub(f"the writer endpoint answered without a completion: {str(out)[:200]}"))
    return out


def health():
    """The endpoints' job and worker counts (no key, no ids of other endpoints)."""
    out = {"stats": dict(STATS)}
    for name, ep in (("laya", _CFG["endpoint"]), ("writer", _CFG["writer_endpoint"])):
        if ep:
            try:
                out[name] = _request("GET", f"{API}/{ep}/health", tries=1)
            except RemoteError as e:
                out[name] = {"error": str(e)}
    return out
