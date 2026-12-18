"""Demo driver: send the demo URL list to a running autoparser, round-robin across domains.

  python demo_run.py --urls demo_urls.json --concurrency 4 --mode replay|live|record [--rounds 1] [--delay-ms 150]
                     [--base http://127.0.0.1:8077]

demo_urls.json = {"ecommerce_product": {"shop.com": [urls...]}, "real_estate_listing": {...}}
Order: one URL of every domain, then the next URL of every domain, ... so all stacks fill in parallel.
With --rounds N the list is sent N times, each later round in a new (seeded) order per domain; in replay mode
repeats cost nothing and move K up the ladder.
The UI's Start button runs this same code inside the server.
"""
import argparse
import json
import os
import queue
import random
import sys
import threading
import time

import httpx
from urllib.parse import urlparse


def load_urls(path):
    """-> [(page_type, url)] in round-robin order across domains."""
    return interleave(domain_lists(path))


def domain_lists(path):
    """-> one [(page_type, url)] list per domain, in file order."""
    with open(path, encoding="utf-8") as f:
        spec = json.load(f)
    lists = []
    for page_type, hosts in spec.items():
        if page_type.startswith("_"):
            continue
        for host, urls in hosts.items():
            lists.append([(page_type, u) for u in urls])
    return lists


def interleave(lists):
    out = []
    i = 0
    while any(i < len(x) for x in lists):
        for x in lists:
            if i < len(x):
                out.append(x[i])
        i += 1
    return out


def schedule(jobs, rounds, focus=0, seed=None, focus_max=None, stagger=0):
    """The order requests are sent in.
    focus > 0 (the demo default): domains in random order, `focus` of them in play at first; each request goes to a
    random domain of that group. A domain leaves when all its requests (every round, URLs shuffled per round) are sent,
    and one more domain joins every `stagger` requests until `focus_max` are in play. So a few sites go
    Learning -> Active -> K climbing early while more keep arriving.
    focus = 0: the old order, round-robin across every domain at once."""
    focus_max = max(focus, focus_max or focus)
    rng = random.Random(seed)
    by_dom = {}
    for j in jobs:
        by_dom.setdefault(urlparse(j[1]).hostname, []).append(j)
    lists = list(by_dom.values())
    if focus <= 0:
        out = []
        for r in range(rounds):
            out += interleave(lists if r == 0 else [random.Random(r).sample(x, len(x)) for x in lists])
        return out
    seqs = [sum((rng.sample(x, len(x)) for _ in range(rounds)), []) for x in lists]
    rng.shuffle(seqs)
    waiting, active, out = seqs, [], []
    cap = focus
    while waiting or active:
        if stagger and len(out) and len(out) % stagger == 0 and cap < focus_max:
            cap += 1
        while waiting and len(active) < cap:
            active.append(waiting.pop(0))
        a = rng.choice(active)
        out.append(a.pop(0))
        if not a:
            active.remove(a)
    return out


def custom_jobs(page_type, urls, rounds, mode=None, seed=None):
    """A site added during the demo: its URLs, each round in a new order (the same rounds as the main list)."""
    rng = random.Random(seed)
    return [(page_type, u, mode) for _ in range(rounds) for u in rng.sample(urls, len(urls))]


def run(base, jobs, concurrency=4, rounds=1, delay_ms=0, mode=None, stop=None, status=None, quiet=False, focus=0, seed=None,
        pause=None, focus_max=None, stagger=0, priority=None):
    """pause: a threading.Event; while it is set, workers finish their current request and wait (resume = clear it).
    priority: a queue.Queue served before the main order (sites added while the demo runs); workers keep polling it
    while any request of the run is still in flight, so a site added near the end still gets served."""
    stop = stop or threading.Event()
    pause = pause or threading.Event()
    priority = priority if priority is not None else queue.Queue()
    status = status if status is not None else {}
    status.update(sent=0, ok=0, failed=0, total=len(jobs) * rounds + priority.qsize(), by_route={})
    qu = queue.Queue()
    for j in schedule(jobs, rounds, focus, seed, focus_max, stagger):
        qu.put(j)
    lock = threading.Lock()
    busy = [0]

    def next_job():
        for q in (priority, qu):
            try:
                return q.get_nowait()
            except queue.Empty:
                pass
        return None

    def worker():
        with httpx.Client(timeout=900) as c:
            while not stop.is_set():
                while pause.is_set() and not stop.is_set():
                    stop.wait(0.2)
                if stop.is_set():
                    return
                job = next_job()
                if job is None:
                    with lock:
                        idle = busy[0] == 0
                    if idle:
                        return  # nothing queued and nothing in flight: the run is over
                    stop.wait(0.5)  # another worker is mid-request: a site may still be added
                    continue
                page_type, url = job[0], job[1]
                jmode = job[2] if len(job) > 2 and job[2] else mode  # a site added live fetches (and records) its own pages
                with lock:
                    busy[0] += 1
                body = {"url": url, "page_type": page_type}
                if jmode:
                    body["mode"] = jmode
                t0 = time.time()
                try:
                    r = c.post(base.rstrip("/") + "/v1/scrape", json=body)
                    ok = r.status_code == 200
                    meta = r.json().get("metadata", {}) if ok else {}
                    err = None if ok else r.json().get("error")
                except Exception as e:
                    ok, meta, err = False, {}, f"{type(e).__name__}"
                with lock:
                    busy[0] -= 1
                    status["sent"] += 1
                    status["ok" if ok else "failed"] += 1
                    route = meta.get("route", "error")
                    status["by_route"][route] = status["by_route"].get(route, 0) + 1
                if not quiet:
                    ms = int((time.time() - t0) * 1000)
                    print(f"{status['sent']:5d} {route:6} {ms:6d}ms K={meta.get('K')} {meta.get('state', '')[:9]:9} "
                          f"{meta.get('key', url)[:90]}" + (f"  ERROR {err}" if err else ""), flush=True)
                if delay_ms:
                    stop.wait(delay_ms / 1000)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(concurrency)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return status


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", default="demo_urls.json")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--mode", choices=["replay", "live", "record"], default=None,
                    help="per-request fetch mode (default: the server's MODE setting)")
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--delay-ms", type=int, default=0)
    ap.add_argument("--focus", type=int, default=6, help="domains in play at first (0 = all at once, round-robin)")
    ap.add_argument("--focus-max", type=int, default=20, help="most domains in play at once")
    ap.add_argument("--stagger", type=int, default=40, help="one more domain joins every N requests")
    ap.add_argument("--seed", type=int, default=None, help="fix the random order (default: a new order every run)")
    ap.add_argument("--base", default="http://127.0.0.1:8077")
    a = ap.parse_args()
    if not os.path.isfile(a.urls):   # the release ships no URL list
        sys.exit(f"{a.urls}: no such file; write one as {{page type: {{site: [urls]}}}}")
    jobs = load_urls(a.urls)
    print(f"{len(jobs)} URLs x {a.rounds} rounds, concurrency {a.concurrency}, focus {a.focus}, mode {a.mode or '(server setting)'}")
    t0 = time.time()
    st = run(a.base, jobs, a.concurrency, a.rounds, a.delay_ms, a.mode, focus=a.focus, seed=a.seed,
             focus_max=a.focus_max, stagger=a.stagger)
    print(f"done in {time.time() - t0:.0f}s: {st}")
    return 0 if st["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
