"""Shares of a gate judge's work, and their decisions put back together (competitor-test/gate_score.py packs).

A judge folder holds several hundred items on more than a hundred pages: too much for one reader in one sitting.
`split` cuts items.json into parts that keep a page's items together; each part is decided by its own blind reader,
who writes part<k>.decisions.json beside it; `merge` checks the parts and writes the decisions.json that
`gate_score.py score` reads. Everything stays inside the judge folder, and no file here says where a value came from.

  python competitor-test/gate_batches.py split <pack>/judge1 [--parts 4]
      -> part1.items.json ... (pages in the judge's own order, parts balanced by item count)
  python competitor-test/gate_batches.py merge <pack>/judge1 [--allow-missing]
      -> decisions.json; stops when an item has no decision, two decisions, or names a label it does not have
  python competitor-test/gate_batches.py status <pack>/judge1
"""
import argparse
import glob
import json
import os
import re
import sys


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, obj):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def page_of(item):
    m = re.search(r"pages/(P\d+)/", item["page_copies"][0]["html"])
    return m.group(1) if m else item["url"]


def cmd_split(a):
    items = load(os.path.join(a.judge, "items.json"))
    if glob.glob(os.path.join(a.judge, "part*.items.json")):
        sys.exit("STOP: this judge folder is split already")
    pages, order = {}, []
    for it in items:
        p = page_of(it)
        if p not in pages:
            pages[p] = []
            order.append(p)
        pages[p].append(it)
    target = len(items) / a.parts
    parts, cur = [], []
    for p in order:
        if cur and len(parts) < a.parts - 1 and len(cur) + len(pages[p]) / 2 > target:
            parts.append(cur)
            cur = []
        cur.extend(pages[p])
    parts.append(cur)
    for k, part in enumerate(parts, 1):
        save(os.path.join(a.judge, f"part{k}.items.json"), part)
        print(f"part{k}: {len(part)} items on {len({page_of(i) for i in part})} pages")
    print(f"{len(items)} items on {len(order)} pages in {len(parts)} parts -> {a.judge}")


def check(judge):
    items = {i["id"]: i for i in load(os.path.join(judge, "items.json"))}
    seen, twice, bad, unknown_ids, files = {}, [], [], [], sorted(glob.glob(os.path.join(judge, "part*.decisions.json")))
    for fp in files:
        try:
            dec = load(fp)
        except ValueError as e:
            sys.exit(f"STOP: {fp} is not valid JSON ({e})")
        if isinstance(dec, list):
            dec = {d.get("id"): d for d in dec if isinstance(d, dict)}
        for iid, d in dec.items():
            if iid not in items:
                unknown_ids.append(iid)
                continue
            if iid in seen:
                twice.append(iid)
            labels = {c["label"].upper() for c in items[iid]["candidates"]}
            right = d.get("right") if isinstance(d, dict) else None
            right = [right] if isinstance(right, str) else (right or [])
            if not isinstance(d, dict) or any(str(x).strip().upper() not in labels | {"NONE"} for x in right):
                bad.append(iid)
            seen[iid] = d
    missing = [i for i in items if i not in seen]
    return items, seen, {"files": len(files), "missing": missing, "twice": twice, "bad_label": bad, "unknown_ids": unknown_ids}


def cmd_status(a):
    items, seen, st = check(a.judge)
    print(f"{len(seen)} of {len(items)} items decided in {st['files']} part files; missing {len(st['missing'])}, decided twice "
          f"{len(st['twice'])}, with a label the item does not have {len(st['bad_label'])}, ids not in items.json {len(st['unknown_ids'])}")
    for k in ("missing", "twice", "bad_label", "unknown_ids"):
        if st[k]:
            print(f"  {k}: {', '.join(st[k][:12])}{' ...' if len(st[k]) > 12 else ''}")
    return st


def cmd_merge(a):
    items, seen, st = check(a.judge)
    cmd_status(a)
    if st["twice"] or st["bad_label"] or st["unknown_ids"] or (st["missing"] and not a.allow_missing):
        sys.exit("STOP: not merged (fix the part files, or --allow-missing for a provisional score)")
    out = os.path.join(a.judge, "decisions.json")
    save(out, {i: seen[i] for i in items if i in seen})
    empties = sum(1 for d in seen.values() if [str(x).upper() for x in (d.get("right") or [])] in (["EMPTY"], []) and d.get("other") in (None, ""))
    others = sum(1 for d in seen.values() if d.get("other") not in (None, ""))
    print(f"-> {out}: {len(seen)} decisions, {empties} of them EMPTY alone, {others} with an 'other' value")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("split")
    p.add_argument("judge")
    p.add_argument("--parts", type=int, default=4)
    p = sub.add_parser("merge")
    p.add_argument("judge")
    p.add_argument("--allow-missing", action="store_true")
    p = sub.add_parser("status")
    p.add_argument("judge")
    a = ap.parse_args()
    {"split": cmd_split, "merge": cmd_merge, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    main()
