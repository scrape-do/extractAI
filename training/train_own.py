"""Add a field of your own to a served extractAI model and fit it to your shops. One table in, one model folder out.

  extractai setup product                      the model you start from
  bash training/setup.sh                       PyTorch and Laya, in .venv
  .venv/bin/python training/train_own.py --table pages.csv --fields own_fields.json --out my-model
  mkdir -p ~/.extractai/own/product && cp -r my-model/. ~/.extractai/own/product/      then restart extractAI

pages.csv   one row per page: file (.html or .html.gz, relative to the table), url, then one column per field you know:
              the new field    its right value; empty when you do not know it; "-" when you know the page has none
                               (a value the page does not print teaches "none", the script checks that)
              any old field    (price, brand, sku, ...) optional, for the measuring: without it the page's own data is used
            optional column split: train or test. Without it whole shops go to test (--test-share)
The old fields need no labels: they are trained on the shipped model's own answers on your pages, so they stay as they
are. (The page's own data is a bad teacher: half the shops give their own name as the product's brand there.)
own_fields.json   the new field: name, question, pattern, markup, words (ai/own_fields.py explains it)

Steps: 1 rows: the questions the engine asks when it serves this model, the page's own data hidden, labels only where the
page shows the value; 2 answers of the shipped model on the test shops; 3 training, continuing the shipped model (Laya's
own trainer); 4 the same questions again; 5 a folder the engine loads: weights, own_fields.json, SHA256SUMS, report.json.
Run it inside a clone of extractAI (or --repo <clone>), on a machine with an NVIDIA card. Rows are kept in <out>-rows/, so a
second run with other settings starts at step 2."""
import argparse
import csv
import gzip
import hashlib
import json
import os
import random
import re
import shutil
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from urllib.parse import urlparse

PT = "ecommerce_product"
OLD = ("title", "price", "rating", "review_count", "brand", "sku")   # old fields the page's own data can check
SHOP = "[the shop's own name"   # the engine's mark on a brand option; as the "right" brand it is the shop's sloppy data


def host(url):
    return (urlparse(url).hostname or "").removeprefix("www.")


def fold(v):
    """Letters and digits only; a number without its leading zeros: UPC 012345678905 and EAN 0012345678905 are the same."""
    s = unicodedata.normalize("NFKD", str(v))
    s = re.sub(r"[\W_]+", "", "".join(c for c in s if not unicodedata.combining(c)).casefold())
    return s.lstrip("0") if s.isdigit() else s


UNSEEN = ("//script|//style|//noscript|//template|//textarea|//head|//select|//*[@hidden]|//*[contains(translate(@style,' ',''),'display:none')]"
          "|//*[contains(concat(' ',@class,' '),' hidden ') or contains(concat(' ',@class,' '),' hide ') or contains(concat(' ',@class,' '),' d-none ')]")


def shown(html, value):
    """Does a reader see this value on the page? As a whole: "12-345" inside "112-3456" is not it."""
    from lxml import html as lh
    doc = lh.fromstring(html)
    for e in doc.xpath(UNSEEN):
        if e.getparent() is not None:
            e.drop_tree()
    text = " ".join(doc.itertext())
    chars = [re.escape(c) for c in re.findall(r"[^\W_]", str(value).lstrip("0") if str(value).isdigit() else str(value))]
    return bool(chars) and re.search(r"(?<![^\W_])0*" + r"[\W_]{0,2}".join(chars) + r"(?![^\W_])", text, re.I) is not None


def read_html(path):
    op = gzip.open if path.endswith(".gz") else open
    with op(path, "rt", encoding="utf-8", errors="replace") as f:
        return re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f]", "", f.read())   # control characters stop the HTML parser


# ---------- 1. rows (worker processes) ----------
def start_worker(repo, env):
    os.environ.update(env)
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
    sys.path[:0] = [os.path.join(repo, "ai"), os.path.join(repo, "bench")]


def serving_marks(engine, qs, url):
    """The marks engine.pick_many adds after pick_questions (ai/make_train.py leaves them out)."""
    if engine.LIVE_OPTS & {"oldmain2", "ratescope", "shopname"}:
        import v21_marks
        qs = v21_marks.apply(qs, url, engine.LIVE_OPTS)
    if "shopdata" in engine.LIVE_OPTS:
        import brand_v22
        qs = brand_v22.apply(qs, url, engine.LIVE_OPTS)
    return qs


