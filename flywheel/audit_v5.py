"""Who is right when v5 and today's label disagree? A blind AI referee on a sample of v5's measured errors on the
demo eval set (bench/results_v5/laya-laya-v5-demo_v5.jsonl; pages from <run folder>/data/product_demo_v5.jsonl,
read only). A = label or v5 at random; the referee sees the page screenshot + text, not which is which.
  python flywheel/audit_v5.py sample   -> data/audit_v5_sample.json
  python flywheel/audit_v5.py run      -> data/audit_v5/<host>.json
  python flywheel/audit_v5.py report
"""
import argparse
import collections
import json
import os
import random
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwlib  # noqa: E402
import parsers as P  # noqa: E402
import compare as C  # noqa: E402

PRED = os.path.join(fwlib.ROOT, "bench", "results_v5", "laya-laya-v5-demo_v5.jsonl")
TASKS = os.path.join(fwlib.RUN, "data", "product_demo_v5.jsonl")
OUTD = os.path.join(fwlib.OUT, "audit_v5")
os.makedirs(OUTD, exist_ok=True)
FIELDS = ["price", "sku", "brand", "in_stock", "description", "original_price", "title", "image"]
PER_FIELD = {"price": 16, "sku": 12, "brand": 12, "in_stock": 12, "description": 8, "original_price": 4, "title": 6, "image": 8}


def sample(seed=11):
    rnd = random.Random(seed)
    rows = [json.loads(l) for l in open(PRED, encoding="utf-8")]
    errs = collections.defaultdict(list)
    for r in rows:
        pf = (r.get("pred") or {}).get("fields", {})
        for f, t in r["truth"].items():
            if f not in FIELDS:
                continue
            p = pf.get(f)
            if p is not None and P.same_val(f, p, t):
                continue
            errs[f].append({"url": r["url"], "host": fwlib.host_of(r["url"]), "field": f, "label": t, "laya": p})
    items = []
    for f in FIELDS:
        pool = errs[f]
        rnd.shuffle(pool)
        per_host = collections.Counter()
        take = []
        for e in pool:  # spread over shops: at most 2 per shop per field
            if per_host[e["host"]] < 2:
                take.append(e)
                per_host[e["host"]] += 1
            if len(take) >= PER_FIELD[f]:
                break
        items += take
    for it in items:
        it["a_is_label"] = rnd.random() < 0.5
    fwlib.jdump(items, os.path.join(fwlib.OUT, "audit_v5_sample.json"))
    tot = {f: len(errs[f]) for f in FIELDS}
    print("v5 disagreements with the label (same photo / same price counted as agreement):", tot)
    print(f"sampled {len(items)} items on {len({i['url'] for i in items})} pages from {len({i['host'] for i in items})} shops")
    fwlib.jdump(tot, os.path.join(fwlib.OUT, "audit_v5_population.json"))


def load_pages(urls):
    out = {}
    with open(TASKS, encoding="utf-8") as f:
        for l in f:
            if not any(u in l[:600] for u in urls):
                continue
            t = json.loads(l)
            if t["url"] in urls:
                out[t["url"]] = t["hidden"]
    return out


