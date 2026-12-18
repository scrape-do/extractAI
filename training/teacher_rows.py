"""Training rows whose answers are read off the page by rules (round product-v10, 27 Nov 2026).

For every training page: the stored HTML is read again, the markup's labels are replaced by training/teacher_labels.py
(the rules of ai/fix_price.py, fix_codes.py, fix_stock.py and brand_read.py, which until now ran after the model), and
the questions are built by ai/make_train.py exactly as the engine asks them, with this file's ROW_ENV:
  BRAND_OPTS=2       brand options without a name list (ai/brand_read.options_live)
  STOCK_EVIDENCE=1   the availability question sees what ai/stock_read.py reads off the page
Two row files are written, because "leave it empty" can be taught in two ways and both are trained:
  <rows-out>         variant A: an old price, review count or product code the page-read labels do not hold is asked
                     with the answer "none" (ABSENT_NONE); a label that is not among the options is not asked at all
  <rows-out>.b       variant B, as every earlier round: "none" is taught only where a label is not among the options
                     of an optional field; a field without a label is not asked
A model trained on these rows is served with BRAND_OPTS=2 STOCK_EVIDENCE=1 and with READ_FIXES off: the rules are in
its training, not behind it.
Step 7 (TEACHER_ROW_ENV="MARKUP_OPTS=1"): on a random half of the pages each question also holds the value the page's
own data gives for the field, marked as such; such a model is served with MARKUP_OPTS=1 as well. Rules only: no model output writes or filters a label.

  python training/teacher_rows.py build --split <round>/work/split.jsonl --rows-out new_only_t.jsonl [--only-urls rows.jsonl]
  python training/teacher_rows.py build --old-rows old_rebuilt.jsonl --rows-out old_t.jsonl      (prod-v5's stored pages)
  python training/teacher_rows.py offered --tasks fresh2_raw.jsonl --gold gold_fresh2.jsonl      (design sets only)
"""
import argparse
import collections
import json
import os
import random
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lib  # noqa: E402

ROW_ENV = {"SPANS": "0", "CAND_MODE": "elements", "CAND_K": "10", "PRODUCT_EXTRA_LABELS": "1", "REQUIRED_FILL": "1",
           "PRICE_CUR_EXT": "1", "BRAND_RANK": "1", "PYTHONUTF8": "1", "ROW_KINDS": "pick",
           "BRAND_OPTS": "2", "STOCK_EVIDENCE": "1", "DROP_NONE_MISS": "1", "ABSENT_NONE": "original_price,review_count,sku",
           "ROW_MARKS": "1"}
for _kv in os.environ.get("TEACHER_ROW_ENV", "").split(","):   # a variant, e.g. TEACHER_ROW_ENV="BRAND_OPTS=1,STOCK_EVIDENCE=0"
    if "=" in _kv:
        ROW_ENV.__setitem__(*_kv.split("=", 1))
PAGE_TYPE = "ecommerce_product"
_W = {}


def _setup(labeler=False):
    if not _W:
        for k, v in ROW_ENV.items():
            os.environ[k] = v
        lib.add_paths()
        import teacher_labels
        teacher_labels.ROW_ENV.update({k: v for k, v in ROW_ENV.items() if k in teacher_labels.ROW_ENV})
        import brand_rerow
        brand_rerow.ROW_ENV["BRAND_OPTS"] = ROW_ENV["BRAND_OPTS"]
        teacher_labels._setup()
        for k, v in ROW_ENV.items():   # brand_rerow's own setup wrote its switches: this file's are the ones that count
            os.environ[k] = v
        import build_dataset as bd
        import cand_modes
        import common
        import engine
        import make_train
        import spans
        spans.ENABLED = False
        cand_modes.MODE, cand_modes.K = "elements", int(ROW_ENV["CAND_K"])
        assert cand_modes.BRAND_OPTS_LIVE == (ROW_ENV["BRAND_OPTS"] in ("2", "3", "4")) and cand_modes.BRAND_OPTS_WIDE == (ROW_ENV["BRAND_OPTS"] in ("3", "4")), "BRAND_OPTS did not reach ai/cand_modes.py"
        assert engine.STOCK_EVIDENCE == (ROW_ENV["STOCK_EVIDENCE"] in ("1", "2")), "STOCK_EVIDENCE did not reach ai/engine.py"
        import candidates
        assert engine.MARKUP_OPTS == (ROW_ENV.get("MARKUP_OPTS") in ("1", "2")), "MARKUP_OPTS did not reach ai/engine.py"
        _W.update(bd=bd, common=common, make_train=make_train, teacher=teacher_labels.teacher, engine=engine,
                  Page=candidates.Page, structured=candidates.structured)
    if labeler and "lab" not in _W:
        _W["lab"] = _W["bd"].Labeler(PAGE_TYPE, {"markup"}, os.path.join(lib.AUTOPARSER, "data"))


