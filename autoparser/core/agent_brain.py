"""Parser builds answered by coding agents instead of the writer model's API (27 Oct 2026: the API key ran out of credits
mid-demo, so parser builds moved to agents in the session running the demo).

The builder loop (core/writer.run_job) is unchanged: write -> validate on every page -> outlined screenshots -> review ->
fix -> acceptance. Only the brain moves. Where the loop would call the API, the turn is written to disk and the job
waits for an answer in the same JSON schema:
  data/agent_turns/<site>/<job>/samples/        every page of the stack (html + Laya's output), for testing selectors
  data/agent_turns/<site>/<job>/<phase><n>/     request.json, system.txt, schema.json, conversation.md, img-*.png
                                                -> the agent writes response.json there
The coding-agent session running the demo watches GET /v1/agent/turns and puts an agent on each job
(tools/agent_turn.py: show a turn, test a draft spec on every page, check an answer).
"""
import base64
import json
import os
import re
import threading
import time
import types

from . import events, settings

ROOT = os.path.join(settings.DATA, "agent_turns")
_lock = threading.Lock()
REQUIRED = ("fields", "verdicts", "not_product_pages", "screenshot_requests", "notes")


def safe(s):
    return re.sub(r"[^\w.-]+", "_", s)[:80]


def job_dir(key, tag):
    return os.path.join(ROOT, safe(key.split("|")[0] + "__" + key.split("|")[1]), safe(tag))


def save_samples(key, page_type, tag, samples):
    d = os.path.join(job_dir(key, tag), "samples")
    os.makedirs(d, exist_ok=True)
    idx = []
    for i, x in enumerate(samples):
        name = f"{i:02d}.html"
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(x["html"])
        idx.append({"file": name, "url": x["url"], "laya": x.get("laya"), "conf": x.get("conf")})
    with open(os.path.join(d, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"key": key, "page_type": page_type, "pages": idx}, f, ensure_ascii=False, indent=1, default=str)


def _btype(b):
    return b.get("type") if isinstance(b, dict) else getattr(b, "type", None)


def _btext(b):
    return b.get("text") if isinstance(b, dict) else getattr(b, "text", "")


def render(messages, folder):
    """The conversation as Markdown; images saved next to it and referenced by file name."""
    out, n = [], 0
    for i, m in enumerate(messages):
        out.append(f"\n\n======== {m['role'].upper()} (message {i + 1}) ========\n")
        content = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": str(m["content"])}]
        for b in content:
            t = _btype(b)
            if t == "text":
                out.append(_btext(b))
            elif t == "image":
                n += 1
                src = b["source"] if isinstance(b, dict) else b.source
                data = src["data"] if isinstance(src, dict) else src.data
                name = f"img-{n:02d}.png"
                with open(os.path.join(folder, name), "wb") as f:
                    f.write(base64.b64decode(data))
                out.append(f"\n[IMAGE {n}: {name} - open this file to see it]\n")
            elif t in ("thinking", "redacted_thinking"):
                continue
    return "\n".join(out)


def check_answer(data, names):
    """-> list of problems (empty = usable)."""
    probs = [f"missing key: {k}" for k in REQUIRED if k not in data]
    for r in data.get("fields") or []:
        if r.get("name") not in names:
            probs.append(f"unknown field: {r.get('name')}")
        if not isinstance(r.get("sources"), list) or not r.get("sources"):
            probs.append(f"field {r.get('name')}: needs a non-empty sources list")
    return probs


def ask(page_type, messages, s, key, attempt, phase, tag, system_text, schema):
    """One builder turn answered by an agent. -> (data, usage, msg) like writer.call()."""
    t0 = time.time()
    folder = os.path.join(job_dir(key, tag), f"{phase}{attempt}")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "system.txt"), "w", encoding="utf-8") as f:
        f.write(system_text)
    with open(os.path.join(folder, "schema.json"), "w", encoding="utf-8") as f:
        json.dump(schema, f, indent=1)
    with open(os.path.join(folder, "conversation.md"), "w", encoding="utf-8") as f:
        f.write(render(messages, folder))
    req = {"turn": os.path.relpath(folder, ROOT).replace("\\", "/"), "dir": folder, "job_dir": job_dir(key, tag), "key": key,
           "page_type": page_type, "phase": phase, "attempt": attempt, "status": "pending", "ts": time.time()}
    with open(os.path.join(folder, "request.json"), "w", encoding="utf-8") as f:
        json.dump(req, f, indent=1)
    events.emit("agent.turn", key=key, turn=req["turn"], phase=phase, attempt=attempt)
    names = set(schema["properties"]["fields"]["items"]["properties"]["name"]["enum"])
    resp = os.path.join(folder, "response.json")
    deadline = t0 + s.get("AGENT_TURN_TIMEOUT_S", 1800)
    while time.time() < deadline:
        if os.path.exists(resp):
            try:
                with open(resp, encoding="utf-8") as f:
                    data = json.load(f)
                probs = check_answer(data, names)
            except (OSError, ValueError) as e:
                data, probs = None, [f"not valid JSON: {e}"]
            if not probs:
                req["status"], req["answered_ts"] = "answered", time.time()
                with open(os.path.join(folder, "request.json"), "w", encoding="utf-8") as f:
                    json.dump(req, f, indent=1)
                secs = round(time.time() - t0, 1)
                events.emit("agent.answered", key=key, turn=req["turn"], phase=phase, attempt=attempt, secs=secs)
                usage = {"tokens_in": 0, "tokens_out": 0, "cache_write": 0, "cache_read": 0, "cost_usd": 0.0, "secs": secs}
                msg = types.SimpleNamespace(model="coding-agent", stop_reason="end_turn",
                                            content=[{"type": "text", "text": json.dumps(data, ensure_ascii=False)}])
                return data, usage, msg
            os.replace(resp, os.path.join(folder, f"response.rejected-{int(time.time())}.json"))
            with open(os.path.join(folder, "problems.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(probs))
        time.sleep(1.0)
    req["status"] = "timed_out"
    with open(os.path.join(folder, "request.json"), "w", encoding="utf-8") as f:
        json.dump(req, f, indent=1)
    raise RuntimeError(f"no agent answered the {phase} turn within {s.get('AGENT_TURN_TIMEOUT_S', 1800)} s")


def pending():
    out = []
    if not os.path.isdir(ROOT):
        return out
    for site in os.listdir(ROOT):
        sd = os.path.join(ROOT, site)
        if not os.path.isdir(sd):
            continue
        for job in os.listdir(sd):
            jd = os.path.join(sd, job)
            if not os.path.isdir(jd):
                continue
            for turn in os.listdir(jd):
                p = os.path.join(jd, turn, "request.json")
                if os.path.exists(p) and not os.path.exists(os.path.join(jd, turn, "response.json")):
                    try:
                        with open(p, encoding="utf-8") as f:
                            r = json.load(f)
                    except (OSError, ValueError):
                        continue
                    if r.get("status") == "pending":
                        out.append(r)
    return sorted(out, key=lambda r: r["ts"])
