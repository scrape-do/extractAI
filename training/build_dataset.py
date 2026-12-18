"""Step 2: capture records -> labelled tasks -> train/dev/test split by domain -> Laya rows (ai/make_train.py).

  python training/build_dataset.py --export <round>/export --page-type ecommerce_product --out <round> --origin internal
  python training/build_dataset.py ... --dry-run          # labels and split counts only, nothing written

Labels, by source (policy in training/policy.json):
  markup    the page's own JSON-LD / meta / microdata + agreeing open-source parsers (bench/common._task, the v5 rules).
            Free, always allowed.
  referee   the site's public backend JSON (autoparser/core/backend.py recipes: Shopify, WooCommerce, USM), read from
            the endpoint cache only. The site's own data, free to use.
  parser    the verified per-site parser's output, only for keys whose build passed every screenshot check. An AI
            model wrote those parsers: used ONLY when policy.ai_written_labels.granted is true. Without it the
            builder still COUNTS what they would add (reported, never written).
Per field, the value most sources agree on wins; a tie between different values drops the field.
Hard pages (Laya's served answer differs from the final label, or the live check disagreed) are oversampled.

Split: registrable domain, and every domain that shares a platform template (Shopify theme, WordPress theme, IDX
vendor) with another lands in the same split. Sealed and evaluation hosts (gates.json) and earlier rounds' dev/test
hosts never reach train. Real-estate pages are PII-masked (agent names, phones, e-mails) before anything is written.
"""
import argparse
import collections
import gzip
import json
import os
import random
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

ROW_ENV = {"SPANS": "0", "CAND_MODE": "elements", "CAND_K": "10", "PRODUCT_EXTRA_LABELS": "1", "DROP_NONE_MISS": "1",
           "REQUIRED_FILL": "1", "PYTHONUTF8": "1"}  # what prod_v5.sh and re_pipeline.sh export: rows = serving
# a round's own option-finder switches, e.g. ROW_ENV_EXTRA="PRICE_CUR_EXT=1,BRAND_RANK=1": they reach ai/make_train.py
# and are written into the data card with the rest, so the rows say which serving settings they were built for
ROW_ENV.update(kv.split("=", 1) for kv in os.environ.get("ROW_ENV_EXTRA", "").split(",") if "=" in kv)


def read_html(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        return f.read()


def text_hash(hidden):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", hidden, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\s+", " ", t).strip().lower()[:20000]
    return lib.stable_bucket(t, 1 << 62) if t else None


def scalar(v):
    return v not in (None, "", [], {}) and not isinstance(v, (list, dict))


