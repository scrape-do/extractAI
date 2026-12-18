"""Runs on the rented machine, beside render_pages.py. Every page that has been rendered (index.jsonl) goes once to the
local vLLM server with what the screenshot keyers got: the instructions (INSTRUCTIONS.md, as the system message), the
page's screenshots (top, then below) and its URL + visible text; the answer is the keyers' JSON object (schema.json).
The same request as the measurement on the design sets (work/vlm_labeller/vlmpack/label_client.py, 27 Nov 2026):
direct answers (no reasoning), temperature 0, at most 900 new tokens.

  answers/NNNNNN.json   the answer object
  raw/NNNNNN.txt        an answer that is not that object (cut off, or not JSON)
  errors.jsonl          a request the server refused: {n, status, body}
  usage.jsonl           seconds and tokens per page
  label_report.json     counts and pages per minute, rewritten every 30 s; LABEL-DONE when rendering has ended and
                        every rendered page has been asked
Standard library only. Resumable: a page with an answer, a raw answer or a refusal is not asked again.

  python -u label_pages.py --root /workspace/vt --model Qwen/Qwen3.5-27B --concurrency 24
"""
import argparse
import base64
import concurrent.futures as cf
import json
import os
import struct
import threading
import time
import urllib.error
import urllib.request

LOCK = threading.Lock()


def image_part(path):
    b = base64.b64encode(open(path, "rb").read()).decode()
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b}}


def png_height(path):
    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24])[1]


