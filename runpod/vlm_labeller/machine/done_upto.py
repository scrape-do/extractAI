"""Rented machine: up to which n is this machine's own share fully asked? python3 done_upto.py
Prints the highest n such that every page of this machine's render index with a smaller or equal n has an answer, an
unparseable answer or a refusal on file (pages that did not render count as done: nothing can be asked for them), and
how many answers there are in all."""
import json
import os

root = "/workspace/vt"
rows = {}
for line in open(os.path.join(root, "index.jsonl"), encoding="utf-8"):
    if line.strip():
        r = json.loads(line)
        rows[r["n"]] = bool(r.get("tiles"))


def names(d):
    p = os.path.join(root, d)
    return {int(f[:6]) for f in os.listdir(p) if f[:6].isdigit()} if os.path.isdir(p) else set()


ans = names("answers")
asked = ans | names("raw")
ep = os.path.join(root, "errors.jsonl")
if os.path.exists(ep):
    asked |= {json.loads(l)["n"] for l in open(ep, encoding="utf-8") if l.strip()}
upto = 0
for n in sorted(rows):
    if rows[n] and n not in asked:
        break
    upto = n
print(f"complete_up_to_n={upto} answers={len(ans)} rendered={sum(rows.values())} index_rows={len(rows)} lowest_n={min(rows) if rows else 0} highest_n={max(rows) if rows else 0}")