class Labeler:
    def __init__(self, page_type, sources, data_dir):
        lib.add_paths(autoparser="referee" in sources)
        os.environ.setdefault("PRODUCT_EXTRA_LABELS", "1")
        import common
        from eval import same
        from fields import FIELDS
        self.common, self.same, self.page_type, self.sources = common, same, page_type, sources
        self.fields = {f["name"]: f for f in FIELDS[page_type]}
        self.backend = self.fetcher = None
        if "referee" in sources:
            os.environ["AP_DATA_DIR"] = data_dir  # the endpoint cache of THIS store; live=False never fetches
            from core import backend, fetcher
            self.backend, self.fetcher = backend, fetcher

    def markup(self, url, path):
        """bench/common._task: the page must declare its own type in JSON-LD; confident consensus labels only."""
        t = self.common._task((url, path, False))
        if not t:
            return {}, {}, "no declared type"
        if t["site_type"] != self.page_type:
            return {}, {}, f"declares {t['site_type']}"
        truth = {k: v for k, v in t["truth"].items() if scalar(v) or isinstance(v, bool)}
        src = {k: [f"markup:{s}" for s in (t.get("label_sources") or {}).get(k, ["markup"])] for k in truth}
        return truth, src, None

    def referee(self, url, raw):
        if not self.backend:
            return {}
        platform = self.backend.platform_of(raw)
        rec = self.backend.RECIPES.get(platform)
        if not rec or rec["page_type"] != self.page_type:
            return {}
        try:
            ep, ctx = rec["build"](url, raw)
            if not ep:
                return {}
            r = self.fetcher.fetch_endpoint(ep, live=False)
            if r.get("json") is None:
                return {}
            vals = self.backend._clean(rec["map"](r["json"], ctx))
        except Exception:
            return {}
        return {k: v for k, v in vals.items() if k in self.fields and (scalar(v) or isinstance(v, bool))}

    def load_parsers(self, export_dir):
        """Screenshot-verified parser specs written by export_store.py (parsers.jsonl): run on pages served before
        the parser existed (learning-phase pages), as failure capture does for build pages."""
        self.specs = {}
        p = os.path.join(export_dir, "parsers.jsonl")
        if os.path.exists(p):
            lib.add_paths(autoparser=True)
            from core import parser_runtime
            self.runtime = parser_runtime
            self.specs = {r["key"]: r for r in lib.read_jsonl(p)}

    def parser(self, rec, raw):
        v = rec.get("key_verdict") or {}
        if not v.get("screenshot_verified"):
            return {}
        p = rec.get("parser") or {}
        data = p.get("data") if rec.get("parser_version") in (None, v.get("parser_version")) else None
        if not data and rec["key"] in getattr(self, "specs", {}):
            try:
                data = self.runtime.run(self.specs[rec["key"]]["spec"], raw, rec["url"])["data"]
            except Exception:
                data = None
        if not data:
            return {}
        return {k: x for k, x in data.items() if k in self.fields and (scalar(x) or isinstance(x, bool))
                and k not in ("description", "image", "breadcrumbs")}

    def merge(self, by_source):
        """{source: {field: value}} -> truth, label_sources, conflicts. Majority of agreeing sources; a tie drops."""
        truth, srcs, conflicts = {}, {}, []
        names = {f for d in by_source.values() for f in d}
        for f in sorted(names):
            vals = [(s, d[f]) for s, d in by_source.items() if f in d]
            groups = []
            for s, v in vals:
                for g in groups:
                    if self.same(g["value"], v):
                        g["src"].append(s)
                        break
                else:
                    groups.append({"value": v, "src": [s]})
            groups.sort(key=lambda g: -len(g["src"]))
            if len(groups) > 1 and len(groups[0]["src"]) == len(groups[1]["src"]):
                conflicts.append(f)
                continue
            truth[f], srcs[f] = groups[0]["value"], groups[0]["src"]
        return truth, srcs, conflicts


def split_groups(pages, max_group_share):
    """Union of domains that share a template. -> {domain: group key}, list of templates split by domain instead."""
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    tpl_pages = collections.Counter(p["template"] for p in pages if p["template"])
    too_big = {t for t, n in tpl_pages.items() if n > max_group_share * len(pages) and len({q["domain"] for q in pages if q["template"] == t}) > 1}
    for p in pages:
        find("d:" + p["domain"])
        if p["template"] and p["template"] not in too_big:
            union("d:" + p["domain"], "t:" + p["template"])
    return {p["domain"]: find("d:" + p["domain"]) for p in pages}, sorted(too_big)


def assign_splits(pages, test_pct, dev_pct, max_group_share, max_per_domain, max_per_template, rnd, st):
    """pages [{url, domain, template, ...}] -> ({"train": [...], "dev": [...], "test": [...]}, templates split by domain).
    A group (domains joined by shared templates) hashes to one split; caps per domain (spread over URL sections) and
    per template (train only). Raises AssertionError if a domain or a grouped template lands in two splits."""
    group_of, split_by_domain = split_groups(pages, max_group_share)
    split = {}
    for p in pages:
        b = lib.stable_bucket(group_of[p["domain"]])
        split[p["domain"]] = "test" if b < test_pct else "dev" if b < test_pct + dev_pct else "train"
    by_dom = collections.defaultdict(list)
    for p in pages:
        by_dom[p["domain"]].append(p)
    out = {"train": [], "dev": [], "test": []}
    for d in sorted(by_dom):
        out[split[d]] += pick_spread(by_dom[d], max_per_domain, rnd)
    tpl_n, capped = collections.Counter(), []
    for p in out["train"]:
        t = p["template"]
        if t and tpl_n[t] >= max_per_template:
            st["capped: per template"] += 1
            continue
        tpl_n[t] += 1
        capped.append(p)
    out["train"] = capped
    st["capped: per domain"] = len(pages) - sum(len(v) for v in out.values()) - st["capped: per template"]
    dom_split, tpl_split = collections.defaultdict(set), collections.defaultdict(set)
    for s, v in out.items():
        for p in v:
            dom_split[p["domain"]].add(s)
            if p["template"] and p["template"] not in split_by_domain:
                tpl_split[p["template"]].add(s)
    leaks = [d for d, s in dom_split.items() if len(s) > 1] + [t for t, s in tpl_split.items() if len(s) > 1]
    assert not leaks, f"split leak: {leaks[:5]}"
    return out, split_by_domain


