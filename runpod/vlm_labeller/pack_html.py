"""Runs on your computer. Training pages for the screenshot labeller: the stored HTML of pages n = lo..hi of a page list
(one {n, url, path} per line), with the page's own markup hidden exactly as bench/common.hide does it, in parts of about
500 pages:
  <out>/part_<k>/part_<k>.jsonl.gz     one {n, url, hidden} per line; k = (n - 1) // size, three digits
The hide() patterns are read from bench/common.py at run time (the HIDE list and the function, nothing else of that
file is imported: it pulls in the whole engine). Stops before a part when the disk of --out has less than --floor-gb free.

  python runpod/vlm_labeller/pack_html.py --list pages.jsonl --out work/html --lo 1 --hi 12000 [--size 500] [--procs 4] [--parts 0,2,4]
"""
import argparse
import gzip
import json
import multiprocessing as mp
import os
import re
import shutil
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).replace("\\", "/")   # the repo this script sits in
_H = {}


def _hide():
    if not _H:
        src = open(os.path.join(REPO, "bench", "common.py"), encoding="utf-8").read()
        a, b = src.index("HIDE = ["), src.index("def plausible(")
        ns = {"re": re}
        exec(src[a:b], ns)   # the HIDE list and def hide(html), as they stand in the file
        _H["hide"] = ns["hide"]
    return _H["hide"]


def read_html(path):   # training/build_dataset.read_html
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        return f.read()


def one(row):
    try:
        return {"n": row["n"], "url": row["url"], "hidden": _hide()(read_html(row["path"]))}
    except Exception as e:  # noqa: BLE001  a page whose stored file cannot be read is listed, not silently lost
        return {"n": row["n"], "url": row["url"], "hidden": "", "read_error": f"{type(e).__name__}: {str(e)[:120]}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lo", type=int, required=True)
    ap.add_argument("--hi", type=int, required=True)
    ap.add_argument("--size", type=int, default=500)
    ap.add_argument("--procs", type=int, default=4)
    ap.add_argument("--parts", default="", help="only these part numbers")
    ap.add_argument("--max-waiting", type=int, default=0, help="pause while this many packed parts wait for their upload (0 = no limit)")
    ap.add_argument("--only-n", default="", help="a text file of page numbers: pack exactly these, in parts of --size")
    ap.add_argument("--first-part", type=int, default=900, help="with --only-n: the number of the first part written")
    ap.add_argument("--floor-gb", type=float, default=3.0)
    ap.add_argument("--list", required=True, help="the page list: one {n, url, path} per line, n from 1, path = the stored HTML (.html or .html.gz)")
    ap.add_argument("--out", required=True, help="folder for the packed parts")
    a = ap.parse_args()
    only = {int(x) for x in a.parts.split(",") if x.strip()} if a.parts else None
    parts = {}
    if a.only_n:   # a list of page numbers (pages left over on a machine that ended): parts numbered from --first-part
        want = {int(x) for x in open(a.only_n, encoding="utf-8").read().split()}
        rows = sorted((json.loads(line) for line in open(a.list, encoding="utf-8")), key=lambda r: r["n"])
        rows = [r for r in rows if r["n"] in want and a.lo <= r["n"] <= a.hi]
        for i in range(0, len(rows), a.size):
            parts[a.first_part + i // a.size] = rows[i:i + a.size]
    else:
        for line in open(a.list, encoding="utf-8"):
            r = json.loads(line)
            if a.lo <= r["n"] <= a.hi:
                k = (r["n"] - 1) // a.size
                if only is None or k in only:
                    parts.setdefault(k, []).append(r)
    os.makedirs(a.out, exist_ok=True)
    with mp.get_context("spawn").Pool(min(a.procs, 4)) as pool:
        for k in sorted(parts):
            d = os.path.join(a.out, f"part_{k:03d}")
            f = os.path.join(d, f"part_{k:03d}.jsonl.gz")
            if os.path.exists(f) or os.path.exists(d + ".uploaded"):
                continue
            while a.max_waiting:   # do not run far ahead of the uploads: packed parts wait on a disk that is short of space
                waiting = sum(1 for x in os.listdir(a.out) if os.path.isdir(os.path.join(a.out, x))
                              and os.path.exists(os.path.join(a.out, x, x + ".jsonl.gz")))
                if waiting < a.max_waiting:
                    break
                time.sleep(10)
            free = shutil.disk_usage(a.out).free / 1024 ** 3
            if free < a.floor_gb:
                print(f"PACK-STOP: the disk has {free:.2f} GB free, under the {a.floor_gb} GB floor; part {k} not written", flush=True)
                sys.exit(4)
            os.makedirs(d, exist_ok=True)
            n_err = 0
            with gzip.open(f + ".tmp", "wt", encoding="utf-8", compresslevel=6) as w:
                for row in pool.imap(one, parts[k], chunksize=16):
                    n_err += bool(row.get("read_error"))
                    w.write(json.dumps(row, ensure_ascii=False) + "\n")
            os.replace(f + ".tmp", f)
            print(f"part {k:03d}: {len(parts[k])} pages, {os.path.getsize(f) / 1e6:.1f} MB, {n_err} unreadable, {free:.2f} GB free", flush=True)
    print("PACK-OK", flush=True)


if __name__ == "__main__":
    main()
