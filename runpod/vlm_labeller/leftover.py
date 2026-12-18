"""This PC. Which pages still have no answer on this disk and can still get one?
Not counted as left over: pages whose render failed (index.jsonl "error") and pages whose answer was unparseable or
refused (from_<pod>/raw, errors.jsonl): they were tried once, as the brief says.
  python leftover.py <lo> <hi>                         pages n = lo..hi of pages_all.jsonl
  python leftover.py <lo> <hi> <list.jsonl> [n-file]   another page list; with n-file only the page numbers in it
-> leftover_n.txt (one n per line) and a count line"""
import json
import os
import sys

H = os.path.dirname(os.path.abspath(__file__))
lo, hi = int(sys.argv[1]), int(sys.argv[2])
plist = sys.argv[3] if len(sys.argv) > 3 else os.path.join(H, "pages_all.jsonl")
listed = {json.loads(l)["n"] for l in open(plist, encoding="utf-8")}
listed = {n for n in listed if lo <= n <= hi}
if len(sys.argv) > 4:
    listed &= {int(x) for x in open(sys.argv[4], encoding="utf-8").read().split()}
ans = {int(f[:6]) for f in os.listdir(os.path.join(H, "answers")) if f[:6].isdigit()}
tried = set()
render_err, rendered = set(), set()
for d in os.listdir(H):
    if not d.startswith("from_"):
        continue
    p = os.path.join(H, d, "raw")
    if os.path.isdir(p):
        tried |= {int(f[:6]) for f in os.listdir(p) if f[:6].isdigit()}
    e = os.path.join(H, d, "errors.jsonl")
    if os.path.exists(e):
        tried |= {json.loads(l)["n"] for l in open(e, encoding="utf-8") if l.strip()}
    ix = os.path.join(H, d, "index.jsonl")
    if os.path.exists(ix):
        for l in open(ix, encoding="utf-8"):
            if l.strip():
                r = json.loads(l)
                (rendered if r.get("tiles") else render_err).add(r["n"])
render_err -= rendered
left = sorted(listed - ans - tried - render_err)
with open(os.path.join(H, "leftover_n.txt"), "w", encoding="utf-8", newline="\n") as f:
    f.write("\n".join(map(str, left)) + ("\n" if left else ""))
print(f"listed={len(listed)} answered={len(listed & ans)} unparseable_or_refused={len((listed & tried) - ans)} "
      f"render_failed={len((listed & render_err) - ans)} left_over={len(left)}")