def pick_spread(pages, cap, rnd):
    """Up to cap pages, round-robin across URL sections (first path segment), so one category cannot fill the cap."""
    if len(pages) <= cap:
        return pages
    by = collections.defaultdict(list)
    for p in pages:
        seg = (re.match(r"https?://[^/]+/([^/?#]*)", p["url"]) or [None, ""])[1]
        by[seg].append(p)
    for v in by.values():
        rnd.shuffle(v)
    out, lists = [], list(by.values())
    while len(out) < cap:
        for v in lists:
            if v and len(out) < cap:
                out.append(v.pop())
        lists = [v for v in lists if v]
    return out


def hosts_of(paths):
    """Hosts of every page in these tasks files. Reads only each line's leading "url" (the files hold whole pages)."""
    rx = re.compile(r'^\{"url":\s*"((?:[^"\\]|\\.)*)"')
    out = set()
    for p in paths:
        if p and os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    m = rx.match(line)
                    url = json.loads('"' + m.group(1) + '"') if m else (json.loads(line).get("url") if line.strip() else None)
                    if url:
                        out.add(lib.host(url))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--export", required=True, help="folder written by export_store.py")
    ap.add_argument("--page-type", required=True, choices=lib.PAGE_TYPES)
    ap.add_argument("--out", required=True, help="round folder: tasks/, rows/, data_card.json land here")
    ap.add_argument("--origin", choices=["internal", "customer"], default="customer",
                    help="internal = a store driven only by pages you chose (demo, own crawls); customer = live traffic (refused)")
    ap.add_argument("--label-sources", default="markup,referee", help="comma list of markup,referee,parser")
    ap.add_argument("--policy", default=lib.POLICY)
    ap.add_argument("--gates", default=lib.GATES, help="its sets' hosts never reach train")
    ap.add_argument("--prior-rounds", default="", help="comma list of earlier round folders: their dev/test hosts stay out of train")
    ap.add_argument("--exclude-tasks", default="", help="more tasks jsonl files whose hosts never reach train")
    ap.add_argument("--limit", type=int, default=0, help="records to label (0 = all); for smoke tests")
    ap.add_argument("--max-per-domain", type=int, default=200)
    ap.add_argument("--max-per-template", type=int, default=2000)
    ap.add_argument("--max-group-share", type=float, default=0.2,
                    help="a template holding more than this share of pages is split by domain instead (reported)")
    ap.add_argument("--test-pct", type=int, default=10)
    ap.add_argument("--dev-pct", type=int, default=10)
    ap.add_argument("--hard-weight", type=int, default=2, help="copies of each hard page's rows in train")
    ap.add_argument("--replay", default="", help="an earlier round's rows/train.jsonl to mix back in")
    ap.add_argument("--replay-share", type=float, default=0.05)
    ap.add_argument("--workers", type=int, default=1, help="ai/make_train.py row workers")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--dry-run", action="store_true", help="label and split, print counts, write nothing, skip rows")
    a = ap.parse_args()
    t_start = time.time()
    policy = lib.load_policy(a.policy)
    sources = [s for s in a.label_sources.split(",") if s]
    authorized = bool(policy["ai_written_labels"].get("granted")) and bool(policy["ai_written_labels"].get("evidence"))
    if "parser" in sources and not authorized:
        msg = ("REFUSED: parser labels come from AI-written parsers and policy.json ai_written_labels is not granted "
               "(granted + evidence). If you train on labels from AI-written parsers, use a model whose licence allows "
               "training on its outputs. Their would-be contribution is counted in the report anyway.")
        if not a.dry_run:
            print(msg); sys.exit(2)
        print(msg.replace("REFUSED", "DRY-RUN NOTE"))
        sources.remove("parser")
    if a.origin == "customer":
        print("REFUSED: pages fetched for customers (live traffic) are not training data: they may carry personal data, "
              "and contracts may limit their use. Use --origin internal only for a store driven by pages you chose "
              "(demo, own crawls).")
        sys.exit(2)

    report = json.load(open(os.path.join(a.export, "export_report.json"), encoding="utf-8")) \
        if os.path.exists(os.path.join(a.export, "export_report.json")) else {}
    data_dir = os.path.dirname(report.get("db") or os.path.join(lib.AUTOPARSER, "data", "autoparser.db"))
    lab = Labeler(a.page_type, set(sources), data_dir)
    lab.load_parsers(a.export)  # used only when authorized; always counted

    # hosts that must never be trained on
    gates = json.load(open(a.gates, encoding="utf-8"))
    gate_files = [lib.expand(s["tasks"]) for s in gates.get(a.page_type, {}).get("sets", []) if "${ROUND}" not in s["tasks"]]
    gate_files += [lib.expand(p) for p in gates.get(a.page_type, {}).get("never_train", [])]
    missing = [p for p in gate_files if not os.path.exists(p)]
    if missing:  # a missing eval file would let its hosts leak into train: refuse (training/check_env.py lists the pack)
        print("REFUSED: eval or never-train files missing, so their hosts cannot be kept out of training:\n  "
              + "\n  ".join(missing) + "\nInstall the add-on packs (ADDONS.md) or run training/check_env.py.")
        sys.exit(2)
    optional = [lib.expand(p) for p in gates.get(a.page_type, {}).get("never_train_optional", [])]
    for p in optional:
        if not os.path.exists(p):
            print(f"note: optional never-train file missing (no pack ships it): {p}")
    gate_files += [p for p in optional if os.path.exists(p)]
    prior = [os.path.join(r, "tasks", f) for r in a.prior_rounds.split(",") if r for f in ("dev.jsonl", "test.jsonl")]
    blocked = hosts_of(gate_files + prior + [p for p in a.exclude_tasks.split(",") if p])
    blocked_domains = {lib.domain(h) for h in blocked if h}

    st = collections.Counter()
    pages, seen_url, seen_text = [], set(), set()
    with_auth = collections.Counter()   # fields labelled if parser labels were allowed
    without_auth = collections.Counter()
    laya_judged = laya_wrong = 0
    t_lab = time.time()
    for rec in lib.read_jsonl(os.path.join(a.export, "records.jsonl")):
        if rec["page_type"] != a.page_type:
            continue
        st["records"] += 1
        if not rec.get("html"):
            st["no html"] += 1
            continue
        nu = lib.norm_url(rec["url"])
        if nu in seen_url:
            st["duplicate url"] += 1
            continue
        seen_url.add(nu)
        if rec["domain"] in blocked_domains or lib.host(rec["url"]) in blocked:
            st["excluded: sealed / eval / earlier holdout hosts"] += 1  # checked before labelling: cheap
            continue
        if a.limit and st["pages considered"] >= a.limit:
            break
        st["pages considered"] += 1
        url, path = rec["url"], rec["html"]["path"]
        raw = read_html(path)
        mk, mk_src, why = lab.markup(url, path) if "markup" in sources else ({}, {}, "off")
        if why:
            st[f"markup: {why}"] += 1
        by_source = {}
        if mk:
            by_source["markup"] = mk
        rf = lab.referee(url, raw) if "referee" in sources else {}
        if rf:
            by_source["referee"] = rf
            st["pages with referee values"] += 1
        pv = lab.parser(rec, raw)
        if pv:
            st["pages with verified parser values"] += 1
        truth0, _, _ = lab.merge(by_source)
        truth_auth, _, _ = lab.merge({**by_source, **({"parser": pv} if pv else {})})
        without_auth.update(truth0.keys())
        with_auth.update(truth_auth.keys())
        st["pages labelled without authorization"] += bool(truth0)
        st["pages labelled with authorization"] += bool(truth_auth)
        if "parser" in sources and pv:
            by_source["parser"] = pv
        truth, srcs, conflicts = lab.merge(by_source)
        st["field conflicts dropped"] += len(conflicts)
        if not truth:
            st["no label"] += 1
            continue
        hidden = lab.common.hide(raw)
        th = text_hash(hidden)
        if th is not None and th in seen_text:
            st["duplicate content"] += 1
            continue
        seen_text.add(th)
        task = {"url": url, "site_type": a.page_type, "truth": truth,
                "label_sources": {k: list(v) for k, v in srcs.items()}, "hidden": hidden}
        if a.page_type == "real_estate_listing" and policy["real_estate_pii"]["mask"]:
            task["hidden"], cnt = lib.mask_pii(hidden, raw)
            st.update({f"pii masked: {k}": v for k, v in cnt.items() if v})
            for k, v in list(task["truth"].items()):
                if isinstance(v, str):
                    task["truth"][k], _ = lib.mask_text(v, lib.person_names(raw))
        dropped = lab.common.clean_truth(task, visible_only=True)
        st["labels dropped (not visible / implausible)"] += dropped
        if not task["truth"]:
            st["no label left"] += 1
            continue
        # hard page: Laya's served answer was wrong on a labelled field, or the live check disagreed
        lay = (rec.get("laya") or {}).get("data") or {}
        wrong = []
        for f, v in task["truth"].items():
            if f in lay and lay[f] not in (None, "", []):
                laya_judged += 1
                if not lab.same(lay[f], v):
                    wrong.append(f)
        laya_wrong += len(wrong)
        hard = bool(wrong) or "disagreement" in rec["tags"]  # page-level evidence only; a failure site is a tag
        task.update({"_domain": rec["domain"], "_template": lib.template_id(raw), "_hard": hard, "_laya_wrong": wrong,
                     "_tags": rec["tags"], "_date": rec.get("date")})
        pages.append({"url": url, "domain": rec["domain"], "template": task["_template"], "task": task})
        if len(pages) % 50 == 0:
            print(f"  labelled {len(pages)} pages ({time.time() - t_lab:.0f} s)", flush=True)

    # the split
    rnd = random.Random(a.seed)
    out, split_by_domain = assign_splits(pages, a.test_pct, a.dev_pct, a.max_group_share, a.max_per_domain,
                                         a.max_per_template, rnd, st)

    fields_lab = collections.Counter(f for v in out.values() for p in v for f in p["task"]["truth"])
    card = {
        "round": os.path.basename(os.path.abspath(a.out)), "page_type": a.page_type, "built": time.strftime("%Y-%m-%d %H:%M"),
        "git": lib.git_commit(), "export": os.path.abspath(a.export), "export_window": report.get("window"),
        "origin": a.origin, "label_sources_used": sources, "ai_written_labels": authorized,
        "policy": {k: v for k, v in policy.items() if k != "about"},
        "counts": dict(st), "pages": {k: len(v) for k, v in out.items()},
        "domains": {k: len({p["domain"] for p in v}) for k, v in out.items()},
        "hard_pages": {k: sum(p["task"]["_hard"] for p in v) for k, v in out.items()},
        "fields_labelled": dict(fields_lab.most_common()),
        "fields_labelled_without_authorization": dict(without_auth.most_common()),
        "fields_labelled_with_authorization": dict(with_auth.most_common()),
        "laya_served_answers_judged": laya_judged,
        "laya_served_answers_wrong": laya_wrong,
        "templates_split_by_domain": split_by_domain,
        "blocked_hosts": len(blocked), "split_check": "no domain or template in two splits",
        "seconds_labelling": round(time.time() - t_lab, 1),
    }
    print(json.dumps({k: card[k] for k in ("pages", "domains", "hard_pages", "counts", "fields_labelled_without_authorization",
                                           "fields_labelled_with_authorization", "laya_served_answers_judged",
                                           "laya_served_answers_wrong", "templates_split_by_domain")}, indent=1, ensure_ascii=False))
    tasks_dir, rows_dir = os.path.join(a.out, "tasks"), os.path.join(a.out, "rows")
    make_train = [sys.executable, "-X", "utf8", os.path.join(lib.AI, "make_train.py"), "--tasks", os.path.join(tasks_dir, "train.jsonl"),
                  "--only-type", a.page_type, "--kinds", "pick", "--exclude-tasks", os.path.join(tasks_dir, "test.jsonl"),
                  "--exclude-only", ",".join([os.path.join(tasks_dir, "dev.jsonl")] + [f for f in gate_files if os.path.exists(f)]),
                  "--out", rows_dir, "--workers", str(a.workers)]
    if a.dry_run:
        print("DRY-RUN: nothing written. Rows would be built with:\n  " + " ".join(f"{k}={v}" for k, v in ROW_ENV.items())
              + " " + " ".join(make_train))
        return
    for s, v in out.items():
        lib.write_jsonl(os.path.join(tasks_dir, f"{s}.jsonl"), (p["task"] for p in v))
    if not out["train"]:
        print("STOP: no training pages"); sys.exit(1)
    t_rows = time.time()
    r = subprocess.run(make_train, env={**os.environ, **ROW_ENV}, cwd=lib.REPO, capture_output=True, text=True, encoding="utf-8")
    log = (r.stdout or "") + (r.stderr or "")
    open(os.path.join(a.out, "make_train.log"), "w", encoding="utf-8").write(log)
    if r.returncode != 0 or not os.path.exists(os.path.join(rows_dir, "train.jsonl")):
        print(log[-2000:]); print("STOP: ai/make_train.py failed"); sys.exit(1)
    card["rows_failed_pages"] = log.count("ROWS-FAILED")
    # dev rows (seed selection and the before/after line of finetune_laya.py; the test split stays for the gate)
    dev_tasks = os.path.join(tasks_dir, "dev.jsonl")
    if out["dev"]:
        tmp = os.path.join(a.out, "rows_dev.tmp")
        r = subprocess.run([sys.executable, "-X", "utf8", os.path.join(lib.AI, "make_train.py"), "--tasks", dev_tasks,
                            "--only-type", a.page_type, "--kinds", "pick", "--exclude-tasks", dev_tasks, "--out", tmp,
                            "--workers", str(a.workers)], env={**os.environ, **ROW_ENV}, cwd=lib.REPO, capture_output=True,
                           text=True, encoding="utf-8")
        dev_log = (r.stdout or "") + (r.stderr or "")
        open(os.path.join(a.out, "make_train_dev.log"), "w", encoding="utf-8").write(dev_log)
        if r.returncode != 0:
            print(dev_log[-2000:]); print("STOP: dev rows failed"); sys.exit(1)
        card["rows_failed_pages"] += dev_log.count("ROWS-FAILED")
        os.replace(os.path.join(tmp, "test.jsonl"), os.path.join(rows_dir, "dev.jsonl"))
        for f in os.listdir(tmp):
            os.remove(os.path.join(tmp, f))
        os.rmdir(tmp)
    # hard-page oversampling and replay of the previous round
    base = os.path.join(rows_dir, "train.base.jsonl")
    os.replace(os.path.join(rows_dir, "train.jsonl"), base)
    hard_urls = {p["url"] for p in out["train"] if p["task"]["_hard"]}
    rows = list(lib.read_jsonl(base))
    extra = [r for r in rows if (r.get("state") or {}).get("url") in hard_urls] * max(0, a.hard_weight - 1)
    replay = []
    if a.replay:
        prev = list(lib.read_jsonl(a.replay))
        replay = rnd.sample(prev, min(len(prev), int(len(rows) * a.replay_share)))
    final = rows + extra + replay
    rnd.shuffle(final)
    lib.write_jsonl(os.path.join(rows_dir, "train.jsonl"), final)
    card["rows"] = {"train_base": len(rows), "hard_copies": len(extra), "replay": len(replay), "train": len(final),
                    "test": sum(1 for _ in lib.read_jsonl(os.path.join(rows_dir, "test.jsonl"))),
                    "dev": sum(1 for _ in lib.read_jsonl(os.path.join(rows_dir, "dev.jsonl"))) if out["dev"] else 0,
                    "questions_train": sum(len(r["expected"]) for r in final)}
    card["seconds_rows"] = round(time.time() - t_rows, 1)
    card["seconds_total"] = round(time.time() - t_start, 1)
    lib.write_json(os.path.join(a.out, "data_card.json"), card)
    print(json.dumps(card["rows"]))
    # make_train.py logs a failed page as ROWS-FAILED and carries on (a page that runs out of memory loses its rows):
    # more than 2% failed pages, or a split with pages but no rows, is a broken build, not a smaller one
    n_pages = sum(len(v) for v in out.values())
    if (card["rows_failed_pages"] > 0.02 * n_pages or (out["dev"] and not card["rows"]["dev"])
            or (out["test"] and not card["rows"]["test"])):
        print(f"STOP: {card['rows_failed_pages']} pages lost their rows (see make_train*.log); rows {card['rows']}")
        sys.exit(1)
    print(f"DATASET-OK {a.out} (data_card.json, tasks/, rows/)")


if __name__ == "__main__":
    main()
