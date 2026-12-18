"""A product round built from the seed corpus (corpus_tools/product_seeds.py output) instead of a live-store export.

  python training/seed_round.py inventory --seeds <seed folder> --round <R>       pages, html paths, blocked and v5-seen shops
  python training/seed_round.py label     --round <R> [--workers 6] [--limit N]  markup labels per page (resumable)
  python training/seed_round.py split     --round <R> [--test-shops 1000 --dev-shops 500]
  python training/seed_round.py rows      --round <R> --tmp <scratch> [--shard-pages 1500 --workers 4]  (resumable)
  python training/seed_round.py finish    --round <R>                             train.jsonl, half, combos, data card
  python training/seed_round.py audit     --round <R> [--n 200]                   random labelled values for a blind audit
  python training/seed_round.py export    --round <R> --out <folder> [--limit N]  export_store.py-format records
  python training/seed_round.py old       --round <R> --seeds <seed folder> --tmp <scratch>   prod-v5 pages rebuilt, new_only
Add-on round (more shops for a round whose dev and test stay as they are): inventory --skip-index <base pages_index,...>,
label, addon-split --base-rounds <R0,...> --seeds <seed folder>, rows, addon-finish --name <rows file> --out <rows folder>.

Why a driver and not export_store.py + build_dataset.py as they are (both are reused, never edited):
  - build_dataset.py keeps every page's markup-free HTML in memory and writes every task at once. The seed corpus is
    ~38k pages of 170-250 KB: about 7 GB of RAM and disk, more than the shared PC has. Here labels are kept without HTML
    and the tasks are written, turned into rows and deleted in shards.
  - its split is a hash percentage of template groups. This round needs dev and test drawn only from shops prod-v5 never
    saw, at fixed sizes, spread over languages and platforms. The split step below uses build_dataset.split_groups (the
    same template grouping, the same 20% rule) and chooses whole groups for dev and test.
Everything else is build_dataset.py's own code: Labeler (bench/common._task, markup only), merge, text_hash dedupe,
clean_truth(visible_only), lib.template_id, pick_spread, the per-template train cap, ROW_ENV and the ai/make_train.py call.
The `export` command writes the same pages as an export (records.jsonl) so build_dataset.py itself can be run on a
slice and compared (done for the 200-page pilot).
"""
import argparse
import collections
import csv
import gzip
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import build_dataset as bd  # noqa: E402

PAGE_TYPE = "ecommerce_product"
csv.field_size_limit(1 << 24)


# ------------------------------------------------------------------ small helpers
def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def free_gb(path):
    return shutil.disk_usage(path).free / 1024 ** 3


def free_commit_gb():
    """listing/guard.py's commit reading, loaded by file path: putting listing/ on sys.path would shadow bench/common.py
    with listing/common.py."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_v9_guard", os.path.join(lib.REPO, "listing", "guard.py"))
        g = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(g)
        return g.free_commit() / 1024 ** 3
    except Exception:
        return None


FLOORS_GB = {"C": 1.5, "D": 3.0}


def floors_ok(*write_paths, min_commit=4.0, wait_s=1800):
    """Disk floors (C: 1.5 GB, D: 3 GB) on the drives this step writes to (junctions resolved), and commit headroom
    (4 GB). A system-managed pagefile grows into its drive when commit runs short (one went from 5.2 GB free to
    0.2 GB within minutes while a GPU scoring run and a row build ran side by side), so a short commit
    is waited out (up to wait_s) before a heavy step instead of being pushed through."""
    t0 = time.time()
    drives = sorted({os.path.realpath(p)[:1].upper() for p in write_paths} or {"C", "D"})
    while True:
        free = {dr: free_gb(f"{dr}:/") for dr in ("C", "D") if os.path.exists(f"{dr}:/")}
        m = free_commit_gb()
        why = ", ".join(f"{dr}: {v:.2f} GB free" for dr, v in free.items()) + f", commit {m or 0:.1f} GB free"
        if m is not None and m < min_commit and time.time() - t0 < wait_s:
            log(f"waiting for commit headroom: {why}")
            time.sleep(30)
            continue
        disk_ok = all(free.get(dr, 99) >= FLOORS_GB.get(dr, 1.5) for dr in drives)
        return disk_ok and (m is None or m >= min_commit), why + f" (floors checked on {','.join(drives)})"


def W(r, *p):
    return os.path.join(r, *p)


def read_tasks_urls(path):
    """Leading "url" of each line of a tasks file (they hold whole pages; never parse the HTML)."""
    return {u for u in _urls_iter(path)}


def _urls_iter(path):
    import re
    rx = re.compile(r'^\{"url":\s*"((?:[^"\\]|\\.)*)"')
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = rx.match(line)
            if m:
                yield json.loads('"' + m.group(1) + '"')
            elif line.strip():
                yield json.loads(line).get("url")


# ------------------------------------------------------------------ inventory
def gate_files(gates_path=lib.GATES):
    """Exactly the files build_dataset.py blocks: gates.json sets (without ${ROUND}), never_train, never_train_optional."""
    g = json.load(open(gates_path, encoding="utf-8"))[PAGE_TYPE]
    files = [lib.expand(s["tasks"]) for s in g["sets"] if "${ROUND}" not in s["tasks"]]
    files += [lib.expand(p) for p in g.get("never_train", [])]
    files += [p for p in (lib.expand(x) for x in g.get("never_train_optional", [])) if os.path.exists(p)]
    return files


def cmd_inventory(a):
    t0 = time.time()
    R, S = a.round, a.seeds
    os.makedirs(W(R, "work"), exist_ok=True)
    doms = {r["domain"]: r for r in csv.DictReader(open(W(S, "ecommerce_domains.csv"), encoding="utf-8"))}
    urls = list(csv.DictReader(open(W(S, "ecommerce_product_urls.csv"), encoding="utf-8")))
    # tooling's own blocked hosts (build_dataset.py): gates.json sets + never_train (+ optional present)
    gfiles = gate_files()
    missing = [p for p in gfiles if not os.path.exists(p)]
    if missing:
        sys.exit("REFUSED: gate files missing: " + ", ".join(missing))
    blocked_hosts = bd.hosts_of(gfiles)
    blocked = {lib.domain(h) for h in blocked_hosts if h}
    # prod-v5 saw: hosts of its train rows + the three candidate/fetch lists of its crawls
    v5 = set()
    with open(a.v5_rows, encoding="utf-8") as f:
        for line in f:
            u = json.loads(line)["state"]["url"]
            v5.add(lib.domain(u))
    n_rows_dom = len(v5)
    for p in a.v5_lists.split(","):
        with open(p, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    u = json.loads(line).get("url")
                    if u:
                        v5.add(lib.domain(u))
    # html files: html/<md5(domain)[:2]>/<domain>__<md5(url)[:12]>.html.gz (product_seeds.save_html)
    st = collections.Counter()
    pages = []
    skip = set()
    for sp in filter(None, (a.skip_index or "").split(",")):   # an add-on round: shops of the base rounds are left out
        for q in lib.read_jsonl(sp):
            skip.add(q["domain"])
            skip.add(q.get("csv_domain") or q["domain"])
    for r in urls:
        d = r["domain"]
        if skip and (d in skip or lib.domain(r["url"]) in skip):
            st["urls of shops in a base round (left out)"] += 1
            continue
        dm = doms.get(d) or {}
        path = W(S, "html", hashlib.md5(d.encode()).hexdigest()[:2], f"{d}__{hashlib.md5(r['url'].encode()).hexdigest()[:12]}.html.gz")
        dl = lib.domain(r["url"])
        st["urls"] += 1
        if dl != d:
            st["csv domain != lib.domain(url) (lib.domain used)"] += 1
        p = {"url": r["url"], "domain": dl, "csv_domain": d, "path": path if os.path.exists(path) else None,
             "language": dm.get("language") or r.get("language") or "?", "platform": dm.get("platform") or r.get("platform") or "?",
             "country": dm.get("country") or "", "label_source": dm.get("label_source") or r.get("label_source") or "",
             "holdout": dm.get("holdout") or "", "v5_seen": dl in v5 or d in v5, "blocked": dl in blocked or lib.host(r["url"]) in blocked_hosts}
        st["no html file"] += p["path"] is None
        pages.append(p)
    lib.write_jsonl(W(R, "work", "pages_index.jsonl"), pages)
    shops = {p["domain"] for p in pages}
    inv = {"seeds": os.path.abspath(S), "gate_files": gfiles, "blocked_hosts": len(blocked_hosts), "blocked_domains": len(blocked),
           "v5_rows": a.v5_rows, "v5_lists": a.v5_lists.split(","), "v5_domains_from_rows": n_rows_dom, "v5_domains_all": len(v5),
           "pages": len(pages), "shops": len(shops), "counts": dict(st),
           "shops_holdout": len({p["domain"] for p in pages if p["holdout"]}),
           "shops_blocked_not_holdout": len({p["domain"] for p in pages if p["blocked"] and not p["holdout"]}),
           "shops_v5_seen": len({p["domain"] for p in pages if p["v5_seen"]}),
           "shops_usable": len({p["domain"] for p in pages if not p["holdout"] and not p["blocked"]}),
           "shops_usable_unseen": len({p["domain"] for p in pages if not p["holdout"] and not p["blocked"] and not p["v5_seen"]}),
           "pages_usable": sum(1 for p in pages if not p["holdout"] and not p["blocked"]),
           "seconds": round(time.time() - t0, 1)}
    lib.write_json(W(R, "work", "inventory.json"), inv)
    # host-level exclusion file for ai/make_train.py (--exclude-only reads only each line's "url")
    lib.write_jsonl(W(R, "work", "blocked_hosts.jsonl"), ({"url": f"https://{h}/"} for h in sorted(blocked_hosts)))
    print(json.dumps(inv, indent=1))


# ------------------------------------------------------------------ label (build_dataset.py's labelling, per page)
_LAB = None


def _init_labeler():
    global _LAB
    _LAB = bd.Labeler(PAGE_TYPE, {"markup"}, os.path.join(lib.AUTOPARSER, "data"))


def label_one(p):
    """build_dataset.main's per-record body (markup source only), without keeping the HTML."""
    out = {"url": p["url"], "domain": p["domain"], "path": p["path"]}
    try:
        raw = bd.read_html(p["path"])
        mk, _src, why = _LAB.markup(p["url"], p["path"])
        if why:
            return {**out, "why": f"markup: {why}"}
        truth0, srcs, conflicts = _LAB.merge({"markup": mk})
        if not truth0:
            return {**out, "why": "no label"}
        hidden = _LAB.common.hide(raw)
        th = bd.text_hash(hidden)
        task = {"url": p["url"], "site_type": PAGE_TYPE, "truth": truth0,
                "label_sources": {k: list(v) for k, v in srcs.items()}, "hidden": hidden}
        dropped = _LAB.common.clean_truth(task, visible_only=True)
        return {**out, "why": None if task["truth"] else "no label left", "truth": task["truth"],
                "label_sources": task["label_sources"], "dropped": dropped, "conflicts": len(conflicts),
                "text_hash": th, "template": lib.template_id(raw), "hidden_bytes": len(hidden.encode("utf-8"))}
    except Exception as e:
        return {**out, "why": f"error {type(e).__name__}: {str(e)[:120]}"}


