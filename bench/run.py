"""Bake-off runner: the same tasks and scoring for every model.

  python bench/run.py --backend laya    --corpus ../corpus --limit 2000
  python bench/run.py --backend gliner2 --model fastino/gliner2.5-multi-v1
  python bench/run.py --backend llm     --model Qwen/Qwen3.5-4B --base-url http://127.0.0.1:8000/v1 --concurrency 16
      (llm = any OpenAI-compatible server: vLLM, SGLang, llama.cpp, Ollama)

Writes bench/results/<backend>-<model>.json (summary) and .jsonl (per page). Prints the summary.
"""
import argparse
import asyncio
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
from common import Page, SITE_TYPES, engine  # noqa: E402

RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
# BENCH_MARKUP=1: parse the page as served (task "raw", JSON-LD/meta kept) and let the engine read it, like USE_MARKUP
MARKUP = os.environ.get("BENCH_MARKUP") == "1"


def _html(t):
    return t["raw"] if MARKUP else t["hidden"]


# ---------------- Laya (our engine, structured data hidden) ----------------
def run_laya(tasks, args):
    engine.router()  # load weights before timing
    if tasks:
        engine.parse(_html(tasks[0]), tasks[0]["url"], hide_structured=not MARKUP)
    preds = []
    for t in tasks:
        t0 = time.time()
        try:
            r = engine.parse(_html(t), t["url"], hide_structured=not MARKUP, verify=args.context)
            preds.append({"site_type": r["site_type"], "site_confidence": r.get("site_confidence"), "fields": r["data"],
                          "source": r.get("source"), "ms": int((time.time() - t0) * 1000)})
        except Exception as e:
            preds.append({"error": str(e)[:200], "ms": int((time.time() - t0) * 1000)})
    return preds


def _laya_worker(chunk_and_flags):
    chunk, context, threads = chunk_and_flags
    import torch
    torch.set_num_threads(threads)  # without a cap every worker grabs all cores and they thrash
    engine.router()
    out = []
    for t in chunk:
        t0 = time.time()
        try:
            r = engine.parse(_html(t), t["url"], hide_structured=not MARKUP, verify=context)
            # source carries each field's confidence ("laya:0.87"): precision at a confidence threshold needs it
            out.append({"site_type": r["site_type"], "site_confidence": r.get("site_confidence"), "fields": r["data"],
                        "source": r.get("source"), "ms": int((time.time() - t0) * 1000)})
        except Exception as e:
            out.append({"error": str(e)[:200], "ms": int((time.time() - t0) * 1000)})
    return out