def ask(a, system, schema, n, tiles):
    pages = os.path.join(a.root, "pages")
    # A second screenshot that is a sliver (a page a few pixels longer than one tile) is left out: the model's image
    # step refuses an image under one patch high (HTTP 400, 2 of the first 872 training pages, 27 Nov), and a strip
    # under 32 px shows nothing the first screenshot and the text do not. Such pages are listed in one_tile.jsonl.
    use = [i for i in range(1, tiles + 1) if i == 1 or png_height(os.path.join(pages, f"{n:06d}_{i}.png")) >= 32]
    if len(use) < tiles:
        with LOCK, open(os.path.join(a.root, "one_tile.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"n": n, "tiles": tiles, "sent": len(use)}) + "\n")
    content = [image_part(os.path.join(pages, f"{n:06d}_{i}.png")) for i in use]
    text = open(os.path.join(pages, f"{n:06d}.txt"), encoding="utf-8", errors="replace").read()
    content.append({"type": "text", "text": text.rstrip() + "\n\nWrite the answer key for the main product."})
    body = {"model": a.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "max_tokens": 900, "temperature": 0.0,
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer_key", "schema": schema, "strict": True}},
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(a.url + "/v1/chat/completions", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=900) as r:
        j = json.loads(r.read())
    return j["choices"][0]["message"].get("content") or "", j.get("usage") or {}, time.time() - t0, j["choices"][0].get("finish_reason")


def one(a, system, schema, n, tiles):
    """-> (how, usage, seconds). how: ok | bad json | refused | error"""
    last = ""
    for attempt in range(2):
        try:
            text, usage, sec, fin = ask(a, system, schema, n, tiles)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:400]
            if 400 <= e.code < 500:   # the server will say the same again: recorded, not retried
                with LOCK, open(os.path.join(a.root, "errors.jsonl"), "a", encoding="utf-8") as f:
                    f.write(json.dumps({"n": n, "status": e.code, "body": body}, ensure_ascii=False) + "\n")
                return "refused", {}, 0.0
            last = f"HTTP {e.code}: {body[:200]}"
            time.sleep(5)
            continue
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}: {str(e)[:200]}"
            time.sleep(5)
            continue
        try:
            obj = json.loads(text)
            if not isinstance(obj, dict) or "page_ok" not in obj:
                raise ValueError("not the answer object")
            p = os.path.join(a.root, "answers", f"{n:06d}.json")
            with open(p + ".tmp", "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=1)
            os.replace(p + ".tmp", p)
            return "ok", usage, sec
        except ValueError:
            with open(os.path.join(a.root, "raw", f"{n:06d}.txt"), "w", encoding="utf-8") as f:
                f.write(f"finish_reason={fin}\n{text}")
            return "bad json", usage, sec
    with LOCK, open(os.path.join(a.root, "errors.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"n": n, "status": 0, "body": last}, ensure_ascii=False) + "\n")
    return "error", {}, 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/workspace/vt")
    ap.add_argument("--model", required=True)
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--concurrency", type=int, default=24)
    a = ap.parse_args()
    system = open(os.path.join(a.root, "INSTRUCTIONS.md"), encoding="utf-8").read()
    schema = json.load(open(os.path.join(a.root, "schema.json"), encoding="utf-8"))
    for d in ("answers", "raw"):
        os.makedirs(os.path.join(a.root, d), exist_ok=True)
    asked = {int(f[:6]) for d in ("answers", "raw") for f in os.listdir(os.path.join(a.root, d)) if f[:6].isdigit()}
    ep = os.path.join(a.root, "errors.jsonl")
    if os.path.exists(ep):
        asked |= {json.loads(line)["n"] for line in open(ep, encoding="utf-8") if line.strip()}
    for i in range(360):   # the model server: up to an hour for download and load
        try:
            with urllib.request.urlopen(a.url + "/v1/models", timeout=5) as r:
                if b'"id"' in r.read():
                    break
        except Exception:  # noqa: BLE001
            pass
        time.sleep(10)
    else:
        raise SystemExit("LABEL-FAILED: the model server never answered")
    print(f"server ready; {len(asked)} pages already asked", flush=True)
    idx_path, offset = os.path.join(a.root, "index.jsonl"), 0
    st = {"ok": 0, "bad json": 0, "refused": 0, "error": 0}
    tin = tout = 0
    secs, futures = [], {}
    t0 = last = time.time()
    t_first = None
    with cf.ThreadPoolExecutor(a.concurrency) as ex:
        while True:
            new = 0
            if os.path.exists(idx_path):
                with open(idx_path, encoding="utf-8") as f:
                    f.seek(offset)
                    while True:
                        line = f.readline()
                        if not line or not line.endswith("\n"):
                            break
                        offset = f.tell()
                        r = json.loads(line)
                        if r.get("tiles") and r["n"] not in asked:
                            asked.add(r["n"])
                            futures[ex.submit(one, a, system, schema, r["n"], r["tiles"])] = r["n"]
                            new += 1
                            t_first = t_first or time.time()
            if futures:
                finished, _ = cf.wait(list(futures), timeout=2, return_when=cf.FIRST_COMPLETED)
            else:
                finished = []
                time.sleep(2)
            for fu in finished:
                n = futures.pop(fu)
                how, usage, sec = fu.result()
                st[how] += 1
                if usage:
                    tin += usage.get("prompt_tokens", 0)
                    tout += usage.get("completion_tokens", 0)
                    secs.append(sec)
                    with open(os.path.join(a.root, "usage.jsonl"), "a", encoding="utf-8") as f:
                        f.write(json.dumps({"n": n, "seconds": round(sec, 2), "prompt_tokens": usage.get("prompt_tokens"),
                                            "completion_tokens": usage.get("completion_tokens")}) + "\n")
            now = time.time()
            render_done = os.path.exists(os.path.join(a.root, "RENDER-DONE"))
            ended = render_done and not futures and not new
            if now - last > 30 or ended:
                last = now
                n_done = sum(st.values())
                rep = {"model": a.model, "concurrency": a.concurrency, "outcome": st, "in_flight_or_queued": len(futures),
                       "minutes_since_first_request": round((now - (t_first or now)) / 60, 1),
                       "pages_per_minute": round(60 * n_done / max(now - (t_first or now), 1), 1),
                       "prompt_tokens_per_page": round(tin / max(len(secs), 1)), "completion_tokens_per_page": round(tout / max(len(secs), 1)),
                       "median_request_seconds": round(sorted(secs)[len(secs) // 2], 2) if secs else None}
                json.dump(rep, open(os.path.join(a.root, "label_report.json"), "w"), indent=1)
                print(time.strftime("%H:%M:%S ") + json.dumps(rep), flush=True)
            if ended:
                # one more look at the index: a row written between the read and the RENDER-DONE check
                if os.path.getsize(idx_path) == offset:
                    break
    open(os.path.join(a.root, "LABEL-DONE"), "w").write(json.dumps(st))
    print("LABEL-DONE " + json.dumps(st), flush=True)


if __name__ == "__main__":
    main()
