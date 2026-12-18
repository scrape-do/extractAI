"""Runs on the rented machine. Stored product pages (their markup already hidden) -> the screenshot pack format the
screenshot keyers and the labeller read:
  pages/NNNNNN_1.png, NNNNNN_2.png   top of the page, then the part below it (when the page is longer)
  pages/NNNNNN.txt                   the URL and the page's visible text from around the main heading
  index.jsonl                        one row per page: {n, url, tiles, seconds} or {n, url, error}
Same renderer and settings as bench/gold_label.shooter(): page_shot.Shooter(tile_h=1400, max_tiles=2, out_width=1024);
the text is bench/gold_label.visible_text (vt_text.py holds that function, copied as it is).

Input arrives while this runs: html_in/part_<k>/part_<k>.jsonl.gz, one {n, url, hidden} per line. A part is read once
its upload archive (html_in/part_<k>.tgz) is gone. The file ALL-UPLOADED holds the number of parts to expect; when
all of them are rendered the file RENDER-DONE is written and the workers stop.

One browser per worker process. A page that does not render is recorded with its error and not tried again. A worker
that gives no answer for 150 s is stopped with its browser, the page is recorded as an error, a new worker starts.
Resumable: pages already in index.jsonl are skipped.

  python -u render_pages.py --root /workspace/vt --workers 20
"""
import argparse
import collections
import glob
import gzip
import json
import multiprocessing as mp
import os
import signal
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STUCK_S = 150


def worker(i, jobs, results, cur, beat, pages_dir):
    os.setsid()  # its own process group: the watchdog can stop this worker together with its browser
    sys.path.insert(0, HERE)
    from page_shot import Shooter
    from vt_text import visible_text
    sh, done = None, 0

    def close():
        nonlocal sh
        try:
            if sh is not None:
                sh.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass
        sh = None

    while True:
        job = jobs.get()
        if job is None:
            break
        n, url, hidden = job
        beat[i] = time.time()
        cur[i] = n
        row, t0 = {"n": n, "url": url}, time.time()
        try:
            if sh is None:
                sh = Shooter(tile_h=1400, max_tiles=2, out_width=1024).__enter__()
            shot = sh.shoot(hidden, url)
            if shot["tiles"]:
                for k, png in enumerate(shot["tiles"], 1):
                    p = os.path.join(pages_dir, f"{n:06d}_{k}.png")
                    with open(p + ".tmp", "wb") as f:
                        f.write(png)
                    os.replace(p + ".tmp", p)
                with open(os.path.join(pages_dir, f"{n:06d}.txt"), "w", encoding="utf-8", newline="\n") as f:
                    f.write(f"URL: {url}\n\nVisible text of the page (from around the main heading):\n{visible_text(hidden)}\n")
                row["tiles"] = len(shot["tiles"])
                if shot["error"]:
                    row["note"] = shot["error"]
            else:
                row["error"] = f"render: {shot['error']}"
                close()  # a browser that died answers every later page with an error: start a new one
        except Exception as e:  # noqa: BLE001
            row["error"] = f"render: {type(e).__name__}: {str(e)[:160]}"
            close()
        row["seconds"] = round(time.time() - t0, 1)
        cur[i] = 0
        results.put(row)
        done += 1
        if done % 150 == 0:
            close()  # a fresh browser now and then keeps memory flat
    close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/workspace/vt")
    ap.add_argument("--workers", type=int, default=20)
    a = ap.parse_args()
    pages_dir = os.path.join(a.root, "pages")
    os.makedirs(pages_dir, exist_ok=True)
    idx_path = os.path.join(a.root, "index.jsonl")
    done = set()
    if os.path.exists(idx_path):
        for line in open(idx_path, encoding="utf-8"):
            if line.strip():
                done.add(json.loads(line)["n"])
    jobs, results = mp.Queue(), mp.Queue()
    cur, beat = mp.Array("i", a.workers), mp.Array("d", a.workers)
    procs = {}

    def start(i):
        cur[i] = 0
        p = mp.Process(target=worker, args=(i, jobs, results, cur, beat, pages_dir), daemon=False)
        p.start()
        procs[i] = p

    for i in range(a.workers):
        start(i)
    seen, backlog, out = set(), collections.deque(), set()
    st = collections.Counter()
    t0 = last = time.time()
    idx = open(idx_path, "a", encoding="utf-8", newline="\n")

    def record(row):
        idx.write(json.dumps(row, ensure_ascii=False) + "\n")
        idx.flush()
        done.add(row["n"])
        out.discard(row["n"])
        st["rendered" if row.get("tiles") else "errors"] += 1

    print(f"{len(done)} pages already in the index; {a.workers} workers", flush=True)
    while True:
        # 1 parts that have arrived
        for d in sorted(glob.glob(os.path.join(a.root, "html_in", "part_*"))):
            name = os.path.basename(d)
            if not os.path.isdir(d) or name in seen or os.path.exists(d + ".tgz"):
                continue
            f = os.path.join(d, name + ".jsonl.gz")
            if not os.path.exists(f):
                continue
            try:
                rows = [json.loads(line) for line in gzip.open(f, "rt", encoding="utf-8")]
            except (EOFError, OSError, ValueError):
                continue  # still being written
            seen.add(name)
            new = [(r["n"], r["url"], r["hidden"]) for r in rows if r["n"] not in done]
            backlog.extend(new)
            print(f"{time.strftime('%H:%M:%S')} {name}: {len(rows)} pages, {len(new)} to render", flush=True)
        # 2 feed the workers (a short queue, so a part's HTML is not copied into the pipe all at once)
        while backlog and len(out) < a.workers * 3:
            job = backlog.popleft()
            out.add(job[0])
            jobs.put(job)
        # 3 results
        while True:
            try:
                row = results.get_nowait()
            except Exception:  # noqa: BLE001  (queue.Empty)
                break
            if row["n"] in out:
                record(row)
        # 4 a worker that hangs, or one that died
        now = time.time()
        for i, p in list(procs.items()):
            n = cur[i]
            if (n and now - beat[i] > STUCK_S) or not p.is_alive():
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                p.join(timeout=5)
                if n and n in out:
                    record({"n": n, "url": "", "error": f"render: no answer in {STUCK_S} s, the worker and its browser were stopped"})
                st["workers restarted"] += 1
                start(i)
        # 5 progress, and the end
        if now - last > 30:
            last = now
            print(f"{time.strftime('%H:%M:%S')} rendered {st['rendered']}, errors {st['errors']}, waiting {len(backlog) + len(out)}, "
                  f"parts {len(seen)}, {60 * (st['rendered'] + st['errors']) / (now - t0):.0f} pages/min, "
                  f"workers restarted {st['workers restarted']}", flush=True)
        flag = os.path.join(a.root, "ALL-UPLOADED")
        if os.path.exists(flag) and not backlog and not out:
            try:
                expect = int(open(flag).read().strip() or 0)
            except ValueError:
                expect = 0
            if expect and len(seen) >= expect:
                break
        time.sleep(0.3)
    for _ in procs:
        jobs.put(None)
    for p in procs.values():
        p.join(timeout=30)
    rep = {"pages_in_index": len(done), "rendered_now": st["rendered"], "errors_now": st["errors"], "parts": len(seen),
           "workers_restarted": st["workers restarted"], "minutes": round((time.time() - t0) / 60, 1)}
    json.dump(rep, open(os.path.join(a.root, "render_report.json"), "w"), indent=1)
    open(os.path.join(a.root, "RENDER-DONE"), "w").write(json.dumps(rep))
    print("RENDER-DONE " + json.dumps(rep), flush=True)


if __name__ == "__main__":
    main()