def run_laya_parallel(tasks, args):
    """N worker processes, each with its own model copy: measures throughput (pages/s) the way a server would run."""
    import multiprocessing as mp
    n = args.workers
    chunks = [tasks[i::n] for i in range(n)]
    ctx = mp.get_context("spawn")
    with ctx.Pool(n) as pool:
        threads = max(1, (os.cpu_count() or 8) // n // 2)
        warm = pool.map(_laya_worker, [([tasks[0]], False, threads)] * n)  # load models in every worker before timing
        t0 = time.time()
        parts = pool.map(_laya_worker, [(c, args.context, threads) for c in chunks])
        args._wall = time.time() - t0
    preds = [None] * len(tasks)
    for i, part in enumerate(parts):
        for j, p in enumerate(part):
            preds[i + j * n] = p
    return preds


# ---------------- GLiNER2 (encoder: classification + span extraction) ----------------
LABELS = {"title": "main title / product or item name", "price": "current price", "rating": "average star rating",
          "review_count": "number of reviews or ratings", "brand": "brand", "author": "author", "published": "publication date",
          "address": "street address", "company": "hiring company", "location": "job location", "salary": "salary",
          "phone": "phone number", "bedrooms": "number of bedrooms", "bathrooms": "number of bathrooms", "area": "floor area",
          "mileage": "mileage", "year": "model year", "servings": "servings", "total_time": "total time",
          "start_date": "event start date", "venue": "venue", "organizer": "organizer", "creator": "creator / director / author",
          "release_date": "release date", "provider": "course provider", "duration": "duration", "sku": "product code / SKU",
          "dealer": "dealer / seller", "date_posted": "date posted", "version": "latest version", "change_percent": "percentage change"}


def run_gliner2(tasks, args):
    from gliner2 import AutoExtractor
    model = AutoExtractor.from_pretrained(args.model, map_location="cuda")
    from candidates import PARSERS
    preds = []
    for t in tasks:
        t0 = time.time()
        try:
            page = Page(t["hidden"], t["url"])
            text = (page.title_tag + "\n" + page.text(args.max_chars))
            cls = model.classify_text(text[:4000], {"page_type": list(SITE_TYPES)})
            st = cls.get("page_type") if isinstance(cls, dict) else None
            if isinstance(st, list):
                st = st[0] if st else None
            if isinstance(st, dict):
                st = st.get("label")
            names = [f["name"] for f in common.FIELDS.get(st, []) if f["name"] in LABELS] or list(LABELS)
            ents = model.extract_entities(text, [LABELS[n] for n in names])
            ents = ents.get("entities", ents) if isinstance(ents, dict) else {}
            fields = {}
            for n in names:
                v = ents.get(LABELS[n])
                v = v[0] if isinstance(v, list) and v else v
                if isinstance(v, dict):
                    v = v.get("text")
                if v is None:
                    continue
                kind = common.all_fields().get(n, {}).get("kind")
                parsed = PARSERS[kind](v) if kind in PARSERS else None
                fields[n] = (parsed.get("value") if isinstance(parsed, dict) else parsed) if parsed is not None else v
            preds.append({"site_type": st, "fields": fields, "ms": int((time.time() - t0) * 1000)})
        except Exception as e:
            preds.append({"error": str(e)[:200], "ms": int((time.time() - t0) * 1000)})
    return preds


# ---------------- any LLM behind an OpenAI-compatible server ----------------
def llm_schema():
    props = {}
    for n, f in common.all_fields().items():
        props[n] = {"type": ["number", "null"]} if f["kind"] in common.NUMERIC else {"type": ["string", "null"]}
    return {"type": "object", "properties": {"page_type": {"type": "string", "enum": list(SITE_TYPES)}, "fields": {"type": "object", "properties": props, "additionalProperties": False}},
            "required": ["page_type", "fields"], "additionalProperties": False}


SYSTEM = ("You read one web page and return JSON. page_type: the kind of page, from the list. fields: only the fields this page "
          "actually shows, copied from the page; omit the rest. Numbers are plain numbers (no currency symbols). Output compact one-line JSON, values short (no descriptions). No explanations.")


async def run_llm_async(tasks, args):
    import aiohttp
    schema = llm_schema()
    sem = asyncio.Semaphore(args.concurrency)
    preds = [None] * len(tasks)
    types = ", ".join(SITE_TYPES)

    async def one(i, t, session):
        async with sem:
            page = Page(t["hidden"], t["url"])
            user = f"URL: {t['url']}\nTITLE: {page.title_tag}\npage_type options: {types}\n\nPAGE:\n{page.text(args.max_chars)}"
            body = {"model": args.model, "temperature": 0, "max_tokens": args.max_tokens,
                    "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                    "response_format": {"type": "json_schema", "json_schema": {"name": "page", "schema": schema}},
                    "chat_template_kwargs": {"enable_thinking": False}}
            t0 = time.time()
            try:
                async with session.post(f"{args.base_url}/chat/completions", json=body, timeout=aiohttp.ClientTimeout(total=300)) as r:
                    j = await r.json()
                txt = j["choices"][0]["message"]["content"]
                out = json.loads(re.sub(r"^```(?:json)?|```$", "", txt.strip()))
                fields = {k: v for k, v in (out.get("fields") or {}).items() if v not in (None, "")}
                preds[i] = {"site_type": out.get("page_type"), "fields": fields, "ms": int((time.time() - t0) * 1000),
                            "out_tokens": j.get("usage", {}).get("completion_tokens"), "in_tokens": j.get("usage", {}).get("prompt_tokens")}
            except Exception as e:
                preds[i] = {"error": str(e)[:200], "ms": int((time.time() - t0) * 1000)}

    async with aiohttp.ClientSession() as session:
        await asyncio.gather(*[one(i, t, session) for i, t in enumerate(tasks)])
    return preds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="laya", choices=["laya", "gliner2", "llm"])
    ap.add_argument("--model", default="laya")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    ap.add_argument("--corpus", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "corpus"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--max-chars", type=int, default=6000, help="page text given to text models")
    ap.add_argument("--max-tokens", type=int, default=400)
    ap.add_argument("--context", action="store_true", help="laya: AI + context check")
    ap.add_argument("--gpu-price", type=float, default=0.0, help="$/h of this GPU, for cost per 1k pages")
    ap.add_argument("--tag", default="")
    ap.add_argument("--workers", type=int, default=1, help="laya: parallel worker processes (throughput)")
    ap.add_argument("--tasks", default="", help="load prepared tasks (jsonl) instead of labelling a corpus")
    ap.add_argument("--dump-tasks", default="", help="label the corpus, write tasks jsonl, exit")
    ap.add_argument("--bucket", default="", help="host split, e.g. 0/7 (test hosts) or !0/7")
    args = ap.parse_args()

    t0 = time.time()
    if args.tasks:
        tasks = [json.loads(l) for l in open(args.tasks, encoding="utf-8")][: args.limit or None]
    else:
        tasks = common.load_tasks(args.corpus, args.limit, bucket=args.bucket)
    if args.dump_tasks:
        with open(args.dump_tasks, "w", encoding="utf-8") as f:
            for t in tasks:
                f.write(json.dumps(t, ensure_ascii=False, default=str) + "\n")
        print(f"wrote {len(tasks)} tasks to {args.dump_tasks}")
        return
    print(f"{len(tasks)} tasks loaded in {time.time() - t0:.0f}s", flush=True)
    with common.GpuSampler() as gpu:
        t1 = time.time()
        if args.backend == "laya" and args.workers > 1:
            preds = run_laya_parallel(tasks, args)
        elif args.backend == "laya":
            preds = run_laya(tasks, args)
        elif args.backend == "gliner2":
            preds = run_gliner2(tasks, args)
        else:
            preds = asyncio.run(run_llm_async(tasks, args))
        wall = getattr(args, "_wall", None) or (time.time() - t1)
    name = f"{args.backend}-{args.model.replace('/', '_')}{'-context' if args.context else ''}{('-' + args.tag) if args.tag else ''}"
    summary = common.score(tasks, preds, wall, gpu, {"run": name, "backend": args.backend, "model": args.model, "concurrency": args.concurrency})
    if args.gpu_price and summary["throughput_pages_s"]:
        summary["usd_per_1k_pages"] = round(args.gpu_price / 3600 / summary["throughput_pages_s"] * 1000, 4)
    os.makedirs(RESULTS, exist_ok=True)
    json.dump(summary, open(os.path.join(RESULTS, name + ".json"), "w"), indent=1)
    with open(os.path.join(RESULTS, name + ".jsonl"), "w", encoding="utf-8") as f:
        for t, p in zip(tasks, preds):
            f.write(json.dumps({"url": t["url"], "type": t["site_type"], "truth": t["truth"], "pred": p}, default=str) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_field"}, indent=1))


if __name__ == "__main__":
    main()
