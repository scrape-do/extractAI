"""Hot reload under traffic: switch a page type's active model and back with POST /v1/admin/reload while requests run.

  python tools/reload_check.py --url http://127.0.0.1:8079 --models-dir <bundle>/models --page-type ecommerce_product \
      --to my-model-copy [--pages-file smoke/ecommerce_product.json] [--workers 2] [--token <admin token>]

The manifest's `active` for the page type is set to --to, the service reloads, then the original id is set back and
the service reloads again. Meanwhile --workers threads send POST /v1/parse without pause. Pass: both reloads report
"swapped", the served model id follows the manifest, and no request fails. The manifest is written atomically and
restored at the end whatever happens. --to must already be an entry under the page type's models.
"""
import argparse
import json
import os
import threading
import time

import httpx


def write_manifest(path, man):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(man, f, indent=1)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8079")
    ap.add_argument("--models-dir", required=True)
    ap.add_argument("--page-type", default="ecommerce_product")
    ap.add_argument("--to", required=True)
    ap.add_argument("--pages-file", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                         "smoke", "ecommerce_product.json"))
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--pages-jsonl", default="", help="real pages ({url, hidden}) to send instead of the smoke page")
    ap.add_argument("--n", type=int, default=10, help="pages taken from --pages-jsonl")
    ap.add_argument("--api-token", default=os.environ.get("SDOAI_API_TOKEN", ""))
    ap.add_argument("--expect-fail", action="store_true",
                    help="--to is broken (bad sha256, failing smoke parse): pass when both reloads keep the old model")
    ap.add_argument("--token", default=os.environ.get("SDOAI_ADMIN_TOKEN", ""))
    a = ap.parse_args()
    base = a.url.rstrip("/")
    path = os.path.join(a.models_dir, "manifest.json")
    with open(path, encoding="utf-8") as f:
        original = json.load(f)
    pt = original["page_types"][a.page_type]
    start_id = pt["active"]
    if a.to not in pt["models"]:
        raise SystemExit(f"{a.to} is not an entry of {a.page_type}.models")
    case = json.load(open(a.pages_file, encoding="utf-8"))
    html = open(os.path.join(os.path.dirname(a.pages_file), case["html_file"]), encoding="utf-8").read()
    bodies = [{"page_type": a.page_type, "url": case["url"], "html": html}]
    if a.pages_jsonl:
        bodies = []
        for line in open(a.pages_jsonl, encoding="utf-8"):
            r = json.loads(line)
            bodies.append({"page_type": a.page_type, "url": r["url"], "html": r["hidden"]})
            if len(bodies) >= a.n:
                break
    api_hdr = {"Authorization": f"Bearer {a.api_token}"} if a.api_token else {}
    stop = threading.Event()
    log, lock = [], threading.Lock()

    def worker(i):
        with httpx.Client(timeout=600, headers=api_hdr) as c:
            k = i
            while not stop.is_set():
                body = bodies[k % len(bodies)]
                k += 1
                t0 = time.time()
                try:
                    r = c.post(base + "/v1/parse", json=body)
                    model = r.json().get("metadata", {}).get("model") if r.status_code == 200 else None
                    rec = (t0, time.time() - t0, r.status_code, model, r.json().get("data", {}).get("title") if r.status_code == 200 else r.text[:200])
                except Exception as e:
                    rec = (t0, time.time() - t0, "error", None, f"{type(e).__name__}: {e}"[:200])
                with lock:
                    log.append(rec)

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(a.workers)]
    for t in threads:
        t.start()
    hdr = {"Authorization": f"Bearer {a.token}"} if a.token else {}
    steps = []
    try:
        time.sleep(3)
        for target in (a.to, start_id):
            man = json.loads(json.dumps(original))
            man["page_types"][a.page_type]["active"] = target
            write_manifest(path, man)
            t0 = time.time()
            r = httpx.post(base + "/v1/admin/reload", headers=hdr, timeout=600)
            rep = r.json()
            steps.append({"to": target, "http": r.status_code, "secs": round(time.time() - t0, 1),
                          "action": (rep.get("page_types") or {}).get(a.page_type, {}).get("action"),
                          "error": ((rep.get("page_types") or {}).get(a.page_type, {}).get("error") or "")[:120] or None,
                          "smoke": ((rep.get("page_types") or {}).get(a.page_type, {}).get("smoke") or {}).get("ok"),
                          "t_start": t0, "t_end": time.time()})
            time.sleep(3)
    finally:
        write_manifest(path, original)
        stop.set()
        for t in threads:
            t.join(timeout=600)
    models_seen, order = {}, []
    for t0, dt, code, model, _ in sorted(log, key=lambda x: x[0] + x[1]):  # completion order = lock order
        models_seen[model] = models_seen.get(model, 0) + 1
        if not order or order[-1] != model:
            order.append(model)
    fails = [x for x in log if x[2] != 200]
    titles = {(x[3], x[4]) for x in log if x[2] == 200}
    during = [x[1] for x in log if any(s["t_start"] <= x[0] <= s["t_end"] for s in steps)]
    out = {"requests": len(log), "failed": len(fails), "fail_examples": [str(x[2]) + " " + str(x[4]) for x in fails[:3]],
           "served_by": models_seen, "model_order": order, "distinct_answers": len(titles),
           "reloads": [{k: v for k, v in s.items() if not k.startswith("t_")} for s in steps],
           "requests_during_reloads": len(during), "max_latency_during_reload_s": round(max(during), 2) if during else None,
           "p50_latency_s": round(sorted(x[1] for x in log)[len(log) // 2], 3) if log else None}
    if a.expect_fail:
        out["pass"] = (not fails and steps[0]["action"] == "kept" and steps[0]["http"] == 409 and order == [start_id])
    else:
        out["pass"] = (not fails and all(s["action"] == "swapped" for s in steps) and order == [start_id, a.to, start_id])
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
