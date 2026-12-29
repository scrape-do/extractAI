"""Helper for the coding agent answering a parser-builder turn (core/agent_brain.py).
  python tools/agent_turn.py pending                     turns waiting for an answer
  python tools/agent_turn.py show <turn dir>             the turn's files (read system.txt, schema.json, conversation.md, img-*.png)
  python tools/agent_turn.py test <turn dir> <draft.json> [--live]  run a draft answer's parser on every page of the site:
                                                         values per field and page, empty fields, and the acceptance checks
                                                         the server runs; --live adds every page the running server holds
                                                         for the key now (the samples folder is the stack at job start)
  python tools/agent_turn.py answer <turn dir> <draft.json>  check the draft against the schema, then hand it over as response.json
The draft is the answer object itself: {"fields": [...], "verdicts": [...], "not_product_pages": [...],
"screenshot_requests": [...], "notes": "..."}.
"""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from core import agent_brain, checks, writer, parser_runtime, settings  # noqa: E402
from core.laya import fields_for  # noqa: E402


def load_job(turn):
    jd = os.path.dirname(os.path.abspath(turn))
    with open(os.path.join(jd, "samples", "index.json"), encoding="utf-8") as f:
        idx = json.load(f)
    pages = []
    for p in idx["pages"]:
        with open(os.path.join(jd, "samples", p["file"]), encoding="utf-8") as f:
            pages.append({"url": p["url"], "html": f.read(), "laya": p.get("laya") or {}, "conf": p.get("conf") or {}})
    return idx["page_type"], pages


def live_pages(key, have):
    """The key's pages on the running server, latest per URL, minus the URLs in have: the stored HTML (STORE_HTML) or
    else the fetch cache's copy (a record run; may be older than what the server saw), with Laya's output."""
    import gzip
    import httpx
    from core import fetcher
    base = os.environ.get("AP_BASE", "http://127.0.0.1:8077")
    rows = httpx.get(base + "/v1/requests", params={"key": key, "limit": 1000}, timeout=30).json().get("requests", [])
    out, seen = [], set(have)
    for r in rows:  # newest first
        path = os.path.join(settings.DATA, "html", f"{r['id']}.html.gz")
        if not os.path.exists(path):
            path = fetcher.cache_file(r["url"])
        if r["url"] in seen or not os.path.exists(path):
            continue
        seen.add(r["url"])
        d = httpx.get(f"{base}/v1/requests/{r['id']}", timeout=30).json()
        laya = (d.get("outputs") or {}).get("laya") or {}
        with gzip.open(path, "rt", encoding="utf-8") as f:
            out.append({"url": r["url"], "html": f.read(), "laya": laya.get("data") or {}, "conf": laya.get("confidence") or {}})
    return out


def short(v, n=60):
    s = json.dumps(v, ensure_ascii=False, default=str) if not isinstance(v, str) else v
    return s if len(s) <= n else s[: n - 1] + "…"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "pending":
        print(json.dumps(agent_brain.pending(), indent=1))
        return
    turn = os.path.abspath(args[0])
    if cmd == "show":
        for n in sorted(os.listdir(turn)):
            print(os.path.join(turn, n))
        print(os.path.join(os.path.dirname(turn), "samples"))
        return
    with open(args[1], encoding="utf-8") as f:
        data = json.load(f)
    page_type, pages = load_job(turn)
    if cmd == "test" and "--live" in args:
        with open(os.path.join(os.path.dirname(turn), "samples", "index.json"), encoding="utf-8") as f:
            key = json.load(f)["key"]
        more = live_pages(key, [p["url"] for p in pages])
        print(f"--live: {len(more)} more pages from the server")
        pages += more
    names = [x["name"] for x in fields_for(page_type)]
    probs = agent_brain.check_answer(data, set(names))
    if probs:
        print("SCHEMA PROBLEMS:\n  " + "\n  ".join(probs))
        if cmd == "answer":
            sys.exit(1)
    if cmd == "test":
        if not data.get("fields"):  # "keep the spec": test the latest spec handed over in an earlier turn of the job
            jd = os.path.dirname(turn)
            prev = sorted((os.path.join(jd, d, "response.json") for d in os.listdir(jd)
                           if os.path.exists(os.path.join(jd, d, "response.json"))), key=os.path.getmtime, reverse=True)
            for pth in prev:
                with open(pth, encoding="utf-8") as f:
                    old = json.load(f)
                if old.get("fields"):
                    print(f"fields: [] keeps the current spec: testing the one from {os.path.basename(os.path.dirname(pth))}\n")
                    data = {**data, "fields": old["fields"]}
                    break
        spec = writer.to_spec(data)
        try:
            parser_runtime.validate_spec_shape(spec, names)
        except parser_runtime.SpecError as e:
            sys.exit(f"SPEC ERROR: {e}")
        s = settings.get()
        outs = []
        for p in pages:
            try:
                outs.append(parser_runtime.run(spec, p["html"], p["url"])["data"])
            except Exception as e:
                outs.append({"_error": str(e)})
        print(f"{len(pages)} pages\n")
        for f in spec["fields"]:
            vals = [o.get(f) for o in outs]
            filled = sum(1 for v in vals if not checks.empty(v))
            distinct = len({json.dumps(v, sort_keys=True, default=str) for v in vals if not checks.empty(v)})
            laya_same = sum(1 for o, p in zip(outs, pages) if not checks.empty(o.get(f)) and not checks.empty(p["laya"].get(f))
                            and checks.agree_laya(spec["fields"][f].get("kind", "text"), o.get(f), p["laya"].get(f)))
            print(f"{f:15} filled {filled:2}/{len(pages)}  distinct {distinct:2}  same as Laya {laya_same:2}   e.g. "
                  + " | ".join(short(v, 40) for v in vals[:3]))
            srcs = spec["fields"][f].get("sources") or []
            if len(srcs) > 1:  # each source alone: a backup that never matches shows up as 0
                for i, src in enumerate(srcs):
                    # the other fields stay: rules across fields (old price above price) need them
                    sub = {**spec, "fields": {**spec["fields"], f: {**spec["fields"][f], "sources": [src]}}}
                    n = 0
                    for p in pages:
                        try:
                            n += not checks.empty(parser_runtime.run(sub, p["html"], p["url"])["data"].get(f))
                        except Exception:
                            pass
                    print(f"{'':17}source {i + 1} ({src.get('type')}) alone: {n}/{len(pages)}" + ("   <- never matches" if n == 0 else ""))
        print()
        rep = checks.validate(spec, pages, page_type, s)
        print(json.dumps({k: rep[k] for k in ("agreement", "judged", "coverage", "required", "conflicts", "why", "accepted")},
                         ensure_ascii=False, default=str, indent=1))
        print(f"{len(rep['failures'])} failures")
        for fl in rep["failures"][:80]:
            print("  failure:", short(fl, 600))
    elif cmd == "answer":
        tmp = os.path.join(turn, "response.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        shutil.move(tmp, os.path.join(turn, "response.json"))
        print("handed over:", os.path.join(turn, "response.json"))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
