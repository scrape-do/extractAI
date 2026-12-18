"""Laya fine-tuning data from a corpus, in the exact question format the engine asks at runtime.

For every page whose own structured data gives the answers (and with that data HIDDEN from the input):
  - site type      choice over SITE_TYPES            expected = the declared type
  - field picks    choice over the page's candidates  expected = the candidate equal to the truth, else "none"
  - context check  yes/no per candidate               expected = true for the right one, false for up to 2 wrong ones
Split by HOST (no site in both train and test).  Output: <out>/train.jsonl, <out>/test.jsonl, <out>/stats.json

  python ai/make_train.py --corpus bigcorpus --out data/train
"""
import argparse
import hashlib
import json
import os
import random
import sys
from collections import Counter
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "bench"))
import common  # noqa: E402
from candidates import Page, dom_candidates  # noqa: E402
from eval import same  # noqa: E402
import engine  # noqa: E402


def host_bucket(url):
    h = (urlparse(url).hostname or "").removeprefix("www.")
    return int(hashlib.md5(h.encode()).hexdigest(), 16) % 10


def _flat(s):
    import re
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s))
    return re.sub(r"[\W_]+", "", "".join(c for c in s if not unicodedata.combining(c)).casefold())


def rows_for(task, rnd):
    url, st, truth = task["url"], task["site_type"], task["truth"]
    page = Page(task["hidden"], url)
    page.raw_html = task["hidden"]   # LIVE_OPTS datacodes reads the shop's product data in the scripts, which Page() drops
    out = []
    state, q = engine.classify_question(page, url)
    out.append({"state": state, "questions": {"site_type": q}, "expected": {"site_type": st}, "_kind": "type"})
    fields = {f["name"]: f for f in common.FIELDS.get(st, [])}
    asks, expected = {}, {}
    absent, missed = [], []   # questions taught "none": the labels hold no such field / the label is not among the options
    # MARKUP_OPTS=1: task["markup"] = {field: the value the page's own data gives}; it joins the options, as at serving time
    mk = (task.get("markup") or {}) if os.environ.get("MARKUP_OPTS") in ("1", "2") else {}
    span_cache = {}  # same candidate set as the engine at runtime: our finders + span extractor
    for name, value in truth.items():
        f = fields.get(name)
        if not f or not f.get("question") or f["kind"] == "bool":
            continue   # yes/no fields are asked below, as the engine asks them (never as a choice: 27 Nov, MARKUP_OPTS gave them one option)
        cands = engine.field_candidates(page, f, list(fields.values()), span_cache)
        if name in mk:
            cands = engine.with_markup_option(cands, mk[name], None, page, f)
        if not cands:
            continue
        hit = None
        if os.environ.get("EXACT_FIRST") == "1" and isinstance(value, str):
            # the option that IS the label before one that only holds it ("Endura" before "Marke Endura"): `same` takes
            # the first option the label is part of, and that taught the model to return values with a label attached
            key = _flat(value)
            hit = next((i for i, c in enumerate(cands) if isinstance(c["value"], str) and _flat(c["value"]) == key), None)
        if hit is None:
            hit = next((i for i, c in enumerate(cands) if same(c["value"], value)), None)
        drop = os.environ.get("DROP_NONE_MISS", "1")  # "2": also for optional fields (rows with labels read off the page)
        if hit is None and (f.get("required") or drop == "2") and drop != "0":
            continue  # the page has this field but our finders missed it: "none" would teach Laya to leave it empty
        asks[name] = (f, cands)
        expected[name] = f"c{hit}" if hit is not None else "none"
        if hit is None:
            missed.append(name)
    # ABSENT_NONE=<fields> (27 Nov 2026): a field the labels do not hold at all is asked with the answer "none", so the
    # model learns to leave it empty. Only for labels read off the visible page (training/teacher_labels.py): there an
    # empty old price or review count means the page prints none (95-98% on the screenshot-keyed design pages).
    # a task can name its own fields (task["absent_none"]): labels from a reader of the page's screenshot are
    # trusted on more fields than the rule-made ones
    for name in (task.get("absent_none") if task.get("absent_none") is not None
                 else filter(None, os.environ.get("ABSENT_NONE", "").split(","))):
        f = fields.get(name)
        if f and f.get("question") and name not in truth and name not in asks:
            cands = engine.field_candidates(page, f, list(fields.values()), span_cache)
            if name in mk:
                cands = engine.with_markup_option(cands, mk[name], None, page, f)
            if cands:
                asks[name] = (f, cands)
                expected[name] = "none"
                absent.append(name)
    if asks:
        out.append({"state": engine.summary_state(page, url, chars=400), "questions": engine.pick_questions(asks),
                    "expected": expected, "_kind": "pick"})
        if os.environ.get("ROW_MARKS") == "1":  # for training/teacher_rows.py, which writes two variants and removes the marks
            out[-1]["_absent"], out[-1]["_miss"] = absent, missed
    # yes/no fields (availability), asked exactly as the engine asks them
    bools = {n: f for n, f in fields.items() if f["kind"] == "bool" and f.get("question") and isinstance(truth.get(n), bool)}
    if bools:
        st_b = engine.bool_state(page, url, list(bools), {n: mk[n] for n in bools if n in mk} or None)
        out.append({"state": st_b, "questions": {n: {"type": "noul", "instructions": f["question"]} for n, f in bools.items()},
                    "expected": {n: truth[n] for n in bools}, "_kind": "pick"})
    # context check: the right value -> true, wrong candidates -> false
    vq, ve = {}, {}
    for name, (f, cands) in asks.items():
        what = (f.get("question") or name).rstrip("?")
        for i, c in enumerate(cands):
            right = expected[name] == f"c{i}"
            if not right and rnd.random() > 2 / max(len(cands), 2):
                continue
            qid = f"{name}_{i}"
            ev = engine._evidence(page, c["value"]) or "(value not found in visible text)"
            vq[qid] = {"type": "noul", "instructions": f"For this {st.replace('_', ' ')} page: is '{engine._fmt(c['value'])[:80]}' the answer to: {what[0].lower() + what[1:]}? Evidence: {ev[:160]}"}
            ve[qid] = right
    if vq:
        out.append({"state": {"url": url, "title": page.title_tag[:150], "page_type": st}, "questions": vq, "expected": ve, "_kind": "verify"})
    return out