VLM_FIELDS = ("title", "price", "original_price", "in_stock", "brand", "sku", "rating", "review_count")
VLM_ABSENT = ["original_price", "review_count", "sku", "rating"]


def merge_vlm(answer, rules):
    """Labels of a page that an open vision model has read from its screenshots (step 9): the model's value where it
    gives one; where it gives none: no old price, product code or rating (it sees the page: the page shows none), a
    review count only when the rules read a printed zero, and the rule-made label for title, price, stock and brand.
    -> (labels, notes)"""
    from score_gold import gold_value
    out, notes = dict(rules), {}
    for f in VLM_FIELDS:
        v = gold_value(answer, f)
        if isinstance(v, str):
            v = v.strip() or None
        if v is not None:
            if out.get(f) != v:
                notes[f] = "screenshot reader"
            out[f] = v
        elif f in ("original_price", "sku", "rating") or (f == "review_count" and rules.get(f) != 0):
            if f in out:
                notes[f] = "screenshot reader: none shown"
            out.pop(f, None)
    return out, notes


def rows_of(url, raw, truth, vlm=None):
    """-> (rows, notes): the pick rows of one page with rule-made labels, or (vlm: the answer of the screenshot reader
    for this page) with merge_vlm's labels."""
    hidden = _W["common"].hide(raw)
    labels, notes = _W["teacher"](raw, hidden, url, truth)
    task = {"url": url, "site_type": PAGE_TYPE, "truth": labels, "hidden": hidden}
    if vlm is not None:
        task["truth"], notes = merge_vlm(vlm, labels)
        task["absent_none"] = VLM_ABSENT
    if ROW_ENV.get("MARKUP_OPTS") in ("1", "2") and zlib.crc32(url.encode()) % 2 == 0:
        # step 7: on a random half of the pages the model is shown what the page's own data says, as the engine will
        page_raw = _W["Page"](raw, url)
        task["markup"] = {}
        for f in _W["common"].FIELDS[PAGE_TYPE]:
            if f["name"] in _W["engine"].BOTH_FIELDS:
                v = _W["structured"](page_raw, f)[0]
                if v is not None:
                    task["markup"][f["name"]] = v
    rows = _W["make_train"].rows_for(task, random.Random(zlib.crc32(url.encode())))
    out = []
    for r in rows:
        if r.pop("_kind") == "pick":
            out.append(r)
    return out, notes


def variants(r):
    """One built row -> (variant A, variant B); either may be None when no question is left."""
    absent, miss = set(r.pop("_absent", [])), set(r.pop("_miss", []))

    def without(drop):
        q = {k: v for k, v in r["questions"].items() if k not in drop}
        return {**r, "questions": q, "expected": {k: r["expected"][k] for k in q}} if q else None
    return without(miss), without(absent)


def page_job(job):
    url, path, truth = job[:3]
    vlm = job[3] if len(job) > 3 else None
    try:
        _setup(labeler=truth is None)
        raw = _W["bd"].read_html(path)
        if truth is None:   # a prod-v5 page: today's labeller on its stored html, as training/seed_round.py cmd_old does
            lab = _W["lab"]
            mk, _src, why = lab.markup(url, path)
            truth, srcs = {}, {}
            if not why:
                truth, srcs, _conf = lab.merge({"markup": mk})
            if truth:
                task = {"url": url, "site_type": PAGE_TYPE, "truth": truth, "label_sources": {k: list(v) for k, v in srcs.items()},
                        "hidden": _W["common"].hide(raw)}
                _W["common"].clean_truth(task, visible_only=True)
                truth = task["truth"]
            if not truth and vlm is None:   # with a screenshot answer the page does not need the markup's labels
                return url, [], {"_skip": f"markup: {why}" if why else "no label left"}
        rows, notes = rows_of(url, raw, truth or {}, vlm)
        return url, rows, notes
    except Exception as e:  # never silent: the page loses its rows and is counted
        return url, [], {"_error": f"{type(e).__name__}: {str(e)[:100]}"}


