"""Rented machine: how far the pages n = lo..hi are. python3 phase_count.py <lo> <hi>
Prints: listed (rows in the render index), rendered, answered, raw (unparseable), refused, left (rendered, not yet asked)."""
import json
import os
import sys

lo, hi = int(sys.argv[1]), int(sys.argv[2])
root = "/workspace/vt"
listed = rendered = 0
ok = set()
for line in open(os.path.join(root, "index.jsonl"), encoding="utf-8"):
    if line.strip():
        r = json.loads(line)
        if lo <= r["n"] <= hi:
            listed += 1
            if r.get("tiles"):
                rendered += 1
                ok.add(r["n"])


def names(d):
    p = os.path.join(root, d)
    return {int(f[:6]) for f in os.listdir(p) if f[:6].isdigit()} if os.path.isdir(p) else set()


ans, raw = names("answers") & ok, names("raw") & ok
ref = set()
ep = os.path.join(root, "errors.jsonl")
if os.path.exists(ep):
    ref = {json.loads(l)["n"] for l in open(ep, encoding="utf-8") if l.strip()} & ok
left = len(ok - ans - raw - ref)
print(f"listed={listed} rendered={rendered} answered={len(ans)} raw={len(raw - ans)} refused={len(ref - ans)} left={left}")
