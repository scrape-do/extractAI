"""Offline: run one writer job on a key's recorded samples (no server, no GPU), then score the spec on every
recorded page of the key. For prompt work and for checking a spec before a demo.

  python tools/writer_try.py --host allbirds.com [--n 10] [--spec tmp/specs/allbirds.json] [--no-writer]

Samples = the key's Laya outputs in data/autoparser.db (from an earlier record/replay run) + HTML from the replay cache.
--no-writer only scores the given --spec. Prints agreement/coverage on the job's samples and overlap on all pages.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import fetcher, writer, overlap, parser_runtime, settings, store  # noqa: E402


def load(host, page_type=None):
    rows = store.q("SELECT r.id, r.key, r.url, o.data, o.confidence FROM requests r JOIN outputs o ON o.request_id=r.id "
                   "AND o.source='laya' WHERE r.key LIKE ? ORDER BY r.id", (host + "|%",))
    seen, out = set(), []
    for r in rows:
        if r["url"] in seen or not fetcher.cached(r["url"]):
            continue
        seen.add(r["url"])
        out.append({"rid": r["id"], "key": r["key"], "url": r["url"], "html": fetcher.read_cache(r["url"]),
                    "laya": json.loads(r["data"]), "conf": json.loads(r["confidence"]), "locators": {}})
    return out


def score(spec, pages, s):
    v = writer.validate(spec, pages, pages[0]["key"].split("|")[1], s)
    names = sorted(overlap.covered_fields(spec))
    ovs = []
    for p in pages:
        d = parser_runtime.run(spec, p["html"], p["url"])["data"]
        ovs.append(overlap.overlap(d, p["laya"], p["conf"], fields=names, min_conf=s["OVERLAP_MIN_CONF"],
                                   laya_empty=s["OVERLAP_LAYA_EMPTY"])[0])
    return v, ovs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--spec")
    ap.add_argument("--no-writer", action="store_true")
    ap.add_argument("--set", action="append", default=[], help="NAME=VALUE setting override")
    a = ap.parse_args()
    s = settings.get()
    for kv in a.set:
        n, v = kv.split("=", 1)
        s[n] = settings._coerce(n, v)
    pages = load(a.host)
    if not pages:
        raise SystemExit("no recorded samples for " + a.host)
    key, page_type = pages[0]["key"], pages[0]["key"].split("|")[1]
    print(f"{key}: {len(pages)} recorded pages; job samples = first {a.n}")
    if a.no_writer:
        spec = json.load(open(a.spec, encoding="utf-8"))
    else:
        t0 = time.time()
        res = writer.run_job(key, page_type, pages[: a.n], s, on_event=lambda t, **f: print("  ", t, {k: v for k, v in f.items() if k != "fields"}))
        print(f"job: ok={res['ok']} agreement={res['agreement']:.3f} coverage={res['coverage']:.3f} attempts={res['attempts']} "
              f"cost=${res['cost_usd']:.3f} in={res['tokens_in']} cw={res['cache_write']} cr={res['cache_read']} out={res['tokens_out']} "
              f"{time.time() - t0:.0f}s")
        spec = res["spec"]
        os.makedirs(os.path.join(settings.HERE, "tmp", "specs"), exist_ok=True)
        path = a.spec or os.path.join(settings.HERE, "tmp", "specs", a.host.split(".")[0] + ".json")
        json.dump(spec, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        print("spec ->", path)
    v, ovs = score(spec, pages, s)
    print(f"all {len(pages)} pages: agreement={v['agreement']:.3f} coverage={v['coverage']:.3f} "
          f"mean overlap={sum(ovs) / len(ovs):.3f} min={min(ovs):.2f}  >=0.95: {sum(o >= 0.95 for o in ovs)}  <0.80: {sum(o < 0.8 for o in ovs)}")
    print("fields:", sorted(spec["fields"]))
    for f in v["failures"][:12]:
        print("   off:", f["field"], "| parser:", str(f["parser"])[:50], "| laya:", str(f["laya"])[:50], "|", f["url"][-45:])


if __name__ == "__main__":
    main()