def cmd_build(a):
    import multiprocessing as mp
    jobs, only = [], None
    if a.only_urls:
        only = {json.loads(l)["state"]["url"] for l in open(a.only_urls, encoding="utf-8")}
    if a.split:
        for sp in a.split.split(","):
            for p in lib.read_jsonl(sp):
                if p.get("split") == "train" and (only is None or p["url"] in only):
                    jobs.append((p["url"], p["path"], p.get("truth") or {}))
    if a.old_rows:
        corp = {}
        for cdir in a.corpora.split(","):
            for r in lib.read_jsonl(os.path.join(cdir, "manifest.jsonl")):
                if r.get("ok") and r.get("file") and r["url"] not in corp:
                    corp[r["url"]] = os.path.join(cdir, "html", r["file"])
        seen = set()
        for l in open(a.old_rows, encoding="utf-8"):
            u = json.loads(l)["state"]["url"]
            if u not in seen and u in corp and os.path.exists(corp[u]):
                jobs.append((u, corp[u], None))
            seen.add(u)
        print(f"{len(seen)} pages in {a.old_rows}, {len(jobs)} with stored html", flush=True)
    if a.vlm_pages:
        # step 9: the pages an open vision model has answered (work/vlm_train/answers/NNNNNN.json, the answer-key schema)
        truths = {}
        for sp in filter(None, a.vlm_split.split(",")):
            for p in lib.read_jsonl(sp):
                if p.get("split") == "train":
                    truths[p["url"]] = p.get("truth") or {}
        n_ans = n_bad = n_notprod = 0
        for p in lib.read_jsonl(a.vlm_pages):
            fn = os.path.join(a.vlm_answers, f"{p['n']:06d}.json")
            if not os.path.exists(fn) or (a.vlm_max_n and p["n"] > a.vlm_max_n):
                continue
            try:
                ans = json.load(open(fn, encoding="utf-8"))
            except ValueError:
                n_bad += 1
                continue
            if not isinstance(ans, dict) or not ans.get("page_ok"):
                n_notprod += 1
                continue
            n_ans += 1
            jobs.append((p["url"], p["path"], truths.get(p["url"]) if p["set"] != "old" else None, ans))
        print(f"{n_ans} pages with a screenshot answer ({n_bad} unreadable answers, {n_notprod} called not a product page: left out)", flush=True)
    if a.limit:
        jobs = jobs[:a.limit]
    print(f"{len(jobs)} pages to read", flush=True)
    t0, n_rows, st = time.time(), 0, collections.Counter()
    notes_n, exp = collections.Counter(), collections.Counter()
    lines, lines_b = [], []
    with mp.get_context("spawn").Pool(a.workers) as pool:
        for i, (url, rows, notes) in enumerate(pool.imap_unordered(page_job, jobs, chunksize=8), 1):
            if "_error" in notes:
                st["error: " + notes["_error"].split(":")[0]] += 1
            elif "_skip" in notes:
                st["skipped: " + notes["_skip"]] += 1
            else:
                st["pages with rows" if rows else "pages without a question"] += 1
            for k, v in notes.items():
                if not k.startswith("_"):
                    notes_n[f"{k}: {v}"] += 1
            for r in rows:
                ra, rb = variants(r)
                for v, tag, dst in ((ra, "A", lines), (rb, "B", lines_b)):
                    if v is None:
                        continue
                    for q, e in v["expected"].items():
                        exp[(tag, q, "none" if e == "none" else "label")] += 1
                    dst.append(json.dumps(v, ensure_ascii=False, default=str) + "\n")
                n_rows += 1
            if i % 2000 == 0:
                print(f"  {i}/{len(jobs)} pages, {n_rows} rows, {time.time() - t0:.0f} s", flush=True)
    failed = sum(n for k, n in st.items() if k.startswith("error"))
    if failed > 0.02 * max(len(jobs), 1):   # never an empty or thinned row file that looks like a finished one
        print(f"STOP: {failed} of {len(jobs)} pages failed: {dict(st)}; nothing written")
        sys.exit(1)
    for dst, path in ((lines, a.rows_out), (lines_b, a.rows_out + ".b")):
        random.Random(a.seed).shuffle(dst)
        with open(path, "w", encoding="utf-8", newline="\n") as fo:
            fo.writelines(dst)
    per = collections.defaultdict(dict)
    for (tag, q, kind), n in exp.items():
        per[f"{tag} {q}"][kind] = n
    rep = {"rows_out": a.rows_out, "pages": len(jobs), "rows A": len(lines), "rows B": len(lines_b),
           "questions A": sum(n for (t, _, _), n in exp.items() if t == "A"),
           "questions B": sum(n for (t, _, _), n in exp.items() if t == "B"), "outcome": dict(st),
           "questions_per_field": {q: per[q] for q in sorted(per)}, "labels changed by the rules": dict(notes_n.most_common(60)),
           "seconds": round(time.time() - t0, 1), "env": ROW_ENV}
    lib.write_json(a.rows_out + ".report.json", rep)
    print(json.dumps({k: v for k, v in rep.items() if k != "labels changed by the rules"}, indent=1, ensure_ascii=False))
    print("TEACHER-ROWS-OK")