def build(r):
    try:
        import common   # bench/common.py: hide(), the visible and plausible checks
        import engine
        from candidates import Page, set_page_type, structured
        from eval import same
        raw, url = read_html(r["_path"]), r["url"]
        hidden = common.hide(raw)
        page = Page(hidden, url)
        page.raw_html = hidden
        engine._current_type = PT
        set_page_type(PT)
        fields = {f["name"]: f for f in engine.FIELDS[PT]}
        own = [n for n, f in fields.items() if f["kind"].startswith("own_")]
        asks = {}
        cache = {}
        for n, f in fields.items():
            if f.get("question") and f["kind"] != "bool":
                c = engine.field_candidates(page, f, list(fields.values()), cache)
                if c:
                    asks[n] = (f, c)
        qs = serving_marks(engine, engine.pick_questions(asks), url)
        # labels: the table's columns, else the page's own data where the page shows the value
        full = Page(raw, url)
        truth = {}
        for n in OLD:
            v = r.get(n)
            if v in (None, ""):
                v, _ = structured(full, fields[n])
            if v not in (None, ""):
                truth[n] = v
        task = {"url": url, "site_type": PT, "truth": truth, "hidden": hidden}
        common.clean_truth(task, visible_only=True)
        out = {"url": url, "split": r["split"], "state": engine.summary_state(page, url, chars=400), "questions": {}, "expected": {}, "right": {}, "own": {}}
        for n, v in task["truth"].items():
            if n in asks:
                ok = [f"c{i}" for i, c in enumerate(asks[n][1]) if same(c["value"], v)]
                if n == "brand" and any(SHOP in qs[n]["criteria"][o] for o in ok):
                    continue
                out["questions"][n], out["right"][n] = qs[n], ok
                if ok:
                    out["expected"][n] = ok[0]
            else:
                out["right"][n] = []
        for n in own:
            v = (r.get(n) or "").strip()
            if not v:
                continue
            ok = [f"c{i}" for i, c in enumerate(asks[n][1]) if fold(c["value"]) == fold(v)] if n in asks and v != "-" else []
            if v != "-" and not ok and not shown(hidden, v):
                v = "-"   # right for the product, but this page does not print it: the right answer is "none"
            out["own"][n] = {"truth": v, "asked": n in asks, "options": len(asks[n][1]) if n in asks else 0}
            out["right"][n] = ["none"] if v == "-" else ok
            if n in asks:
                out["questions"][n] = qs[n]
                if v == "-" or ok:
                    out["expected"][n] = out["right"][n][0]
        out["keep"] = {n: q for n, q in qs.items() if n not in own}
        out["keep_stock"] = {"state": engine.bool_state(page, url, ["in_stock"], None),
                             "questions": {"in_stock": {"type": "noul", "instructions": fields["in_stock"]["question"]}}}
        v, _ = structured(full, fields["in_stock"])
        if isinstance(v, bool):
            out["stock"] = {**out["keep_stock"], "expected": v}
        return out
    except Exception as e:   # a failed page is counted, never silent
        return {"url": r.get("url"), "error": f"{type(e).__name__}: {str(e)[:160]}"}