def cmd_label(a):
    R = a.round
    pages = [p for p in lib.read_jsonl(W(R, "work", "pages_index.jsonl")) if not p["holdout"] and not p["blocked"] and p["path"]]
    # build_dataset: duplicate URLs (normalised) are skipped before labelling
    seen, todo_all = set(), []
    for p in pages:
        nu = lib.norm_url(p["url"])
        if nu in seen:
            continue
        seen.add(nu)
        todo_all.append(p)
    if a.only_domains:
        keep = set(open(a.only_domains, encoding="utf-8").read().split())
        todo_all = [p for p in todo_all if p["domain"] in keep]
    out_path = W(R, "work", "labels.jsonl")
    done = set()
    if os.path.exists(out_path):
        for r in lib.read_jsonl(out_path):
            done.add(r["url"])
    todo = [p for p in todo_all if p["url"] not in done]
    if a.limit:
        todo = todo[: max(0, a.limit - len(done))]
    log(f"label: {len(todo_all)} pages to label in all, {len(done)} done, {len(todo)} now, {a.workers} workers")
    t0 = time.time()
    n = 0
    with open(out_path, "a", encoding="utf-8", newline="\n") as f:
        if a.workers > 1:
            import multiprocessing as mp
            with mp.get_context("spawn").Pool(a.workers, initializer=_init_labeler) as pool:
                for r in pool.imap_unordered(label_one, todo, chunksize=4):
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    n += 1
                    if n % 500 == 0:
                        f.flush()
                        log(f"  labelled {n}/{len(todo)} ({(time.time() - t0) / n:.2f} s a page wall)")
                    if os.path.exists(W(R, "work", "STOP")):
                        log("STOP file: stopping cleanly")
                        pool.terminate()
                        break
        else:
            _init_labeler()
            for p in todo:
                f.write(json.dumps(label_one(p), ensure_ascii=False) + "\n")
                n += 1
    log(f"label: {n} pages in {time.time() - t0:.0f} s")


# ------------------------------------------------------------------ split
def _alloc(counts, total, floor=3, cap_share=0.2):
    """Shops per language: every language gives the same share of its eligible shops (proportional), at least `floor`
    when it has them, and no language above cap_share of the set."""
    cap = max(floor, int(cap_share * total))
    out = {k: min(v, floor) for k, v in counts.items() if v > 0}
    rest = total - sum(out.values())
    while rest > 0:
        open_ = [k for k in out if out[k] < min(counts[k], cap)]
        if not open_:
            break
        k = min(open_, key=lambda k: (out[k] / counts[k], -counts[k], k))
        out[k] += 1
        rest -= 1
    return out


def pick_groups(groups, target, rnd, lang_of, plat_of):
    """Whole template groups, about `target` shops: per language a proportional quota (_alloc), filled round-robin over
    platforms with random groups. groups: {gid: [domains]}."""
    by_lang = collections.defaultdict(list)
    for g, ds in groups.items():
        by_lang[lang_of(ds)].append(g)
    avail = {L: sum(len(groups[g]) for g in gs) for L, gs in by_lang.items()}
    quota = _alloc(avail, target)
    chosen = []
    for L in sorted(by_lang):
        gs = sorted(by_lang[L])
        rnd.shuffle(gs)
        by_plat = collections.defaultdict(list)
        for g in gs:
            by_plat[plat_of(groups[g])].append(g)
        plats = sorted(by_plat, key=lambda k: (-len(by_plat[k]), k))
        got = 0
        while got < quota.get(L, 0) and any(by_plat.values()):
            for pl in plats:
                if by_plat[pl] and got < quota[L]:
                    g = by_plat[pl].pop()
                    if got + len(groups[g]) > quota[L] + 2 and got > 0:
                        continue  # a group that overshoots the quota by more than 2 shops waits
                    chosen.append(g)
                    got += len(groups[g])
            plats = [pl for pl in plats if by_plat[pl]]
    return chosen


def cmd_split(a):
    R = a.round
    idx = {p["url"]: p for p in lib.read_jsonl(W(R, "work", "pages_index.jsonl"))}
    labels = list(lib.read_jsonl(W(R, "work", "labels.jsonl")))
    order = {u: i for i, u in enumerate(idx)}           # CSV order = record order, as in an export
    labels.sort(key=lambda r: order[r["url"]])
    st = collections.Counter()
    pages, seen_text = [], set()
    for r in labels:
        st["pages labelled"] += 1
        if r.get("why") and r["why"] != "no label left":
            st[r["why"] if not r["why"].startswith("error") else "error"] += 1
            continue
        th = r["text_hash"]
        if th is not None and th in seen_text:
            st["duplicate content"] += 1
            continue
        seen_text.add(th)
        if not r.get("truth"):
            st["no label left"] += 1
            continue
        st["labels dropped (not visible / implausible)"] += r.get("dropped", 0)
        p = idx[r["url"]]
        pages.append({"url": r["url"], "domain": r["domain"], "template": r["template"], "language": p["language"],
                      "platform": p["platform"], "v5_seen": p["v5_seen"], "path": r["path"], "truth": r["truth"],
                      "label_sources": r["label_sources"], "hidden_bytes": r.get("hidden_bytes")})
    # template groups exactly as build_dataset.split_groups (a template on > max_group_share of pages: split by domain)
    group_of, split_by_domain = bd.split_groups(pages, a.max_group_share)
    groups = collections.defaultdict(set)
    for p in pages:
        groups[group_of[p["domain"]]].add(p["domain"])
    seen_dom = {p["domain"] for p in pages if p["v5_seen"]}
    dom_lang, dom_plat = {}, {}
    for p in pages:
        dom_lang.setdefault(p["domain"], p["language"] or "?")
        dom_plat.setdefault(p["domain"], p["platform"] or "?")

    def lang_of(ds):
        return collections.Counter(dom_lang[d] for d in ds).most_common(1)[0][0]

    def plat_of(ds):
        return collections.Counter(dom_plat[d] for d in ds).most_common(1)[0][0]
    eligible = {g: sorted(ds) for g, ds in groups.items() if not (ds & seen_dom) and len(ds) <= a.max_eval_group}
    st["groups"] = len(groups)
    st["groups eligible for dev/test (all shops unseen, <= max_eval_group shops)"] = len(eligible)
    st["shops eligible for dev/test"] = sum(len(v) for v in eligible.values())
    rnd = random.Random(a.seed)
    test_g = pick_groups(eligible, a.test_shops, rnd, lang_of, plat_of)
    rest = {g: v for g, v in eligible.items() if g not in set(test_g)}
    dev_g = pick_groups(rest, a.dev_shops, rnd, lang_of, plat_of)
    split_dom = {}
    for g in test_g:
        for d in eligible[g]:
            split_dom[d] = "test"
    for g in dev_g:
        for d in eligible[g]:
            split_dom[d] = "dev"
    out = {"train": [], "dev": [], "test": []}
    by_dom = collections.defaultdict(list)
    for p in pages:
        by_dom[p["domain"]].append(p)
    for d in sorted(by_dom):
        out[split_dom.get(d, "train")] += bd.pick_spread(by_dom[d], a.max_per_domain, rnd)
    st["capped: per domain"] = len(pages) - sum(len(v) for v in out.values())
    tpl_n, capped = collections.Counter(), []
    for p in out["train"]:
        t = p["template"]
        if t and tpl_n[t] >= a.max_per_template:
            st["capped: per template"] += 1
            continue
        tpl_n[t] += 1
        capped.append(p)
    out["train"] = capped
    # the same leak assertion as build_dataset.assign_splits
    dom_split, tpl_split = collections.defaultdict(set), collections.defaultdict(set)
    for s, v in out.items():
        for p in v:
            dom_split[p["domain"]].add(s)
            if p["template"] and p["template"] not in split_by_domain:
                tpl_split[p["template"]].add(s)
    leaks = [d for d, s in dom_split.items() if len(s) > 1] + [t for t, s in tpl_split.items() if len(s) > 1]
    assert not leaks, f"split leak: {leaks[:5]}"
    assert not any(p["v5_seen"] for s in ("dev", "test") for p in out[s]), "a v5-seen shop in dev/test"
    man = []
    for s, v in out.items():
        for p in v:
            man.append({"url": p["url"], "domain": p["domain"], "split": s, "template": p["template"], "language": p["language"],
                        "platform": p["platform"], "v5_seen": p["v5_seen"], "path": p["path"], "truth": p["truth"],
                        "label_sources": p["label_sources"], "hidden_bytes": p["hidden_bytes"]})
    lib.write_jsonl(W(R, "work", "split.jsonl"), man)
    summary = {"counts": dict(st), "templates_split_by_domain": split_by_domain,
               "pages": {k: len(v) for k, v in out.items()}, "domains": {k: len({p["domain"] for p in v}) for k, v in out.items()},
               "params": {k: getattr(a, k) for k in ("test_shops", "dev_shops", "max_eval_group", "max_group_share",
                                                      "max_per_domain", "max_per_template", "seed")}}
    lib.write_json(W(R, "work", "split_summary.json"), summary)
    print(json.dumps(summary, indent=1, ensure_ascii=False))


# ------------------------------------------------------------------ tasks and rows, in shards
def task_of(p):
    """The task build_dataset.py writes: markup-free HTML recomputed from the stored page, labels from the label pass."""
    import common  # bench/common (added to sys.path by the Labeler / lib.add_paths)
    raw = bd.read_html(p["path"])
    return {"url": p["url"], "site_type": PAGE_TYPE, "truth": p["truth"], "label_sources": p["label_sources"],
            "hidden": common.hide(raw), "_domain": p["domain"], "_template": p["template"], "_hard": False,
            "_laya_wrong": [], "_tags": ["seed"], "_date": None}


def make_train(tasks, out_dir, exclude_tasks, exclude_only, workers, log_path):
    cmd = [sys.executable, "-X", "utf8", os.path.join(lib.AI, "make_train.py"), "--tasks", tasks, "--only-type", PAGE_TYPE,
           "--kinds", "pick", "--exclude-tasks", exclude_tasks, "--exclude-only", exclude_only, "--out", out_dir,
           "--workers", str(workers)]
    t0 = time.time()
    r = subprocess.run(cmd, env={**os.environ, **bd.ROW_ENV}, cwd=lib.REPO, capture_output=True, text=True, encoding="utf-8")
    lg = (r.stdout or "") + (r.stderr or "")
    open(log_path, "w", encoding="utf-8").write(" ".join(cmd) + "\n" + lg)
    if r.returncode != 0:
        raise SystemExit(f"STOP: ai/make_train.py failed ({log_path})\n" + lg[-1500:])
    return lg, time.time() - t0