def _offered_job(t):
    try:
        _setup()
        rows, notes = rows_of(t["url"], t["raw"], t.get("truth") or {}, t.get("_vlm"))
        return t["url"], [v for v in (variants(r)[0] for r in rows) if v], notes
    except Exception as e:
        return t["url"], None, {"_error": f"{type(e).__name__}: {str(e)[:100]}"}


def cmd_filter(a):
    drop = set()
    if a.drop_urls:
        drop = {json.loads(l)["state"]["url"] for l in open(a.drop_urls, encoding="utf-8")}
    n = gone = cut = 0
    keep_p, thinned = {}, collections.Counter()
    if a.none_ratio:   # at most <ratio> "none" lessons per labelled one, per field: which of a field's "none" rows go is fixed by the page's URL
        cnt = collections.Counter()
        for line in open(a.rows_in, encoding="utf-8"):
            for k, e in json.loads(line)["expected"].items():
                cnt[(k, e == "none")] += 1
        for f in a.none_fields.split(","):
            if cnt[(f, True)]:
                keep_p[f] = min(1.0, a.none_ratio * cnt[(f, False)] / cnt[(f, True)])
    with open(a.rows_in, encoding="utf-8") as fi, open(a.rows_out, "w", encoding="utf-8", newline="\n") as fo:
        for line in fi:
            r = json.loads(line)
            if r["state"]["url"] in drop:
                gone += 1
                continue
            if a.drop_field and a.drop_field in r["questions"]:
                del r["questions"][a.drop_field]
                del r["expected"][a.drop_field]
                cut += 1
                if not r["questions"]:
                    continue
            for f, pk in keep_p.items():
                if r["expected"].get(f) == "none" and (zlib.crc32((r["state"]["url"] + f).encode()) % 10000) / 10000.0 >= pk:
                    del r["questions"][f]
                    del r["expected"][f]
                    thinned[f] += 1
            if not r["questions"]:
                continue
            fo.write(json.dumps(r, ensure_ascii=False) + "\n")
            n += 1
    print(f"FILTER-OK {n} rows kept, {gone} rows of dropped pages, {cut} '{a.drop_field}' questions removed"
          + (f", 'none' lessons removed {dict(thinned)} (kept share {dict((k, round(v, 2)) for k, v in keep_p.items())})" if keep_p else "") + f" -> {a.rows_out}")


def _optval(label, number=False):
    """The value of an option as the engine would return it: without the marks behind it; a price is read from its
    JSON (OPT_FMT=1) or from "433 EUR" (OPT_FMT=2)."""
    import re
    v = label.split(" | ", 1)[0]
    v = re.sub(r"(?:\s\[[^\]]*\])+$", "", v)
    if v.startswith("{"):
        try:
            j = json.loads(v)
            return j.get("value") if isinstance(j, dict) else j
        except ValueError:
            m = re.search(r'"value":\s*(-?[\d.]+)', v)
            return float(m.group(1)) if m else v
    if number and os.environ.get("OPT_FMT") == "2" and re.fullmatch(r"-?\d+(?:\.\d+)?(?: [A-Z]{3})?", v):
        return float(v.split()[0])
    return v