def make_rows(a, env, own, path):
    base = os.path.dirname(os.path.abspath(a.table))
    csv.field_size_limit(10 ** 8)
    with open(a.table, encoding="utf-8-sig", newline="") as f:
        table = list(csv.DictReader(f))
    for need in ("file", "url", own):
        if not table or need not in table[0]:
            sys.exit(f"{a.table} needs a column named {need}")
    for r in table:
        r["_path"] = os.path.join(base, r["file"])
        if not r.get("split"):
            r["split"] = "test" if int(hashlib.md5(("t" + host(r["url"])).encode()).hexdigest(), 16) % 100 < a.test_share * 100 else "train"
    missing = [r["file"] for r in table if not os.path.exists(r["_path"])]
    if missing:
        sys.exit(f"{len(missing)} of {len(table)} files are missing, for example {missing[0]}")
    both = {host(r["url"]) for r in table if r["split"] == "train"} & {host(r["url"]) for r in table if r["split"] == "test"}
    if both:
        sys.exit(f"{len(both)} shops are in train and in test, for example {sorted(both)[0]}: whole shops must go to one side")
    import multiprocessing as mp
    with mp.get_context("spawn").Pool(a.workers, start_worker, (os.path.abspath(a.repo), env)) as pool:
        rows = list(pool.imap(build, table, chunksize=8))
    bad = [r for r in rows if r.get("error")]
    for r in bad[:3]:
        print("  page failed:", r["url"], r["error"])
    if len(bad) > len(rows) / 5:
        sys.exit(f"{len(bad)} of {len(rows)} pages failed: fix that first")
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            if not r.get("error"):
                f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    return len(bad)


# ---------- 2 and 4. measuring ----------
def serve_rule(n, a, env, required):
    """What the engine does with an answer: a required field never stays empty, some optional ones take a likely option."""
    take = {k: float(v) for k, v in (x.split("=") for x in env.get("LAYA_TAKE_MIN", "").split(",") if "=" in x)}
    ch = a.get("choice")
    if ch and ch != "none":
        return ch
    probs = {k: v for k, v in (a.get("probabilities") or {}).items() if k != "none"}
    best = max(probs, key=probs.get) if probs else None
    if best and (n in required or probs[best] >= take.get(n, 2)):
        return best
    return "none"


def answer(model_dir, rows, max_len=1024):
    import laya
    import torch
    agent = laya.load(model_dir)
    out, t0 = [], time.time()
    for r in rows:
        a = {}
        if r["questions"]:
            x = agent.predict(r["state"], r["questions"], max_len=max_len)
            a = {n: {"choice": v.get("choice"), "confidence": v.get("confidence"), "probabilities": v.get("probabilities")} for n, v in x.get("answers", x).items()}
        if r.get("stock"):
            x = agent.predict(r["stock"]["state"], r["stock"]["questions"], max_len=max_len)
            a["in_stock"] = {"noul": x.get("answers", x)["in_stock"].get("noul")}
        out.append(a)
    del agent
    torch.cuda.empty_cache()
    return out, (time.time() - t0) / max(1, len(rows))


def shipped_answers(a, train, path):
    """The shipped model's own answers to --old-per-page old questions on every training page: what the old fields learn."""
    known = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    todo = []
    for r in train:
        if r["url"] not in known:
            pick = random.Random(r["url"]).sample(sorted(r["keep"]) + ["in_stock"], min(a.old_per_page, len(r["keep"]) + 1))
            todo.append({"url": r["url"], "state": r["state"], "questions": {n: r["keep"][n] for n in pick if n != "in_stock"}, "stock": r["keep_stock"] if "in_stock" in pick else None})
    if todo:
        for r, x in zip(todo, answer(a.base, todo)[0]):
            known[r["url"]] = {n: {"probabilities": v["probabilities"]} if "probabilities" in v else {"probabilities": {"true": v["noul"], "false": 1 - v["noul"]}} for n, v in x.items()}
        json.dump(known, open(path, "w", encoding="utf-8"))
    return known


def measure(rows, answers, env, own, required, shipped=None):
    c = Counter()
    for r, a, b in zip(rows, answers, shipped or [None] * len(rows)):
        for n in r["questions"] if b else ():
            if n != own:
                c["asked"] += 1
                c["as_before"] += serve_rule(n, a.get(n) or {}, env, required) == serve_rule(n, b.get(n) or {}, env, required)
        for n, ok in r["right"].items():
            got = serve_rule(n, a.get(n) or {}, env, required) if n in r["questions"] else "none"
            if n == own:
                shown = r["own"][own]["truth"] != "-"
                c["shown"] += shown
                c["absent"] += not shown
                c["absent_easy"] += not shown and not r["own"][own]["asked"]   # no option on the page: empty without a model
                c["shown_right"] += shown and got in ok
                c["shown_empty"] += shown and got == "none"
                c["shown_no_option"] += shown and not ok
                c["absent_right"] += not shown and got == "none"
                c["first_right"] += shown and "c0" in ok   # the simplest rule: take the first option
            else:
                c["old"] += 1
                c["old_right"] += got in ok
                c[f"old:{n}"] += 1
                c[f"old_right:{n}"] += got in ok
        if r.get("stock"):
            c["old:in_stock"] += 1
            c["old_right:in_stock"] += ((a["in_stock"]["noul"] or 0) >= 0.5) == r["stock"]["expected"]
    return dict(c)