def cmd_rows(a):
    lib.add_paths()
    R, T = a.round, a.tmp
    os.makedirs(T, exist_ok=True)
    os.makedirs(W(R, "tasks"), exist_ok=True)
    os.makedirs(W(R, "rows", "shards"), exist_ok=True)
    os.makedirs(W(R, "logs"), exist_ok=True)
    man = list(lib.read_jsonl(W(R, "work", "split.jsonl")))
    by = collections.defaultdict(list)
    for p in man:
        by[p["split"]].append(p)
    empty = W(R, "work", "empty.jsonl")
    open(empty, "w").close()
    # host-level exclusions for every shard: dev + test hosts and every blocked host (gates.json files)
    excl = W(R, "work", "exclude_hosts.jsonl")
    if not os.path.exists(excl):
        hs = {lib.host(p["url"]) for s in ("dev", "test") for p in by[s]}
        lib.write_jsonl(excl, [{"url": f"https://{h}/"} for h in sorted(hs)])
    exclude_only = ",".join([excl, W(R, "work", "blocked_hosts.jsonl")])
    timings = json.load(open(W(R, "work", "timings.json"))) if os.path.exists(W(R, "work", "timings.json")) else {}
    # dev and test tasks (kept) and their rows
    for s in ("dev", "test"):
        tp = W(R, "tasks", f"{s}.jsonl")
        if not os.path.exists(tp + ".done"):
            ok, why = floors_ok(T, W(R, "tasks"))
            need = sum(p.get("hidden_bytes") or 0 for p in by[s]) / 1024 ** 3
            if not ok or shutil.disk_usage(os.path.realpath(W(R, "tasks"))).free / 1024 ** 3 - need < (1.5 if os.path.realpath(W(R, "tasks"))[:1].upper() == "C" else 3.0):
                log(f"STOP: {s} tasks ({need:.2f} GB) would pass a disk floor: {why}")
                sys.exit(4)
            t0 = time.time()
            lib.write_jsonl(tp, (task_of(p) for p in by[s]))
            open(tp + ".done", "w").write(str(len(by[s])))
            timings[f"tasks_{s}_s"] = round(time.time() - t0, 1)
        rp = W(R, "rows", f"{s}.jsonl")
        if by[s] and not os.path.exists(rp):
            tmp = W(T, f"rows_{s}")
            lg, sec = make_train(tp, tmp, tp, empty, a.workers, W(R, "logs", f"make_train_{s}.log"))
            failed = lg.count("ROWS-FAILED")
            shutil.move(W(tmp, "test.jsonl"), rp)  # C: scratch -> D: round: a copy, not a rename
            shutil.rmtree(tmp, ignore_errors=True)
            timings[f"rows_{s}_s"] = round(sec, 1)
            timings[f"rows_{s}_failed_pages"] = failed
            log(f"{s}: {len(by[s])} pages -> rows in {sec:.0f} s, {failed} failed pages")
        lib.write_json(W(R, "work", "timings.json"), timings)
    if a.only_eval:
        return
    # train in shards: tasks -> rows -> delete the tasks
    train = by["train"]
    shards = [train[i:i + a.shard_pages] for i in range(0, len(train), a.shard_pages)]
    log(f"train: {len(train)} pages in {len(shards)} shards of {a.shard_pages}")
    open(W(R, "work", "split.n_train_shards"), "w").write(str(len(shards)))
    for i, sh in enumerate(shards):
        done = W(R, "rows", "shards", f"shard_{i:03d}.done")
        if os.path.exists(done):
            continue
        if os.path.exists(W(R, "work", "STOP")):
            log("STOP file: stopping cleanly before shard %d" % i)
            return
        ok, why = floors_ok(T, W(R, "rows"))
        if not ok:
            log(f"STOP: disk floor reached before shard {i}: {why}")
            sys.exit(4)
        t0 = time.time()
        sdir = W(T, f"shard_{i:03d}")
        os.makedirs(sdir, exist_ok=True)
        stasks = W(sdir, "train_tasks.jsonl")
        lib.write_jsonl(stasks, (task_of(p) for p in sh))
        t_tasks = time.time() - t0
        task_mb = os.path.getsize(stasks) / 1024 ** 2
        lg, sec = make_train(stasks, W(sdir, "rows"), empty, exclude_only, a.workers, W(R, "logs", f"make_train_shard_{i:03d}.log"))
        excluded = [l for l in lg.splitlines() if l.startswith("excluded ")]
        if excluded and not excluded[0].startswith("excluded 0 "):
            raise SystemExit(f"STOP: make_train excluded pages from shard {i} that the split put in train: {excluded[0]}")
        failed = lg.count("ROWS-FAILED")
        shutil.move(W(sdir, "rows", "train.jsonl"), W(R, "rows", "shards", f"shard_{i:03d}.jsonl"))
        stats = json.load(open(W(sdir, "rows", "stats.json")))
        shutil.rmtree(sdir, ignore_errors=True)
        info = {"pages": len(sh), "tasks_mb": round(task_mb, 1), "seconds_tasks": round(t_tasks, 1), "seconds_rows": round(sec, 1),
                "failed_pages": failed, "stats": stats, "floors_after": floors_ok(T, W(R, "rows"), wait_s=0)[1]}
        json.dump(info, open(done, "w"))
        log(f"shard {i + 1}/{len(shards)}: {len(sh)} pages, tasks {task_mb:.0f} MB in {t_tasks:.0f} s, rows {sec:.0f} s, "
            f"{failed} failed; {info['floors_after']}")
    log("ROWS-OK")


# ------------------------------------------------------------------ finish: train.jsonl, half, combos, data card
def domain_of_row(line):
    return lib.domain(json.loads(line)["state"]["url"])