def judge_host(host, items, pages):
    path = os.path.join(OUTD, host + ".json")
    if os.path.exists(path):
        return fwlib.jload(path)
    by_url = collections.OrderedDict()
    for it in items:
        by_url.setdefault(it["url"], []).append(it)
    urls = list(by_url)
    results = []
    for c0 in range(0, len(urls), 4):
        chunk = urls[c0:c0 + 4]
        blocks, index = [], {}
        for k, u in enumerate(chunk, 1):
            html = pages[u]
            outl = []
            for it in by_url[u]:
                if it["field"] == "image":
                    a, b = (it["label"], it["laya"]) if it["a_is_label"] else (it["laya"], it["label"])
                    for lab, val in (("A image", a), ("B image", b)):
                        x = C.img_xpath(val) if val else None
                        if x:
                            outl.append((lab, "xpath", x))
            sh = P.shot(html, u, outlines=outl or None, tiles=2)
            P.save_tiles("audit-" + host, u, "a", sh["tiles"])
            blocks += fwlib.image_blocks(sh["tiles"])
            text = P.Page(html, u).text(10 ** 6)
            lines = []
            for j, it in enumerate(by_url[u], 1):
                key = f"{k}.{j}"
                index[key] = it
                a, b = (it["label"], it["laya"]) if it["a_is_label"] else (it["laya"], it["label"])
                line = f"  [{key}] {it['field']}: A = {C.show(it['field'], a)} | B = {C.show(it['field'], b)}"
                ev = []
                for lab, val in (("A", a), ("B", b)):
                    if it["field"] == "image" and val:
                        bx = (sh.get("boxes") or {}).get(f"{lab} image") or {}
                        ev.append(f"{lab}'s image: " + ("outlined on the screenshot" if bx.get("found") and bx.get("visible")
                                                       else "not found as a visible <img> in the rendered top of the page"))
                    elif val is not None and not isinstance(val, bool):
                        cx = C.context(text, val, it["field"])
                        ev.append(f"{lab} in page text: " + (f"...{cx}..." if cx else "not found verbatim"))
                if ev:
                    line += "\n      " + "; ".join(ev)
                lines.append(line)
            blocks.append({"type": "text", "text": f"=== Page {k}: {u}\nItems to judge:\n" + "\n".join(lines)
                           + f"\nVisible text from the product heading on:\n{P.page_text(html, u, 3000)}"})
        blocks.append({"type": "text", "text": "Judge every item above. In your answer, `page` is the page number and "
                                               "`item` the item key (e.g. \"1.2\")."})
        data, usage, _ = fwlib.writer(P.REFEREE_SYS, blocks, P.verdict_schema("item", ("A", "B", "both", "neither")),
                                    "audit-v5", host)
        for v in data["items"]:
            it = index.get(v["item"])
            if not it:
                continue
            vd = v["verdict"]
            label_ok = vd == "both" or (vd == "A" and it["a_is_label"]) or (vd == "B" and not it["a_is_label"])
            laya_ok = vd == "both" or (vd == "A" and not it["a_is_label"]) or (vd == "B" and it["a_is_label"])
            results.append({**it, "verdict": vd, "correct": v["correct"], "confidence": v["confidence"], "note": v["note"],
                            "label_ok": label_ok, "laya_ok": laya_ok})
    fwlib.jdump(results, path)
    P.log("audit-" + host, f"{len(results)} of {len(items)} judged")
    return results


def run(threads):
    items = fwlib.jload(os.path.join(fwlib.OUT, "audit_v5_sample.json"))
    pages = load_pages({it["url"] for it in items})
    print(f"pages loaded {len(pages)} of {len({it['url'] for it in items})}")
    by_host = collections.defaultdict(list)
    for it in items:
        if it["url"] in pages:
            by_host[it["host"]].append(it)

    def job(h):
        try:
            return judge_host(h, by_host[h], pages)
        except Exception as e:
            P.log("audit-" + h, f"FAILED {type(e).__name__}: {fwlib.redact(e)[:300]}")
            traceback.print_exc()
            return []
        finally:
            sh = getattr(P._tl, "sh", None)
            if sh is not None:
                sh.__exit__(None, None, None)
                P._tl.sh = None

    with ThreadPoolExecutor(threads) as ex:
        list(ex.map(job, sorted(by_host)))
    print(f"total writer spend: ${fwlib.writer_spent():.3f}")


def report():
    res = []
    for fn in sorted(os.listdir(OUTD)):
        res += fwlib.jload(os.path.join(OUTD, fn))
    pop = fwlib.jload(os.path.join(fwlib.OUT, "audit_v5_population.json"), {})
    print(f"judged {len(res)}")
    print(f"{'field':15} {'v5 errs':>7} {'judged':>6} {'label right':>11} {'v5 right':>8} {'both':>5} {'neither':>7} {'pred empty':>10}")
    for f in FIELDS:
        js = [r for r in res if r["field"] == f]
        if not js:
            continue
        lo = sum(r["label_ok"] and not r["laya_ok"] for r in js)
        yo = sum(r["laya_ok"] and not r["label_ok"] for r in js)
        bo = sum(r["verdict"] == "both" for r in js)
        ne = sum(r["verdict"] == "neither" for r in js)
        em = sum(r["laya"] is None for r in js)
        print(f"{f:15} {pop.get(f, 0):>7} {len(js):>6} {lo:>11} {yo:>8} {bo:>5} {ne:>7} {em:>10}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["sample", "run", "report"])
    ap.add_argument("--threads", type=int, default=3)
    a = ap.parse_args()
    {"sample": sample, "report": report}.get(a.cmd, lambda: run(a.threads))()


if __name__ == "__main__":
    main()