def cmd_offered(a):
    """Design sets only: what the rows would teach, against the screenshot key. Per field: questions asked, the taught
    answer right / wrong, 'none' taught where the key has a value, and the key's value among the options."""
    import multiprocessing as mp
    lib.add_paths()
    sys.path.insert(0, os.path.join(lib.REPO, "bench"))
    from score_gold import gold_value, match
    st = collections.defaultdict(collections.Counter)
    for tasks, goldp in zip(a.tasks.split(","), a.gold.split(",")):
        gold = {}
        for line in open(goldp, encoding="utf-8"):
            r = json.loads(line)
            if (r.get("gold") or {}).get("page_ok"):
                gold[r["url"]] = r["gold"]
        todo = [t for t in map(json.loads, open(tasks, encoding="utf-8")) if t["url"] in gold]
        if a.vlm:   # the design pages as an open vision model answered them: <vlm>/<set>/answers/NNNN.json, pack order
            name = os.path.basename(tasks).replace("_raw.jsonl", "")
            idx = {json.loads(l)["url"]: json.loads(l)["n"] for l in open(os.path.join(os.path.dirname(tasks), "pack", "index.jsonl"), encoding="utf-8")}
            for t in todo:
                fn = os.path.join(a.vlm, name, "answers", f"{idx.get(t['url'], 0):04d}.json")
                try:
                    ans = json.load(open(fn, encoding="utf-8"))
                except (OSError, ValueError):
                    ans = None
                if isinstance(ans, dict) and ans.get("page_ok"):
                    t["_vlm"] = ans
            print(f"{name}: {sum(1 for t in todo if '_vlm' in t)} of {len(todo)} pages with a screenshot answer", flush=True)
        with mp.get_context("spawn").Pool(a.workers) as pool:
            for url, rows, notes in pool.imap_unordered(_offered_job, todo, chunksize=4):
                g = gold[url]
                if rows is None:
                    st["_errors"][notes["_error"][:50]] += 1
                    continue
                asked = {}
                for r in rows:
                    for q, e in r["expected"].items():
                        asked[q] = (r["questions"][q], e)
                for f in ("title", "price", "original_price", "brand", "sku", "rating", "review_count", "in_stock"):
                    want = gold_value(g, f)
                    c = st[f]
                    if f not in asked:
                        c["key has a value, no question" if want is not None else "key empty, no question"] += 1
                        continue
                    q, e = asked[f]
                    if q.get("type") == "noul":
                        if want is None:
                            c["key empty, question asked"] += 1
                        else:
                            c["taught right" if bool(e) == bool(want) else "taught wrong"] += 1
                        continue
                    opts = {k: _optval(v, f in ("price", "original_price")) for k, v in q["criteria"].items() if k != "none"}
                    if want is None:
                        c["key empty, taught none" if e == "none" else "key empty, taught a value"] += 1
                        continue
                    c["key's value among the options"] += any(match(f, o, want, g) for o in opts.values())
                    c["questions where the key has a value"] += 1
                    if e == "none":
                        c["taught none, key has a value"] += 1
                    else:
                        ok = bool(match(f, opts[e], want, g))
                        c["taught right" if ok else "taught wrong"] += 1
                        if not ok and a.show and f in a.show.split(","):
                            print(f"  {f}: taught {opts[e]!r} key {want!r} note {notes.get(f)}  {url[:60]}")
    for f in sorted(st):
        print(f, dict(sorted(st[f].items())))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("--split", default="", help="comma list of split.jsonl files: their train pages")
    p.add_argument("--only-urls", default="", help="a rows file: keep only the split's pages that it holds")
    p.add_argument("--old-rows", default="", help="a rows file of prod-v5's pages: read from the stored corpora")
    p.add_argument("--corpora", default=",".join(lib.expand(x) for x in ("${SCRAPE_AI_RUN}/prod/corpus", "${SCRAPE_AI_RUN}/pod_keep/prod2/corpus")))
    p.add_argument("--rows-out", required=True)
    p.add_argument("--workers", type=int, default=10)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--vlm-pages", default="", help="work/vlm_train/pages_all.jsonl: build the pages that have a screenshot answer")
    p.add_argument("--vlm-answers", default="", help="folder of NNNNNN.json answers")
    p.add_argument("--vlm-split", default="", help="split.jsonl files that hold the markup labels of those pages")
    p.add_argument("--vlm-max-n", type=int, default=0)
    p = sub.add_parser("filter", help="a rows file without some pages (--drop-urls: a rows file whose pages go) and / or without one question")
    p.add_argument("--rows-in", required=True)
    p.add_argument("--rows-out", required=True)
    p.add_argument("--drop-urls", default="")
    p.add_argument("--drop-field", default="")
    p.add_argument("--none-ratio", type=float, default=0, help="keep at most this many 'none' lessons per labelled one, per field of --none-fields")
    p.add_argument("--none-fields", default="original_price,sku,rating,review_count")
    p = sub.add_parser("offered")
    p.add_argument("--tasks", required=True)
    p.add_argument("--gold", required=True)
    p.add_argument("--workers", type=int, default=10)
    p.add_argument("--show", default="", help="fields whose wrongly taught answers are printed")
    p.add_argument("--vlm", default="", help="folder of an open vision model's answers for the design packs: check merge_vlm's labels")
    a = ap.parse_args()
    {"build": cmd_build, "offered": cmd_offered, "filter": cmd_filter}[a.cmd](a)


if __name__ == "__main__":
    main()
