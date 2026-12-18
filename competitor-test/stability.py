"""Did any of our values change between our fetches of the same URL (main run vs a later redo/extension pass)?
The analysis pairs each URL with our latest fetch; this shows whether that pairing could have shifted a verdict."""
import json
import os

import ctlib
import normalize as N
import schemas


def main():
    recs = {}
    with open(os.path.join(ctlib.DATA, "results", "ours.jsonl"), encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r.get("ok"):
                recs.setdefault(r["uid"], []).append(r)
    multi = {u: rs for u, rs in recs.items() if len(rs) > 1}
    changed = 0
    for u, rs in sorted(multi.items()):
        pt = rs[0]["page_type"]
        a, b = N.finish(rs[0]["data"], pt), N.finish(rs[-1]["data"], pt)
        diffs = [f for f in schemas.SCORED[pt] if not N.same(f, a.get(f), b.get(f))]
        gap = round((rs[-1]["t_start"] - rs[0]["t_start"]) / 60)
        if diffs:
            changed += 1
            print(f"{u:<18} +{gap} min  changed: " + "; ".join(f"{f}: {a.get(f)!r} -> {b.get(f)!r}" for f in diffs))
    print(f"{len(multi)} URLs fetched more than once; {changed} with a changed value")


if __name__ == "__main__":
    main()