def _rows_job(job):
    task, split = job
    try:
        import torch
        torch.set_num_threads(4)
        import zlib
        for attempt in range(2):  # a shared GPU can run out of memory on one long page: free the cache, try once more
            try:
                rows = rows_for(task, random.Random(zlib.crc32(task["url"].encode())))
                kinds = os.environ.get("ROW_KINDS")  # e.g. "pick" for a specialist whose page type the customer gives
                return split, [r for r in rows if not kinds or r["_kind"] in kinds.split(",")]
            except torch.cuda.OutOfMemoryError:
                torch.cuda.empty_cache()
                if attempt:
                    raise
    except Exception as e:
        # never silent: a failed page loses its rows, and the count of these lines says how many
        print(f"ROWS-FAILED {task.get('url', '')[:90]} {type(e).__name__}: {str(e)[:120]}", file=sys.stderr, flush=True)
        return split, []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--bucket", default="", help="host split for training, e.g. !0/7")
    ap.add_argument("--corpus", default="")
    ap.add_argument("--dump-tasks", default="", help="label the corpus, write the training tasks (jsonl) and exit")
    ap.add_argument("--tasks", default="", help="read labelled tasks written by --dump-tasks instead of labelling the corpus")
    ap.add_argument("--out", default=os.path.join(HERE, "..", "data", "train"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--exclude-tasks", default="", help="tasks jsonl whose HOSTS must never appear in training (the shared test set)")
    ap.add_argument("--exclude-only", default="", help="tasks jsonl whose hosts stay out of training but not in test.jsonl (the dev set)")
    ap.add_argument("--only-type", default="", help="keep only tasks of these page types (a specialist), e.g. ecommerce_product")
    ap.add_argument("--kinds", default="", help="row kinds to keep: type,pick,verify (default all); a specialist uses pick")
    args = ap.parse_args()
    if args.kinds:
        os.environ["ROW_KINDS"] = args.kinds  # read by the (spawned) row workers
    os.makedirs(args.out, exist_ok=True)
    rnd = random.Random(3)
    if args.tasks:
        tasks = [json.loads(l) for p in args.tasks.split(",") for l in open(p, encoding="utf-8")]
        dropped = sum(common.clean_truth(t) for t in tasks)  # implausible labels (a breadcrumb as the address)
        print(f"{len(tasks)} tasks read; {dropped} implausible labels dropped", flush=True)
    else:
        tasks = common.load_tasks(args.corpus, args.limit, need_fields=False, bucket=args.bucket)
    if args.only_type:
        keep = set(args.only_type.split(","))
        before = len(tasks)
        tasks = [t for t in tasks if t.get("site_type") in keep]
        print(f"kept {len(tasks)} of {before} tasks of type {args.only_type}", flush=True)
    held_out = set()
    test_files = [p for p in args.exclude_tasks.split(",") if p]  # one or more held-out test sets
    for p in test_files + [p for p in args.exclude_only.split(",") if p]:
        for l in open(p, encoding="utf-8"):
            held_out.add((urlparse(json.loads(l)["url"]).hostname or "").removeprefix("www."))
    if test_files:
        before = len(tasks)
        tasks = [t for t in tasks if (urlparse(t["url"]).hostname or "").removeprefix("www.") not in held_out]
        print(f"excluded {before - len(tasks)} pages from {len(held_out)} test-set hosts", flush=True)
    if args.dump_tasks:
        with open(args.dump_tasks, "w", encoding="utf-8") as f:
            for t in tasks:
                f.write(json.dumps(t, ensure_ascii=False, default=str) + "\n")
        print(f"wrote {len(tasks)} training tasks to {args.dump_tasks}", flush=True)
        return
    counts = Counter()
    jobs = [(t, "test" if (not held_out and host_bucket(t["url"]) == 0) else "train") for t in tasks]
    for p in test_files:  # the held-out test sets' own pages become test.jsonl
        jobs += [(t, "test") for t in map(json.loads, open(p, encoding="utf-8"))
                 if not args.only_type or t.get("site_type") in args.only_type.split(",")]
    with open(os.path.join(args.out, "train.jsonl"), "w", encoding="utf-8") as tr, open(os.path.join(args.out, "test.jsonl"), "w", encoding="utf-8") as te:
        if args.workers > 1:  # each worker loads its own span model on the GPU
            import multiprocessing as mp
            with mp.get_context("spawn").Pool(args.workers) as pool:
                results = pool.imap(_rows_job, jobs, chunksize=4)
                for split, rows in results:
                    for r in rows:
                        counts[(split, r.pop("_kind"))] += 1
                        (te if split == "test" else tr).write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
        else:
            for job in jobs:
                split, rows = _rows_job(job)
                for r in rows:
                    counts[(split, r.pop("_kind"))] += 1
                    (te if split == "test" else tr).write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    stats = {f"{k[0]}:{k[1]}": v for k, v in sorted(counts.items())}
    stats["pages"] = len(tasks)
    json.dump(stats, open(os.path.join(args.out, "stats.json"), "w"), indent=1)
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