def show(tag, m):
    p = lambda x, y: f"{m.get(x, 0)} of {m.get(y, 0)} ({100 * m.get(x, 0) / max(1, m.get(y, 0)):.1f}%)"   # noqa: E731
    print(f"{tag:28} new field right {p('shown_right', 'shown')} | correctly empty {p('absent_right', 'absent')} | old fields right {p('old_right', 'old')}"
          + (f" | same answer as the shipped model {p('as_before', 'asked')}" if m.get("asked") else ""), flush=True)


# ---------- main ----------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--table", required=True)
    ap.add_argument("--fields", required=True, help="own_fields.json")
    ap.add_argument("--base", default="", help="the model folder to start from (default: the installed product model)")
    ap.add_argument("--out", required=True, help="the new model folder")
    ap.add_argument("--repo", default=".", help="the clone of extractAI (default: this folder)")
    ap.add_argument("--rows", default="", help="where the rows are kept (default: <out>-rows)")
    ap.add_argument("--train-pages", type=int, default=0, help="use this many training pages (default: all)")
    ap.add_argument("--test-share", type=float, default=0.2, help="share of shops kept for the test when the table has no split column")
    ap.add_argument("--same-shop-pages", type=int, default=0, help="hold out this many pages of training shops as a second test")
    ap.add_argument("--old-answers", choices=("keep", "page"), default="keep", help="what the old fields learn: the shipped model's answers, or the page's own data")
    ap.add_argument("--old-per-page", type=int, default=3, help="old questions per training page (with keep)")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--micro-batch", type=int, default=0, help="questions the card reads at once (default: 16, or 8 on a card with less than 11 GB)")
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--encoder-lr", type=float, default=1e-5)
    ap.add_argument("--head-lr", type=float, default=5e-5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=min(16, os.cpu_count() or 4))
    ap.add_argument("--rows-only", action="store_true", help="stop after the rows (needs no graphics card)")
    a = ap.parse_args()
    t0, took = time.time(), {}
    a.repo = os.path.abspath(a.repo)
    spec = json.load(open(a.fields, encoding="utf-8"))
    own = spec["fields"][0]["name"]
    # the serving line of the product model, exactly as scripts/serve.py sets it
    cfg = json.load(open(os.path.join(a.repo, "models", "serving.json"), encoding="utf-8"))
    entry = next(m for m in (cfg["models"].values() if isinstance(cfg["models"], dict) else cfg["models"]) if m.get("page_type") == PT and m.get("kind") == "fields")
    env = {**(cfg.get("common_env") or {}), **entry["env"], "OWN_FIELDS": json.dumps({**spec, "page_type": PT})}
    a.base = a.base or os.path.join(os.environ.get("EXTRACTAI_MODELS") or os.path.join(os.environ.get("EXTRACTAI_HOME") or os.path.expanduser("~/.extractai"), "models"), entry["folder"])
    if not os.path.exists(os.path.join(a.base, "model.safetensors")):
        sys.exit(f"no model in {a.base}: install it with \"extractai setup --types product\", or pass --base <folder>")
    os.environ.update(env)

    rows_dir = a.rows or a.out.rstrip("/\\") + "-rows"
    os.makedirs(rows_dir, exist_ok=True)
    key = hashlib.md5((open(a.fields, encoding="utf-8").read() + open(a.table, encoding="utf-8").read() + json.dumps(env, sort_keys=True)).encode()).hexdigest()[:10]
    path = os.path.join(rows_dir, f"rows-{key}.jsonl")
    if not os.path.exists(path):
        failed = make_rows(a, env, own, path + ".part")
        os.replace(path + ".part", path)
        print(f"1 rows: {path}, {failed} pages failed", flush=True)
    rows = [json.loads(l) for l in open(path, encoding="utf-8")]
    took["rows"] = time.time() - t0
    test = [r for r in rows if r["split"] == "test"]
    train = [r for r in rows if r["split"] == "train"]
    order = lambda r: (hashlib.md5(("o" + host(r["url"])).encode()).hexdigest(), r["url"])   # noqa: E731  whole shops, in a fixed order
    train.sort(key=order)
    per_shop, same_test = defaultdict(list), []
    for r in train:
        per_shop[host(r["url"])].append(r)
    if a.same_shop_pages:
        for h in sorted(per_shop, key=lambda h: hashlib.md5(("s" + h).encode()).hexdigest()):
            if len(per_shop[h]) > 1 and len(same_test) < a.same_shop_pages:
                same_test.append(per_shop[h].pop())
        out_ids = {id(r) for r in same_test}
        train = [r for r in train if id(r) not in out_ids]
    if a.train_pages:
        train = train[: a.train_pages]
    shops = {host(r["url"]) for r in train}
    same_test = [r for r in same_test if host(r["url"]) in shops]
    n_own = Counter("shown" if r["own"].get(own, {}).get("truth") != "-" else "not shown" for r in train if r["own"].get(own))
    lines = []
    if a.old_answers == "page":
        lines += [{"state": r["state"], "questions": {n: r["questions"][n] for n in r["expected"]}, "expected": r["expected"]} for r in train if r["expected"]]
        lines += [{k: r["stock"][k] for k in ("state", "questions")} | {"expected": {"in_stock": r["stock"]["expected"]}} for r in train if r.get("stock")]
    elif not a.rows_only:
        t = time.time()
        keep = shipped_answers(a, train, os.path.join(rows_dir, f"shipped-{key}-{a.old_per_page}.json"))
        took["old answers"] = time.time() - t
        for r in train:
            old = {n: v for n, v in keep[r["url"]].items() if n != "in_stock"}
            new = {own: r["expected"][own]} if own in r["expected"] else {}
            if old or new:
                lines.append({"state": r["state"], "questions": {**{n: r["keep"][n] for n in old}, **{n: r["questions"][n] for n in new}}, "gold": old, "expected": new})
            if "in_stock" in keep[r["url"]]:
                lines.append({**r["keep_stock"], "gold": {"in_stock": keep[r["url"]]["in_stock"]}, "expected": {}})
    random.Random(a.seed).shuffle(lines)
    asked = Counter(n for x in lines for n in x["questions"])
    print(f"  {len(train)} training pages of {len(shops)} shops ({dict(n_own)}), questions {dict(asked)}; {len(test)} test pages of {len({host(r['url']) for r in test})} other shops", flush=True)
    if a.rows_only:
        return
    if not lines or not test:
        sys.exit("nothing to train on, or no test shops")

    required = {"title", "price", "brand", "sku"}   # ai/fields.py: required=True among the asked fields
    base_file = os.path.join(rows_dir, f"before-{key}.json")
    t = time.time()
    if os.path.exists(base_file):
        before = json.load(open(base_file, encoding="utf-8"))
    else:
        before = {"test": answer(a.base, test)[0]}
        json.dump(before, open(base_file, "w", encoding="utf-8"))
    took["before"] = time.time() - t
    res = {"before": measure(test, before["test"], env, own, required)}
    show("2 shipped model", res["before"])

    import importlib.metadata as md
    import torch
    from laya.train import TrainConfig, finetune
    if not a.micro_batch:   # an 8 GB card runs out of memory with 16. With 8 it does not, and the model comes out as good
        a.micro_batch = 16 if torch.cuda.is_available() and torch.cuda.get_device_properties(0).total_memory >= 11 * 2 ** 30 else 8
    os.makedirs(a.out, exist_ok=True)
    train_file = os.path.join(rows_dir, f"train-{key}-{len(train)}-{a.seed}.jsonl")
    with open(train_file, "w", encoding="utf-8") as f:
        for x in lines:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    conf = dict(epochs=a.epochs, loss="soft-ce", shuffle_options=("choice",), micro_batch=a.micro_batch, grad_accum=a.grad_accum,
                encoder_lr=a.encoder_lr, head_lr=a.head_lr, seed=a.seed, max_len=1024, head_max_len=512)
    t = time.time()
    summary = finetune(train_file, a.base, a.out, TrainConfig(**conf))
    took["training"] = time.time() - t
    peak = torch.cuda.max_memory_allocated() / 2 ** 30 if torch.cuda.is_available() else 0
    shutil.rmtree(os.path.join(a.out, "checkpoint_latest"), ignore_errors=True)   # a second full copy of the weights
    if os.path.exists(os.path.join(a.out, "questions.json")):
        os.remove(os.path.join(a.out, "questions.json"))   # sample questions: text of your pages

    t = time.time()
    after, per_page = answer(a.out, test)
    res["after"] = measure(test, after, env, own, required, before["test"])
    show("4 your model", res["after"])
    good = lambda m: m.get("shown_right", 0) + m.get("absent_right", 0)   # noqa: E731
    rule = res["after"].get("first_right", 0) + res["after"].get("absent_easy", 0)
    print(f"  the simplest rule, \"take the first option\", is right on {rule} of {res['after'].get('shown', 0) + res['after'].get('absent', 0)} pages, the shipped model on {good(res['before'])}, yours on {good(res['after'])}")
    if good(res["after"]) <= max(rule, good(res["before"])):
        print("  WARNING: your model is not better on your field than what you had without training. Check the labels first, then add pages.")
    if same_test:
        first = answer(a.base, same_test)[0]
        res["same_shops_before"] = measure(same_test, first, env, own, required)
        res["same_shops_after"] = measure(same_test, answer(a.out, same_test)[0], env, own, required, first)
        show("  trained shops, shipped", res["same_shops_before"])
        show("  trained shops, your model", res["same_shops_after"])
    took["after"] = time.time() - t
    json.dump({"test": after}, open(os.path.join(rows_dir, f"after-{os.path.basename(a.out.rstrip('/'))}.json"), "w", encoding="utf-8"))

    shutil.copy(a.fields, os.path.join(a.out, "own_fields.json"))
    report = {"field": own, "base": a.base, "train_pages": len(train), "train_shops": len(shops), "train_mix": dict(n_own), "questions": dict(asked),
              "test_pages": len(test), "settings": {k: (list(v) if isinstance(v, tuple) else v) for k, v in conf.items()}, "result": res,
              "train_items": summary.get("train_items"), "loss": summary.get("epoch_loss"), "seconds": {k: round(v) for k, v in took.items()},
              "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu", "peak_gb": round(peak, 1),
              "ms_per_page": round(1000 * per_page), "laya": md.version("laya"), "torch": torch.__version__, "serving_env": {k: v for k, v in env.items() if k != "OWN_FIELDS"}}
    json.dump(report, open(os.path.join(a.out, "report.json"), "w", encoding="utf-8"), indent=1)
    with open(os.path.join(a.out, "SHA256SUMS"), "w", encoding="utf-8", newline="\n") as f:
        for d, _, names in sorted(os.walk(a.out)):
            for n in sorted(names):
                if n != "SHA256SUMS":
                    p = os.path.join(d, n)
                    h = hashlib.sha256()
                    with open(p, "rb") as fh:
                        for b in iter(lambda: fh.read(1 << 20), b""):
                            h.update(b)
                    f.write(f"{h.hexdigest()}  {os.path.relpath(p, a.out).replace(os.sep, '/')}\n")
    print("  old fields one by one (right before -> right after, of):")
    for n in sorted(k[4:] for k in res["after"] if k.startswith("old:")):
        print(f"    {n:14} {res['before'].get('old_right:' + n, 0):5} -> {res['after'].get('old_right:' + n, 0):5}  of {res['after']['old:' + n]}")
    print(f"5 {a.out}: {round(time.time() - t0)} s in all, training {round(took['training'])} s, {report['train_items']} questions x {a.epochs}, {report['peak_gb']} GB of card memory")
    print(f"  use it: mkdir -p ~/.extractai/own/product && cp -r {a.out}/. ~/.extractai/own/product/   and restart extractAI")


if __name__ == "__main__":
    main()