def cmd_finish(a):
    R = a.round
    man = list(lib.read_jsonl(W(R, "work", "split.jsonl")))
    shard_files = sorted(f for f in os.listdir(W(R, "rows", "shards")) if f.endswith(".jsonl"))
    n_split = int(open(W(R, "work", "split.n_train_shards")).read()) if os.path.exists(W(R, "work", "split.n_train_shards")) else None
    done = sorted(f for f in os.listdir(W(R, "rows", "shards")) if f.endswith(".done"))
    if n_split is not None and len(done) != n_split:
        sys.exit(f"STOP: {len(done)} of {n_split} train shards done; run `rows` again first")
    # shops on a list the gates do not hold but a cautious reader would (the fresh set's candidate list): out of train
    excl = set()
    for p in filter(None, a.exclude_lists.split(",")):
        if os.path.exists(p):
            excl |= {lib.domain(u) for u in _urls_iter(p) if u}
    hit = {q["domain"] for q in man if q["split"] == "train" and q["domain"] in excl}
    if hit:
        for q in man:
            if q["domain"] in hit:
                q["split"], q["excluded_by"] = "excluded", "candidate list: " + a.exclude_lists
        lib.write_jsonl(W(R, "work", "split.jsonl"), man)
        log(f"excluded from train: {len(hit)} shops on the candidate lists ({sorted(hit)})")
    lines, dropped = [], 0
    for f in shard_files:
        with open(W(R, "rows", "shards", f), encoding="utf-8") as fh:
            for l in fh:
                if not l.strip():
                    continue
                if excl and domain_of_row(l) in excl:
                    dropped += 1
                    continue
                lines.append(l if l.endswith("\n") else l + "\n")
    rnd = random.Random(a.seed)
    rnd.shuffle(lines)  # build_dataset.py shuffles the final train rows with its --seed (7)
    with open(W(R, "rows", "train.jsonl"), "w", encoding="utf-8", newline="\n") as f:
        f.writelines(lines)
    # half of the new train shops, chosen by shop (seeded)
    train_shops = sorted({p["domain"] for p in man if p["split"] == "train"})
    hr = random.Random(a.seed + 1)
    half = set(hr.sample(train_shops, len(train_shops) // 2))
    open(W(R, "rows", "half_shops.txt"), "w", encoding="utf-8", newline="\n").write("\n".join(sorted(half)) + "\n")
    nh = 0
    with open(W(R, "rows", "train_half.jsonl"), "w", encoding="utf-8", newline="\n") as f:
        for l in lines:
            if domain_of_row(l) in half:
                f.write(l)
                nh += 1
    q_all = sum(len(json.loads(l)["expected"]) for l in lines)
    q_half = 0
    with open(W(R, "rows", "train_half.jsonl"), encoding="utf-8") as f:
        for l in f:
            q_half += len(json.loads(l)["expected"])
    # data card in build_dataset.py's format (+ what this round adds)
    splits = collections.defaultdict(list)
    for p in man:
        splits[p["split"]].append(p)
    fields = collections.Counter(f for p in man if p["split"] != "excluded" for f in p["truth"])
    inv = json.load(open(W(R, "work", "inventory.json")))
    ss = json.load(open(W(R, "work", "split_summary.json")))
    timings = json.load(open(W(R, "work", "timings.json"))) if os.path.exists(W(R, "work", "timings.json")) else {}
    shard_info = [json.load(open(W(R, "rows", "shards", f.replace(".jsonl", ".done")))) for f in shard_files]
    failed = sum(s["failed_pages"] for s in shard_info) + timings.get("rows_dev_failed_pages", 0) + timings.get("rows_test_failed_pages", 0)

    def count_q(path):
        n = q = 0
        if os.path.exists(path):
            for l in open(path, encoding="utf-8"):
                if l.strip():
                    n += 1
                    q += len(json.loads(l)["expected"])
        return n, q
    dev_n, dev_q = count_q(W(R, "rows", "dev.jsonl"))
    test_n, test_q = count_q(W(R, "rows", "test.jsonl"))
    policy = lib.load_policy()
    card = {
        "round": os.path.basename(os.path.abspath(R)), "page_type": PAGE_TYPE, "built": time.strftime("%Y-%m-%d %H:%M"),
        "git": lib.git_commit(), "export": inv["seeds"], "export_window": None, "origin": "internal",
        "label_sources_used": ["markup"], "ai_written_labels": False,
        "policy": {k: v for k, v in policy.items() if k != "about"},
        "counts": ss["counts"], "pages": {k: len(v) for k, v in splits.items()},
        "domains": {k: len({p["domain"] for p in v}) for k, v in splits.items()},
        "hard_pages": {k: 0 for k in splits},
        "fields_labelled": dict(fields.most_common()),
        "fields_labelled_without_authorization": dict(fields.most_common()),
        "fields_labelled_with_authorization": None,
        "laya_served_answers_judged": 0, "laya_served_answers_wrong": 0,
        "templates_split_by_domain": ss["templates_split_by_domain"],
        "blocked_hosts": inv["blocked_hosts"], "split_check": "no domain or template in two splits",
        "rows_failed_pages": failed,
        "rows": {"train_base": len(lines), "hard_copies": 0, "replay": 0, "train": len(lines), "test": test_n, "dev": dev_n,
                 "questions_train": q_all, "questions_dev": dev_q, "questions_test": test_q,
                 "train_half": nh, "questions_train_half": q_half},
        "row_env": bd.ROW_ENV,
        "seed_round": {"builder": "training/seed_round.py (build_dataset.py's labelling, split groups and make_train call)",
                       "excluded_from_train": {"shops": sorted(hit), "rows_dropped": dropped, "lists": a.exclude_lists},
                       "inventory": inv, "split_params": ss["params"], "timings": timings,
                       "shards": len(shard_info), "seconds_rows_shards": round(sum(s["seconds_rows"] for s in shard_info), 1),
                       "seconds_tasks_shards": round(sum(s["seconds_tasks"] for s in shard_info), 1)},
    }
    lib.write_json(W(R, "data_card.json"), card)
    write_combos(R, a.old_rows, lines_new=len(lines), lines_half=nh)
    for f in shard_files:  # the shard rows are now in train.jsonl (their .done files keep the timings)
        os.remove(W(R, "rows", "shards", f))
    print(json.dumps(card["rows"]))
    print(f"FINISH-OK {R}")


COMBO_SH = r"""#!/usr/bin/env bash
# PREREG step 2 training files, built on the pod from files pushed there (the PC keeps no concatenated copies).
# The trainer shuffles its items every epoch (laya.train: random.Random(seed + epoch).shuffle), so order is irrelevant
# and a plain concatenation is the whole recipe. Line counts and sha256 of the inputs are in combos.json.
#   OLD=/workspace/prod-v5-rows/train.jsonl NEW_DIR=/workspace/pod/rows bash make_combos.sh
set -euo pipefail
OLD=${OLD:-/workspace/prod-v5-rows/train.jsonl}
NEW_DIR=${NEW_DIR:-/workspace/pod/rows}
check() { [ "$(wc -l < "$1")" -eq "$2" ] || { echo "MISMATCH $1: $(wc -l < "$1") lines, expected $2"; exit 1; }; }
check "$OLD" __OLD__
check "$NEW_DIR/train.jsonl" __NEW__
check "$NEW_DIR/train_half.jsonl" __HALF__
cat "$OLD" "$NEW_DIR/train_half.jsonl" > "$NEW_DIR/train_old_half.jsonl"
cat "$OLD" "$NEW_DIR/train.jsonl" > "$NEW_DIR/train_old_all.jsonl"
check "$NEW_DIR/train_old_half.jsonl" __OLDHALF__
check "$NEW_DIR/train_old_all.jsonl" __OLDALL__
echo COMBOS-OK
"""


def write_combos(R, old_rows, lines_new, lines_half):
    n_old = sum(1 for l in open(old_rows, encoding="utf-8") if l.strip())
    q_old = sum(len(json.loads(l)["expected"]) for l in open(old_rows, encoding="utf-8") if l.strip())
    man = {"about": "PREREG step 2 inputs. 'old' = prod-v5's rows as trained on 24 Oct; 'new' = this round's train rows; "
                    "'half' = the new rows of a random half of the new train shops (rows/half_shops.txt). "
                    "make_combos.sh concatenates them on the pod.",
           "files": {"old": {"path": os.path.abspath(old_rows), "lines": n_old, "questions": q_old, "sha256": lib.sha256_file(old_rows)},
                     "new": {"path": W(R, "rows", "train.jsonl"), "lines": lines_new, "sha256": lib.sha256_file(W(R, "rows", "train.jsonl"))},
                     "half": {"path": W(R, "rows", "train_half.jsonl"), "lines": lines_half,
                              "sha256": lib.sha256_file(W(R, "rows", "train_half.jsonl"))}},
           "combos": {"v5_recipe": ["old"], "new_only": ["new"], "old_plus_half": ["old", "half"], "old_plus_all": ["old", "new"]}}
    lib.write_json(W(R, "rows", "combos.json"), man)
    sh = (COMBO_SH.replace("__OLDHALF__", str(n_old + lines_half)).replace("__OLDALL__", str(n_old + lines_new))
          .replace("__OLD__", str(n_old)).replace("__NEW__", str(lines_new)).replace("__HALF__", str(lines_half)))
    open(W(R, "rows", "make_combos.sh"), "w", encoding="utf-8", newline="\n").write(sh)


# ------------------------------------------------------------------ add-on round: more shops, same dev and test
def cmd_addon_split(a):
    """New shops for a round whose dev and test are fixed (the base rounds'). A new shop is left out when it may not be
    trained on (forbidden_domains of every base round), when one of its pages has a template of a base dev/test page,
    or when a page repeats a base page's text. A held-out slice of whole template groups (split "test") is drawn once
    and kept in work/held_shops.txt: later calls keep it and leave out new shops that share a template with it."""
    R = a.round
    bases = [b for b in a.base_rounds.split(",") if b]
    idx = {p["url"]: p for p in lib.read_jsonl(W(R, "work", "pages_index.jsonl"))}
    order = {u: i for i, u in enumerate(idx)}
    labels = [r for r in lib.read_jsonl(W(R, "work", "labels.jsonl")) if r["url"] in order]
    labels.sort(key=lambda r: order[r["url"]])
    forbidden, base_tpl, base_text = set(), set(), set()
    for b in bases:
        forbidden |= forbidden_domains(b, a.seeds)
        for q in lib.read_jsonl(W(b, "work", "split.jsonl")):
            if q["split"] in ("dev", "test") and q.get("template"):
                base_tpl.add(q["template"])
        for q in lib.read_jsonl(W(b, "work", "labels.jsonl")):
            if q.get("text_hash") is not None:
                base_text.add(q["text_hash"])
    st = collections.Counter()
    pages, seen_text = [], set()
    for r in labels:
        st["pages labelled"] += 1
        if r.get("why") and r["why"] != "no label left":
            st[r["why"] if not r["why"].startswith("error") else "error"] += 1
            continue
        th = r["text_hash"]
        if th is not None and (th in seen_text or th in base_text):
            st["duplicate content" if th in seen_text else "duplicate of a base-round page"] += 1
            continue
        seen_text.add(th)
        if not r.get("truth"):
            st["no label left"] += 1
            continue
        st["labels dropped (not visible / implausible)"] += r.get("dropped", 0)
        p = idx[r["url"]]
        pages.append({"url": r["url"], "domain": r["domain"], "template": r["template"], "language": p["language"],
                      "platform": p["platform"], "v5_seen": p["v5_seen"], "path": r["path"], "truth": r["truth"],
                      "label_sources": r["label_sources"], "hidden_bytes": r.get("hidden_bytes")})
    out_dom = {}
    for p in pages:
        if p["domain"] in forbidden:
            out_dom.setdefault(p["domain"], "forbidden (gate, answer-key or candidate list, or a base dev/test shop)")
        elif p["template"] and p["template"] in base_tpl:
            out_dom.setdefault(p["domain"], "shares a template with a base dev/test page")
    group_of, split_by_domain = bd.split_groups(pages, a.max_group_share)
    assert not split_by_domain, f"a template on more than {a.max_group_share:.0%} of the pages: {split_by_domain[:3]}"
    groups = collections.defaultdict(set)
    for p in pages:
        groups[group_of[p["domain"]]].add(p["domain"])
    dom_lang, dom_plat, dom_seen, dom_tpl = {}, {}, {}, collections.defaultdict(set)
    for p in pages:
        dom_lang.setdefault(p["domain"], p["language"] or "?")
        dom_plat.setdefault(p["domain"], p["platform"] or "?")
        dom_seen[p["domain"]] = dom_seen.get(p["domain"], False) or bool(p["v5_seen"])
        if p["template"]:
            dom_tpl[p["domain"]].add(p["template"])
    held_path = W(R, "work", "held_shops.txt")
    rnd = random.Random(a.seed)
    if os.path.exists(held_path):
        held = set(open(held_path, encoding="utf-8").read().split())
        st["held-out shops kept from an earlier call"] = len(held)
    else:
        def lang_of(ds):
            return collections.Counter(dom_lang[d] for d in ds).most_common(1)[0][0]

        def plat_of(ds):
            return collections.Counter(dom_plat[d] for d in ds).most_common(1)[0][0]
        eligible = {g: sorted(ds) for g, ds in groups.items()
                    if len(ds) <= a.max_eval_group and not any(d in out_dom or dom_seen[d] for d in ds)}
        st["groups eligible for the held-out slice"] = len(eligible)
        held = {d for g in pick_groups(eligible, a.held_shops, rnd, lang_of, plat_of) for d in eligible[g]}
        open(held_path, "w", encoding="utf-8", newline="\n").write("\n".join(sorted(held)) + "\n")
    held_tpl = {t for d in held for t in dom_tpl.get(d, ())}
    for d in dom_tpl:
        if d not in held and d not in out_dom and dom_tpl[d] & held_tpl:
            out_dom[d] = "shares a template with a held-out shop"
    for d, why in out_dom.items():
        st["shops left out: " + why] += 1
    out = {"train": [], "test": []}
    by_dom = collections.defaultdict(list)
    for p in pages:
        by_dom[p["domain"]].append(p)
    for d in sorted(by_dom):
        if d in held:
            out["test"] += bd.pick_spread(by_dom[d], a.max_per_domain, rnd)
        elif d not in out_dom:
            out["train"] += bd.pick_spread(by_dom[d], a.max_per_domain, rnd)
    tpl_n, capped = collections.Counter(), []
    for p in out["train"]:
        t = p["template"]
        if t and tpl_n[t] >= a.max_per_template:
            st["capped: per template"] += 1
            continue
        tpl_n[t] += 1
        capped.append(p)
    out["train"] = capped
    tr_dom, tr_tpl = {p["domain"] for p in out["train"]}, {p["template"] for p in out["train"] if p["template"]}
    te_tpl = {p["template"] for p in out["test"] if p["template"]}
    assert not (tr_dom & held) and not (tr_tpl & te_tpl) and not (tr_tpl & base_tpl) and not (tr_dom & forbidden), "add-on split leak"
    man = [{"url": p["url"], "domain": p["domain"], "split": s, "template": p["template"], "language": p["language"],
            "platform": p["platform"], "v5_seen": p["v5_seen"], "path": p["path"], "truth": p["truth"],
            "label_sources": p["label_sources"], "hidden_bytes": p["hidden_bytes"]} for s, v in out.items() for p in v]
    lib.write_jsonl(W(R, "work", "split.jsonl"), man)
    summary = {"counts": dict(st), "templates_split_by_domain": [], "base_rounds": [os.path.abspath(b) for b in bases],
               "forbidden_domains": len(forbidden), "base_dev_test_templates": len(base_tpl),
               "pages": {k: len(v) for k, v in out.items()}, "domains": {k: len({p["domain"] for p in v}) for k, v in out.items()},
               "languages_test": dict(collections.Counter(dom_lang[d] for d in {p["domain"] for p in out["test"]}).most_common(12)),
               "params": {k: getattr(a, k) for k in ("held_shops", "max_eval_group", "max_group_share", "max_per_domain",
                                                      "max_per_template", "seed")}}
    lib.write_json(W(R, "work", "split_summary.json"), summary)
    print(json.dumps(summary, indent=1, ensure_ascii=False))


def cmd_addon_finish(a):
    """The add-on's train shards -> one shuffled rows file (<out>/<name>.jsonl) and its card. Nothing else is rebuilt."""
    R = a.round
    n_split = int(open(W(R, "work", "split.n_train_shards")).read())
    sd = W(R, "rows", "shards")
    done = sorted(f for f in os.listdir(sd) if f.endswith(".done"))
    if len(done) != n_split:
        sys.exit(f"STOP: {len(done)} of {n_split} train shards done; run `rows` again first")
    man = list(lib.read_jsonl(W(R, "work", "split.jsonl")))
    train_dom = {p["domain"] for p in man if p["split"] == "train"}
    lines = []
    for f in sorted(x for x in os.listdir(sd) if x.endswith(".jsonl")):
        with open(W(sd, f), encoding="utf-8") as fh:
            lines += [l if l.endswith("\n") else l + "\n" for l in fh if l.strip()]
    stray = {domain_of_row(l) for l in lines} - train_dom
    assert not stray, f"rows of shops the split did not put in train: {sorted(stray)[:5]}"
    random.Random(a.seed).shuffle(lines)
    os.makedirs(a.out, exist_ok=True)
    outp = W(a.out, a.name + ".jsonl")
    with open(outp, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(lines)
    shard_info = [json.load(open(W(sd, f))) for f in done]
    card = {"round": os.path.abspath(R), "file": outp, "built": time.strftime("%Y-%m-%d %H:%M"), "git": lib.git_commit(),
            "label_sources_used": ["markup"], "ai_written_labels": False, "row_env": bd.ROW_ENV,
            "split": json.load(open(W(R, "work", "split_summary.json"))), "inventory": json.load(open(W(R, "work", "inventory.json"))),
            "rows": row_stats(outp), "rows_failed_pages": sum(s["failed_pages"] for s in shard_info),
            "sha256": lib.sha256_file(outp)}
    lib.write_json(W(R, "data_card.json"), card)
    for f in os.listdir(sd):
        if f.endswith(".jsonl"):
            os.remove(W(sd, f))
    print(json.dumps(card["rows"]))
    print(f"ADDON-OK {outp}")


# ------------------------------------------------------------------ audit sample
# ------------------------------------------------------------------ prod-v5's own pages, rebuilt with today's code
def forbidden_domains(R, seeds):
    """Every shop that may not be trained on: the tooling's gate files, the seed holdout column, the answer-key and
    candidate lists (fresh, lockbox, seed holdouts.json) and this round's dev and test shops. URLs only are read."""
    import re as _re
    rr = lib.run_root()
    out = {lib.domain(h) for h in bd.hosts_of(gate_files()) if h}
    for r in csv.DictReader(open(W(seeds, "ecommerce_domains.csv"), encoding="utf-8")):
        if (r.get("holdout") or "").strip():
            out.add(lib.domain(r["domain"]))
    lists = [W(rr, "fresh", "corpus", "manifest.jsonl"), W(rr, "gold", "fresh_urls.jsonl"),
             W(rr, "lockbox", "product_lockbox_raw.jsonl"), W(rr, "lockbox", "corpus", "manifest.jsonl")]
    lists += [p for p in sorted(__import__("glob").glob(W(rr, "gold", "gold_*.jsonl"))) if not p.endswith("gold_train.jsonl")]
    for p in lists:
        if os.path.exists(p):
            out |= {lib.domain(u) for u in _urls_iter(p) if u}
    for p in [W(rr, "lockbox", f) for f in ("lockbox_urls.json", "urls.json", "urls2.json", "candidates.json", "candidates2.json")] \
            + [W(seeds, "work", "holdouts.json")]:
        if os.path.exists(p):
            txt = open(p, encoding="utf-8", errors="replace").read()
            out |= {lib.domain(h) for h in _re.findall(r"https?://([A-Za-z0-9.\-]+)", txt)}
            try:
                obj = json.loads(txt)
            except ValueError:
                obj = None
            stack = [obj]
            while stack:
                o = stack.pop()
                if isinstance(o, dict):
                    for k, v in o.items():
                        if _re.fullmatch(r"[a-z0-9\-]+(\.[a-z0-9\-]+)+", str(k).lower()):
                            out.add(lib.domain(str(k).lower()))
                        if k in ("host", "domain") and isinstance(v, str):
                            out.add(lib.domain(v.lower()))
                        stack.append(v)
                elif isinstance(o, list):
                    stack += o
    for p in lib.read_jsonl(W(R, "work", "split.jsonl")):
        if p["split"] in ("dev", "test"):
            out.add(p["domain"])
    return out


def row_stats(path):
    """rows, questions, shops and questions per field of a rows file."""
    n = q = 0
    shops, per = set(), collections.Counter()
    with open(path, encoding="utf-8") as f:
        for l in f:
            if not l.strip():
                continue
            r = json.loads(l)
            n += 1
            q += len(r["expected"])
            per.update(r["expected"].keys())
            shops.add(lib.domain(r["state"]["url"]))
    return {"rows": n, "questions": q, "shops": len(shops), "per_field": dict(per.most_common())}


def cmd_old(a):
    """prod-v5's training pages (24,997 stored pages behind its 24 Oct rows) -> labels with today's labeller, exactly as
    the seed pages -> rows with this round's code and ROW_ENV -> rows/old_rebuilt.jsonl; then rows/new_only*.jsonl
    (train rows on pages not in old_rebuilt, norm_url on both sides) and the new entries of rows/combos.json."""
    global FLOORS_GB
    FLOORS_GB = {"C": a.floor_c, "D": a.floor_d}
    lib.add_paths()
    R, T = a.round, W(a.tmp, "old")
    os.makedirs(T, exist_ok=True)
    t_all = time.time()
    tim = {}
    # 1 the old pages and their stored html
    corp = {}
    for cdir in a.corpora.split(","):
        for r in lib.read_jsonl(W(cdir, "manifest.jsonl")):
            if r.get("ok") and r.get("file") and r["url"] not in corp:
                corp[r["url"]] = W(cdir, "html", r["file"])
    urls, seen = [], set()
    with open(a.old_rows, encoding="utf-8") as f:
        for l in f:
            u = json.loads(l)["state"]["url"]
            if u not in seen:
                seen.add(u)
                urls.append(u)
    st = collections.Counter({"old pages (24 Oct rows)": len(urls)})
    forb = forbidden_domains(R, a.seeds)
    pages, seen_nu = [], set()
    for u in urls:
        d = lib.domain(u)
        if u not in corp or not os.path.exists(corp[u]):
            st["no stored html"] += 1
            continue
        nu = lib.norm_url(u)
        if nu in seen_nu:
            st["duplicate url"] += 1
            continue
        seen_nu.add(nu)
        if d in forb:
            st["excluded: forbidden / dev / test shop"] += 1
            continue
        pages.append({"url": u, "domain": d, "path": corp[u]})
    log(f"old: {len(urls)} pages, {len(pages)} to label; {dict(st)}")
    # 2 labels (resumable), build_dataset's per-record body via label_one
    lab_path = W(T, "labels_old.jsonl")
    done = {r["url"] for r in lib.read_jsonl(lab_path)} if os.path.exists(lab_path) else set()
    todo = [p for p in pages if p["url"] not in done]
    t0 = time.time()
    if todo:
        import multiprocessing as mp
        with open(lab_path, "a", encoding="utf-8", newline="\n") as f, \
                mp.get_context("spawn").Pool(a.workers, initializer=_init_labeler) as pool:
            for i, r in enumerate(pool.imap_unordered(label_one, todo, chunksize=4), 1):
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                if i % 2000 == 0:
                    f.flush()
                    log(f"  labelled {i}/{len(todo)}")
    tim["label_s"] = round(time.time() - t0, 1)
    lab = {r["url"]: r for r in lib.read_jsonl(lab_path)}
    kept, seen_text = [], set()
    for p in pages:  # the order of the 24 Oct rows = record order
        r = lab[p["url"]]
        if r.get("why") and r["why"] != "no label left":
            st[r["why"] if not r["why"].startswith("error") else "error"] += 1
            continue
        if r["text_hash"] is not None and r["text_hash"] in seen_text:
            st["duplicate content"] += 1
            continue
        seen_text.add(r["text_hash"])
        if not r.get("truth"):
            st["no label left"] += 1
            continue
        kept.append({**p, "truth": r["truth"], "label_sources": r["label_sources"], "template": r["template"]})
    tpl = collections.Counter(p["template"] for p in kept if p["template"])
    st["templates over the 2,000-page train cap (not applied)"] = sum(1 for v in tpl.values() if v > 2000)
    log(f"old: {len(kept)} labelled pages kept; {dict(st)}")
    # 3 rows in shards, scratch under T, shard rows kept in T until the whole file is verified
    excl = ",".join([W(R, "work", "exclude_hosts.jsonl"), W(R, "work", "blocked_hosts.jsonl")])
    empty = W(R, "work", "empty.jsonl")
    shards = [kept[i:i + a.shard_pages] for i in range(0, len(kept), a.shard_pages)]
    open(W(T, "n_shards"), "w").write(f"{len(shards)} {a.shard_pages}")
    failed = 0
    t0 = time.time()
    for i, sh in enumerate(shards):
        out = W(T, f"rows_{i:03d}.jsonl")
        if os.path.exists(out + ".done"):
            failed += json.load(open(out + ".done"))["failed_pages"]
            continue
        need = 0.6 * len(sh) / 1500  # GB of task html for a shard, from this round's shards (measured 0.46-0.65)
        # D: holds a system-managed pagefile that grows into it under memory pressure (other jobs included): wait
        # for D: to be back above its floor (with 0.3 GB margin) before adding load, up to wait_floor_s
        t_w = time.time()
        while free_gb("D:/") < FLOORS_GB["D"] + 0.3 and time.time() - t_w < a.wait_floor_s:
            log(f"waiting: D: {free_gb('D:/'):.2f} GB free (floor {FLOORS_GB['D']} GB)")
            time.sleep(60)
        ok, why = floors_ok(T, W(R, "rows"), R)
        if not ok or free_gb("C:/") - need < FLOORS_GB["C"]:
            log(f"STOP: shard {i} would pass a disk floor: {why}")
            sys.exit(4)
        sdir = W(T, f"shard_{i:03d}")
        os.makedirs(sdir, exist_ok=True)
        stasks = W(sdir, "tasks.jsonl")
        lib.write_jsonl(stasks, (task_of(p) for p in sh))
        lg, sec = make_train(stasks, W(sdir, "rows"), empty, excl, a.workers, W(R, "logs", f"make_train_old_{i:03d}.log"))
        exl = [l for l in lg.splitlines() if l.startswith("excluded ")]
        if exl and not exl[0].startswith("excluded 0 "):
            raise SystemExit(f"STOP: make_train excluded pages from old shard {i}: {exl[0]}")
        nf = lg.count("ROWS-FAILED")
        failed += nf
        shutil.move(W(sdir, "rows", "train.jsonl"), out)
        shutil.rmtree(sdir, ignore_errors=True)
        json.dump({"pages": len(sh), "failed_pages": nf, "seconds": round(sec, 1)}, open(out + ".done", "w"))
        log(f"old shard {i + 1}/{len(shards)}: {len(sh)} pages, rows {sec:.0f} s, {nf} failed; {floors_ok(T, wait_s=0)[1]}")
    tim["rows_s"] = round(time.time() - t0, 1)
    lines = []
    for i in range(len(shards)):
        with open(W(T, f"rows_{i:03d}.jsonl"), encoding="utf-8") as fh:
            lines += [l if l.endswith("\n") else l + "\n" for l in fh if l.strip()]
    random.Random(a.seed).shuffle(lines)
    with open(W(R, "rows", "old_rebuilt.jsonl"), "w", encoding="utf-8", newline="\n") as f:
        f.writelines(lines)
    # 4 new_only: train rows whose page (norm_url of state.url) is not a page in old_rebuilt; half by shop
    old_pages = {lib.norm_url(json.loads(l)["state"]["url"]) for l in lines}
    half = set(open(W(R, "rows", "half_shops.txt"), encoding="utf-8").read().split())
    n_new = n_half = 0
    with open(W(R, "rows", "train.jsonl"), encoding="utf-8") as src, \
            open(W(R, "rows", "new_only.jsonl"), "w", encoding="utf-8", newline="\n") as fo, \
            open(W(R, "rows", "new_only_half.jsonl"), "w", encoding="utf-8", newline="\n") as fh:
        for l in src:
            u = json.loads(l)["state"]["url"]
            if lib.norm_url(u) in old_pages:
                continue
            fo.write(l)
            n_new += 1
            if lib.domain(u) in half:
                fh.write(l)
                n_half += 1
    # 5 combos.json: new files and combos, existing entries kept
    cj = json.load(open(W(R, "rows", "combos.json"), encoding="utf-8"))
    stats = {}
    for key, name in (("old_rebuilt", "old_rebuilt.jsonl"), ("new_only", "new_only.jsonl"), ("new_only_half", "new_only_half.jsonl")):
        p = W(R, "rows", name)
        s = row_stats(p)
        stats[key] = s
        cj["files"][key] = {"path": p, "lines": s["rows"], "questions": s["questions"], "sha256": lib.sha256_file(p)}
    cj["files"]["old_rebuilt"]["about"] = ("prod-v5's 24 Oct training pages, labelled with today's labeller from their "
                                          "stored html and rebuilt with this round's ROW_ENV")
    cj["files"]["new_only"]["about"] = "rows/train.jsonl minus pages in old_rebuilt (lib.norm_url of state.url)"
    cj["files"]["new_only_half"]["about"] = "new_only rows of shops in rows/half_shops.txt"
    cj["combos"].update({"b_rebuilt": ["old_rebuilt"], "c_rebuilt_half": ["old_rebuilt", "new_only_half"],
                         "d_rebuilt_all": ["old_rebuilt", "new_only"]})
    lib.write_json(W(R, "rows", "combos.json"), cj)
    stats["old_24oct"] = row_stats(a.old_rows)
    rep = {"counts": dict(st), "pages_kept": len(kept), "rows_failed_pages": failed, "row_env": bd.ROW_ENV,
           "timings": {**tim, "total_s": round(time.time() - t_all, 1)}, "stats": stats,
           "new_only": {"rows": n_new, "half_rows": n_half}}
    lib.write_json(W(R, "work", "old_rebuilt_report.json"), rep)
    print(json.dumps({k: v for k, v in rep.items() if k != "stats"}, indent=1))
    print("OLD-OK")


# ------------------------------------------------------------------ brand fix: the shop's own name as the brand label
# Spec rule (D3): the shop's name is the brand only when the shop is the brand. A blind audit (24 Nov) found 11 of 30
# brand labels wrong, 9 of them the shop's name while the page shows a real brand. Rule-based only: page markup and
# visible text; no model output writes or filters a label.
BRAND_WORDS = ["brand name", "торговая марка", "العلامة التجارية", "nhà sản xuất", "thương hiệu", "κατασκευαστής",
               "manufacturer", "производитель", "proizvajalec", "producător", "tillverkare", "proizvođač", "valmistaja",
               "hersteller", "fabricante", "fabricant", "fabrikant", "gamintojas", "produttore", "producteur", "productor",
               "producent", "produsent", "varumärke", "виробник", "üretici", "výrobce", "výrobca", "gyártó", "merkki",
               "márka", "mærke", "tootja", "vendor", "značka", "brand", "marke", "marque", "marca", "marka", "merek", "merk",
               "бренд", "μάρκα", "ブランド", "メーカー", "品牌", "브랜드", "제조사", "מותג", "ยี่ห้อ", "แบรนด์"]
BRAND_LINE_WIDE = re.compile(r"(?:^|\n)[ \t]*(?:" + "|".join(re.escape(w) for w in BRAND_WORDS) +
                             r")(?:[ \t]*[:：]\s*|[ \t]*\n[ \t]*)([^\n]{2,40})", re.I)
# brand-line values that are not brands (the top values by frequency, read by eye on 24 Nov; see brandfix --inspect)
LINE_JUNK = set()
# title-prefix dictionary entries that are ordinary words (same inspection)
DICT_JUNK = set()


def _alnum(s):
    return re.sub(r"[\W_]+", "", str(s or "")).lower()


def _is_shop(value, shops):
    """ai/engine.brand_check's test: equal, or contained either way when longer than 4 characters."""
    nb = _alnum(value)
    return bool(nb) and any(s == nb or (len(nb) > 4 and (nb in s or s in nb)) for s in shops)


def brand_features(p):
    """One labelled page -> its shop names (ai.engine.site_names on the real page, og:site_name included), the cut values
    of every brand line on the visible page, and its titles. Top-level for the spawn pool."""
    lib.add_paths()
    import engine
    from candidates import Page
    out = {"url": p["url"], "set": p["set"], "domain": p["domain"], "brand": p["truth"].get("brand")}
    try:
        raw = bd.read_html(p["path"])
        import common
        shops = engine.site_names(Page(raw, p["url"]), p["url"])
        vis = Page(common.hide(raw), p["url"])
        vals = []
        for m in BRAND_LINE_WIDE.finditer(vis.text(30000)):
            v = re.split(r"\s{2,}|\s[|/]\s", m.group(1).strip())[0].strip(" .,;")
            if v and _alnum(v):
                vals.append(v)
        h1 = [engine.clean_ws(h.text_content())[:160] for h in vis.doc.xpath("//h1")[:2]]
        out.update({"shops": sorted(shops), "shop_bc": _is_shop(out["brand"], shops), "line_values": vals[:5],
                    "titles": [t for t in [p["truth"].get("title"), vis.title_tag] + h1 if isinstance(t, str) and t]})
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {str(e)[:100]}"
    return out


_PRICEY = re.compile(r"[$€£¥₫₹₽₺]\s*\d|\d\s*(?:[$€£¥₫₹₽₺]|kč|zł|lei|ft|kr|eur|usd)\b", re.I)


def _line_junk(v):
    """Not a brand: a blocklisted value (LINE_JUNK), another label ("Product type:"), a price, or no letters at all."""
    low = v.strip().lower()
    return (low in LINE_JUNK or low.endswith(":") or not re.search(r"[^\W\d_]", low) or bool(_PRICEY.search(low))
            or bool(re.fullmatch(r"(reviews?|bewertungen|avis|opiniones)\s*\(\d+\)", low)))


def _line_found(f):
    for v in f.get("line_values") or []:
        if not _is_shop(v, f.get("shops") or []) and not any(_alnum(v) == s or _alnum(v) in s for s in f.get("shops") or []) \
                and not _line_junk(v) and len(_alnum(v)) >= 2:
            return v
    return None


_PUNCT = " .,:;!?®™©()[]{}\"'«»“”‘’*|-–—/"


def norm_words(s):
    """lower-case words without edge punctuation ("Autodesk® AutoCAD" -> ["autodesk", "autocad"])."""
    return [w for w in (x.strip(_PUNCT) for x in str(s or "").lower().split()) if w]


def _title_found(f, dic):
    best = None
    for t in f.get("titles") or []:
        ws = norm_words(t)
        for n in range(min(6, len(ws)), 0, -1):  # longest whole-word prefix first
            cand = " ".join(ws[:n])
            if len(cand) >= 3 and cand in dic and not _is_shop(dic[cand], f.get("shops") or []):
                if best is None or len(cand) > len(best[0]):
                    best = (cand, dic[cand])
                break
    return best[1] if best else None


def _opt_value(label):
    return label.split(" | ", 1)[0]


def _opt_shop_context(label):
    return label.endswith(" | © line") or label.endswith(" | domain name")


def cmd_brandfix(a):
    global LINE_JUNK, DICT_JUNK
    R, T = a.round, W(a.tmp, "brandfix")
    os.makedirs(T, exist_ok=True)
    lib.add_paths()
    from eval import same
    LINE_JUNK = {x.strip().lower() for x in open(a.line_junk, encoding="utf-8").read().splitlines() if x.strip()} if a.line_junk else set()
    DICT_JUNK = {x.strip().lower() for x in open(a.dict_junk, encoding="utf-8").read().splitlines() if x.strip()} if a.dict_junk else set()
    # 1 features of every labelled page with a brand label (resumable)
    feat_path = W(T, "features.jsonl")
    pages = []
    for p in lib.read_jsonl(W(R, "work", "split.jsonl")):
        if p["split"] in ("train", "dev", "test") and p["truth"].get("brand"):
            pages.append({"url": p["url"], "set": p["split"], "domain": p["domain"], "path": p["path"], "truth": p["truth"]})
    old_lab = W(a.tmp, "old", "labels_old.jsonl")
    old_rows_urls = {json.loads(l)["state"]["url"] for l in open(W(R, "rows", "old_rebuilt.jsonl"), encoding="utf-8")}
    for r in lib.read_jsonl(old_lab):
        if r["url"] in old_rows_urls and (r.get("truth") or {}).get("brand"):
            pages.append({"url": r["url"], "set": "old", "domain": r["domain"], "path": r["path"], "truth": r["truth"]})
    done = {(r["set"], r["url"]) for r in lib.read_jsonl(feat_path)} if os.path.exists(feat_path) else set()
    todo = [p for p in pages if (p["set"], p["url"]) not in done]
    log(f"brandfix: {len(pages)} brand-labelled pages, {len(todo)} to read")
    t0 = time.time()
    if todo:
        import multiprocessing as mp
        with open(feat_path, "a", encoding="utf-8", newline="\n") as f, mp.get_context("spawn").Pool(a.workers) as pool:
            for i, r in enumerate(pool.imap_unordered(brand_features, todo, chunksize=8), 1):
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                if i % 5000 == 0:
                    f.flush()
                    log(f"  read {i}/{len(todo)}")
    t_feat = time.time() - t0
    feats = {}
    for r in lib.read_jsonl(feat_path):
        feats[(r["set"], r["url"])] = r
    # 2 dictionary: brand labels that are not a shop name on their own page, on >= 3 shops of old + train pages
    shops_of = collections.defaultdict(set)
    forms = collections.defaultdict(collections.Counter)
    for (s, u), f in feats.items():
        if s in ("old", "train") and f.get("brand") and "error" not in f and not f["shop_bc"]:
            k = " ".join(norm_words(f["brand"]))
            if len(k) >= 3:
                shops_of[k].add(f["domain"])
                forms[k][str(f["brand"]).strip()] += 1
    dic = {k: forms[k].most_common(1)[0][0] for k, v in shops_of.items() if len(v) >= 3 and k not in DICT_JUNK}
    if a.inspect:
        lv = collections.Counter()
        fired = collections.Counter()
        for f in feats.values():
            if "error" in f or not f["shop_bc"]:
                continue
            v = _line_found(f)
            if v:
                lv[v.strip().lower()] += 1
            t = _title_found(f, dic)
            if t:
                fired[t.strip().lower()] += 1
        print(f"dictionary: {len(dic)} entries on >= 3 shops")
        print("TOP LINE VALUES on shop-name pages:", json.dumps(lv.most_common(a.top), ensure_ascii=False))
        print("TOP TITLE-PREFIX HITS on shop-name pages:", json.dumps(fired.most_common(a.top), ensure_ascii=False))
        return
    # 3 decisions per page (shop-name flag completed with the row's option context below)
    dec = {}
    for key, f in feats.items():
        if "error" in f:
            continue
        lv, tv = _line_found(f), _title_found(f, dic)
        ev = "both" if lv and tv else "line" if lv else "title" if tv else "none"
        dec[key] = {"found": lv or tv, "evidence": ev, "line": lv, "title": tv}
    # 4 apply to rows. Training files share one cap: at most one kept shop-name brand question per shop over
    # old_rebuilt + new_only (lowest URL in sort order); dev and test have no cap.
    files = {"old": "old_rebuilt.jsonl", "train": "train.jsonl", "new_only": "new_only.jsonl", "dev": "dev.jsonl", "test": "test.jsonl"}
    set_of = {"old": "old", "train": "train", "new_only": "train", "dev": "dev", "test": "test"}

    def classify(set_, row):
        """-> (shop?, action, new option key or None, found value) for a row with a brand question."""
        u = row["state"]["url"]
        f = feats.get((set_, u))
        d = dec.get((set_, u))
        crit = row["questions"]["brand"].get("criteria") or {}
        exp = row["expected"]["brand"]
        lab = crit.get(exp, "")
        shop = bool(f and f.get("shop_bc")) or _opt_shop_context(lab)
        if not shop:
            return False, "kept (real brand)", None, None
        if d and d["found"]:
            for k, v in crit.items():
                if k != "none" and k != exp and (same(_opt_value(v), d["found"]) or _alnum(_opt_value(v)) == _alnum(d["found"])):
                    return True, "relabel", k, d["found"]
            return True, "drop-contradicted", None, d["found"]
        return True, "keep", None, None

    decisions = collections.defaultdict(dict)  # file -> url -> (shop, action, key, found)
    for name, fn in files.items():
        with open(W(R, "rows", fn), encoding="utf-8") as fh:
            for l in fh:
                r = json.loads(l)
                if "brand" in r["questions"]:
                    decisions[name][r["state"]["url"]] = classify(set_of[name], r)
    # the cap
    def cap(names):
        keep_url = {}
        for name in names:
            for u, (shop, act, _, _) in decisions[name].items():
                if act == "keep":
                    d = lib.domain(u)
                    if d not in keep_url or u < keep_url[d]:
                        keep_url[d] = u
        for name in names:
            for u, v in list(decisions[name].items()):
                if v[1] == "keep" and keep_url[lib.domain(u)] != u:
                    decisions[name][u] = (v[0], "drop-cap", None, None)
    train_only = {"train": dict(decisions["train"])}
    cap(["old", "new_only"])
    decisions["train"] = train_only["train"]
    cap(["train"])

    def write_fixed(src, dst, name, keep_shops=None):
        n = q = rem = 0
        per = collections.Counter()
        with open(W(R, "rows", src), encoding="utf-8") as fi, open(W(R, "rows", dst), "w", encoding="utf-8", newline="\n") as fo:
            for l in fi:
                r = json.loads(l)
                u = r["state"]["url"]
                if keep_shops is not None and lib.domain(u) not in keep_shops:
                    continue
                if "brand" in r["questions"]:
                    shop, act, k, _ = decisions[name][u]
                    if act == "relabel":
                        r["expected"]["brand"] = k
                    elif act in ("drop-contradicted", "drop-cap"):
                        del r["questions"]["brand"]
                        del r["expected"]["brand"]
                if not r["questions"]:
                    rem += 1
                    continue
                fo.write(json.dumps(r, ensure_ascii=False) + "\n")
                n += 1
                q += len(r["expected"])
                per.update(r["expected"].keys())
        return {"rows": n, "questions": q, "rows_removed_empty": rem, "per_field": dict(per.most_common())}
    half = set(open(W(R, "rows", "half_shops.txt"), encoding="utf-8").read().split())
    outs = {"old_rebuilt_bf": write_fixed("old_rebuilt.jsonl", "old_rebuilt_bf.jsonl", "old"),
            "new_only_bf": write_fixed("new_only.jsonl", "new_only_bf.jsonl", "new_only"),
            "new_only_half_bf": write_fixed("new_only.jsonl", "new_only_half_bf.jsonl", "new_only", keep_shops=half)}
    # 5 brand_fix.jsonl and the counts table
    counts = {}
    with open(W(R, "work", "brand_fix.jsonl"), "w", encoding="utf-8", newline="\n") as fo:
        for name in ("train", "dev", "test", "old", "new_only"):
            c = collections.Counter()
            s_ = set_of[name]
            urls_with_row = decisions[name]
            for (s, u), f in feats.items():
                if s != s_ or (name == "new_only" and u not in urls_with_row):
                    continue
                d = dec.get((s, u)) or {"found": None, "evidence": "error"}
                if u in urls_with_row:
                    shop, act, k, found = urls_with_row[u]
                else:
                    shop, act = bool(f.get("shop_bc")), "no brand question in rows"
                    found = d["found"] if shop else None
                    if shop and found:
                        act = "contradicted, no row"
                c["brand labels"] += 1
                c["shop-name" if shop else "real"] += 1
                if shop:
                    c[f"evidence: {d['evidence']}"] += 1
                c[act] += 1
                if name != "new_only":
                    fo.write(json.dumps({"url": u, "split": s, "old_label": f.get("brand"), "shop_name": shop,
                                         "evidence": d["evidence"] if shop else None, "found": found, "action": act},
                                        ensure_ascii=False) + "\n")
            counts[name] = dict(c)
    # 6 truth fixes for dev and test: relabel = new value, contradicted otherwise = null
    for s in ("dev", "test"):
        fix = {}
        for (st_, u), f in feats.items():
            if st_ != s:
                continue
            if u in decisions[s]:
                shop, act, k, found = decisions[s][u]
                if act == "relabel":
                    fix[u] = {"brand": found}
                elif act == "drop-contradicted":
                    fix[u] = {"brand": None}
            elif f.get("shop_bc") and (dec.get((s, u)) or {}).get("found"):
                fix[u] = {"brand": None}
        lib.write_json(W(R, "work", f"truth_brandfix_{s}.json"), fix)
    # 7 combos.json
    cj = json.load(open(W(R, "rows", "combos.json"), encoding="utf-8"))
    for key in outs:
        p = W(R, "rows", key + ".jsonl")
        cj["files"][key] = {"path": p, "lines": outs[key]["rows"], "questions": outs[key]["questions"], "sha256": lib.sha256_file(p),
                            "about": "brand fix (training/seed_round.py brandfix): shop-name brand labels relabelled from a "
                                     "brand line or a known brand at the title start, else dropped; one kept per shop"}
    cj["combos"]["e_brandfix"] = ["old_rebuilt_bf", "new_only_bf"]
    lib.write_json(W(R, "rows", "combos.json"), cj)
    # 8 audit sample: 80 brand labels of new_only_bf (30 relabelled, the rest half real, half kept shop names)
    meta = {p["url"]: p for p in lib.read_jsonl(W(R, "work", "split.jsonl"))}
    pool = {"relabel": [], "real": [], "shop": []}
    for u, (shop, act, k, found) in sorted(decisions["new_only"].items()):
        if act == "relabel":
            pool["relabel"].append((u, found))
        elif act == "kept (real brand)":
            pool["real"].append((u, meta[u]["truth"].get("brand")))
        elif act == "keep":
            pool["shop"].append((u, meta[u]["truth"].get("brand")))
    rnd = random.Random(a.seed)
    n_rel = min(30, len(pool["relabel"]))
    n_real = (80 - n_rel) // 2
    picks = [("relabel", x) for x in rnd.sample(pool["relabel"], n_rel)] + \
            [("real", x) for x in rnd.sample(pool["real"], min(n_real, len(pool["real"])))] + \
            [("shop", x) for x in rnd.sample(pool["shop"], min(80 - n_rel - n_real, len(pool["shop"])))]
    rnd.shuffle(picks)
    rows = []
    for i, (fx, (u, val)) in enumerate(picks):
        m = meta[u]
        ev = (dec.get(("train", u)) or {}).get("evidence")
        rows.append({"id": 1001 + i, "shop": m["domain"], "url": u, "page": m["path"], "field": "brand", "label": val,
                     "label_source": f"brandfix:{ev}" if fx == "relabel" else "markup", "language": m["language"],
                     "platform": m["platform"], "fix": fx})
    lib.write_jsonl(W(R, "audit", "sample_brand80.jsonl"), rows)
    # 9 the 15 most frequent found brands and 15 random relabels
    found_c = collections.Counter(v[3] for nm in ("old", "new_only") for v in decisions[nm].values() if v[1] == "relabel")
    rel = [(u, meta.get(u, {}).get("truth", {}).get("brand") or feats.get(("old", u), {}).get("brand"), v[3])
           for nm in ("old", "new_only") for u, v in decisions[nm].items() if v[1] == "relabel"]
    rep = {"dictionary_entries": len(dic), "line_junk": sorted(LINE_JUNK), "dict_junk": sorted(DICT_JUNK), "counts": counts,
           "outputs": outs, "top_found": found_c.most_common(15), "random_relabels": random.Random(a.seed + 1).sample(sorted(rel), min(15, len(rel))),
           "truth_fix": {s: len(json.load(open(W(R, "work", f"truth_brandfix_{s}.json")))) for s in ("dev", "test")},
           "audit_sample": collections.Counter(r["fix"] for r in rows), "seconds_features": round(t_feat, 1)}
    lib.write_json(W(R, "work", "brand_fix_report.json"), rep)
    print(json.dumps(rep, indent=1, ensure_ascii=False, default=str))
    print("BRANDFIX-OK")


def cmd_audit(a):
    R = a.round
    man = [p for p in lib.read_jsonl(W(R, "work", "split.jsonl")) if p["split"] == "train"]
    vals = [(p, f) for p in man for f in sorted(p["truth"])]
    rnd = random.Random(a.seed)
    pick = rnd.sample(vals, min(a.n, len(vals)))
    os.makedirs(W(R, "audit"), exist_ok=True)
    rows = [{"id": i + 1, "shop": p["domain"], "url": p["url"], "page": p["path"], "field": f, "label": p["truth"][f],
             "label_source": (p["label_sources"].get(f) or ["markup"])[0], "language": p["language"], "platform": p["platform"]}
            for i, (p, f) in enumerate(pick)]
    lib.write_jsonl(W(R, "audit", f"sample{a.n}.jsonl"), rows)
    print(f"{len(rows)} values from {len({r['shop'] for r in rows})} shops; fields "
          f"{dict(collections.Counter(r['field'] for r in rows).most_common())}")


# ------------------------------------------------------------------ export (records.jsonl for build_dataset.py itself)
def cmd_export(a):
    pages = [p for p in lib.read_jsonl(W(a.round, "work", "pages_index.jsonl")) if p["path"]]
    if a.urls:
        keep = set(open(a.urls, encoding="utf-8").read().split())
        pages = [p for p in pages if p["url"] in keep]
    if a.limit:
        pages = pages[: a.limit]
    recs = [{"request_id": None, "ts": None, "date": None, "key": f"{lib.host(p['url'])}|{PAGE_TYPE}", "page_type": PAGE_TYPE,
             "host": lib.host(p["url"]), "domain": p["domain"], "url": p["url"], "route": "seed", "parser_version": None,
             "k": None, "credits": None, "laya": None, "parser": None, "check": None, "key_verdict": None, "failure_site": None,
             "tags": ["seed"], "html": {"path": os.path.abspath(p["path"]), "from": "seed-corpus"}} for p in pages]
    lib.write_jsonl(W(a.out, "records.jsonl"), recs)
    lib.write_json(W(a.out, "export_report.json"), {"db": None, "window": [None, None], "page_types": [PAGE_TYPE],
                                                    "records": len(recs), "with_html": len(recs), "html_coverage": 1.0,
                                                    "source": "seed corpus (training/seed_round.py export)"})
    print(f"EXPORT-OK {len(recs)} records -> {W(a.out, 'records.jsonl')}")


# ------------------------------------------------------------------ raw eval set from the held-out slice
def cmd_raw_eval(a):
    """One page per held-out shop (split "test"), with the page as served ("raw", markup kept) next to the markup-free
    copy ("hidden"): bench/build_raw_eval.py's task format, for the both-readers mode and a screenshot answer key."""
    lib.add_paths()
    import common  # bench/common
    by_dom = collections.defaultdict(list)
    for p in lib.read_jsonl(W(a.round, "work", "split.jsonl")):
        if p["split"] == "test":
            by_dom[p["domain"]].append(p)
    skip = set()
    for sp in filter(None, (a.skip_tasks or "").split(",")):   # shops already in an earlier raw eval set
        skip |= {lib.domain(json.loads(l)["url"]) for l in open(sp, encoding="utf-8") if l.strip()}
    shops = sorted(d for d in by_dom if d not in skip and (not a.only_tld or d.rsplit(".", 1)[-1] == a.only_tld))
    random.Random(a.seed).shuffle(shops)
    n = 0
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        for d in shops[: a.shops]:
            p = by_dom[d][0]
            raw = bd.read_html(p["path"])
            f.write(json.dumps({"url": p["url"], "site_type": PAGE_TYPE, "truth": p["truth"], "label_sources": p["label_sources"],
                                "hidden": common.hide(raw), "raw": raw}, ensure_ascii=False) + "\n")
            n += 1
    print(f"RAW-EVAL-OK {n} pages of {n} shops -> {a.out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inventory")
    p.add_argument("--seeds", required=True)
    p.add_argument("--round", required=True)
    p.add_argument("--v5-rows", default=lib.expand("${SCRAPE_AI_RUN}/pod_keep/rows/prod-v5/train.jsonl"))
    p.add_argument("--skip-index", default="", help="add-on round: pages_index.jsonl of the base rounds (comma list); their shops are left out")
    p.add_argument("--v5-lists", default=",".join(lib.expand(x) for x in (
        "${SCRAPE_AI_RUN}/prod/urls_wdc_product.jsonl", "${SCRAPE_AI_RUN}/prod/fetch_urls.jsonl",
        "${SCRAPE_AI_RUN}/pod_keep/prod2/urls.jsonl")))
    p = sub.add_parser("label")
    p.add_argument("--round", required=True)
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--limit", type=int, default=0, help="stop when this many pages are labelled in all")
    p.add_argument("--only-domains", default="", help="file with domains to label (pilot)")
    p = sub.add_parser("split")
    p.add_argument("--round", required=True)
    p.add_argument("--test-shops", type=int, default=1000)
    p.add_argument("--dev-shops", type=int, default=500)
    p.add_argument("--max-eval-group", type=int, default=30, help="larger template groups stay in train whole")
    p.add_argument("--max-group-share", type=float, default=0.2)
    p.add_argument("--max-per-domain", type=int, default=200)
    p.add_argument("--max-per-template", type=int, default=2000)
    p.add_argument("--seed", type=int, default=7)
    p = sub.add_parser("rows")
    p.add_argument("--round", required=True)
    p.add_argument("--tmp", required=True)
    p.add_argument("--shard-pages", type=int, default=1500)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--only-eval", action="store_true", help="dev and test tasks and rows only")
    p = sub.add_parser("finish")
    p.add_argument("--round", required=True)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--old-rows", default=lib.expand("${SCRAPE_AI_RUN}/pod_keep/rows/prod-v5/train.jsonl"))
    p.add_argument("--exclude-lists", default=",".join(lib.expand(x) for x in (
        "${SCRAPE_AI_RUN}/fresh/corpus/manifest.jsonl", "${SCRAPE_AI_RUN}/gold/fresh_urls.jsonl")),
        help="url lists whose shops leave train at this step (the fresh set's candidate list)")
    p = sub.add_parser("old", help="rebuild prod-v5's own training pages with today's code; new_only; combos")
    p.add_argument("--round", required=True)
    p.add_argument("--seeds", required=True)
    p.add_argument("--tmp", required=True)
    p.add_argument("--old-rows", default=lib.expand("${SCRAPE_AI_RUN}/pod_keep/rows/prod-v5/train.jsonl"))
    p.add_argument("--corpora", default=",".join(lib.expand(x) for x in ("${SCRAPE_AI_RUN}/prod/corpus",
                                                                         "${SCRAPE_AI_RUN}/pod_keep/prod2/corpus")))
    p.add_argument("--shard-pages", type=int, default=1500)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--floor-c", type=float, default=3.0)
    p.add_argument("--floor-d", type=float, default=3.0)
    p.add_argument("--wait-floor-s", type=int, default=3600, help="wait this long for D: to recover before stopping")
    p.add_argument("--seed", type=int, default=7)
    p = sub.add_parser("brandfix", help="shop-name brand labels: relabel from a brand line or a known brand, else drop/cap")
    p.add_argument("--round", required=True)
    p.add_argument("--tmp", required=True)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--line-junk", default="", help="file: brand-line values that are not brands, one a line")
    p.add_argument("--dict-junk", default="", help="file: dictionary entries that are ordinary words, one a line")
    p.add_argument("--inspect", action="store_true", help="print the top brand-line values and title-prefix hits, stop")
    p.add_argument("--top", type=int, default=50)
    p.add_argument("--seed", type=int, default=2026)
    p = sub.add_parser("addon-split", help="new shops for a round whose dev and test are fixed; draws a held-out slice once")
    p.add_argument("--round", required=True)
    p.add_argument("--base-rounds", required=True, help="comma list of the rounds whose dev/test and pages must stay clean")
    p.add_argument("--seeds", required=True)
    p.add_argument("--held-shops", type=int, default=600)
    p.add_argument("--max-eval-group", type=int, default=30)
    p.add_argument("--max-group-share", type=float, default=0.2)
    p.add_argument("--max-per-domain", type=int, default=200)
    p.add_argument("--max-per-template", type=int, default=2000)
    p.add_argument("--seed", type=int, default=11)
    p = sub.add_parser("addon-finish", help="the add-on's train shards -> one rows file and its card")
    p.add_argument("--round", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--seed", type=int, default=7)
    p = sub.add_parser("raw-eval", help="one page per held-out shop, as served and markup-free (for a screenshot answer key)")
    p.add_argument("--round", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--shops", type=int, default=200)
    p.add_argument("--seed", type=int, default=3)
    p.add_argument("--skip-tasks", default="", help="raw eval files (comma list) whose shops are left out")
    p.add_argument("--only-tld", default="", help="only shops with this domain ending (e.g. com)")
    p = sub.add_parser("audit")
    p.add_argument("--round", required=True)
    p.add_argument("--n", type=int, default=200)
    p.add_argument("--seed", type=int, default=2026)
    p = sub.add_parser("export")
    p.add_argument("--round", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--urls", default="")
    p.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    {"inventory": cmd_inventory, "label": cmd_label, "split": cmd_split, "rows": cmd_rows, "finish": cmd_finish, "old": cmd_old, "brandfix": cmd_brandfix,
     "audit": cmd_audit, "export": cmd_export, "addon-split": cmd_addon_split, "addon-finish": cmd_addon_finish,
     "raw-eval": cmd_raw_eval}[a.cmd](a)


if __name__ == "__main__":
    main()
