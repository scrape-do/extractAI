"""Add-on packs: the models and data too big for git (ADDONS.md).

  python scripts/addons.py install <zip> [<zip> ...]           verify sha256 against the manifest, then extract
  python scripts/addons.py check [--hash]                      which packs are installed and complete
  python scripts/addons.py build --out <folder> [--only ...]   on the PC that has the files: zips + addons/manifest.json
  python scripts/addons.py index --out <folder> [--only ...]   manifest entries for zips already in <folder> (a build
                                                               that stopped before it wrote the manifest)

A pack holds up to three roots:
  models/ -> SCRAPE_AI_MODELS   the model packs (extractai-model-*, release models-2026-12): one served model each,
                                 laid out as models/serving.json says (<page type>/<arm>/ with SHA256SUMS, CARD.md,
                                 SERVING.md); no default: set SCRAPE_AI_MODELS (environment or .env) or pass --models
  run/    -> SCRAPE_AI_RUN      the October packs (release packs-2026-10-28): models, data sets, gold labels;
                                 SCRAPE_AI_RUN (environment or .env) or --run, else <repo>/data/run (git-ignored);
                                 build reads run/ files from SCRAPE_AI_RUN_SRC or --src, else the same folder
  repo/   -> this checkout       the October packs: demo state, corpora, eval outputs
Build scans every file for secrets first (the values in every .env it can find next to this repo, plus token
patterns) and stops on any hit; it never prints a value. A model pack is built from SCRAPE_AI_FINAL (or --final: the
folder holding the weights as each card names them) and the cards (SCRAPE_AI_CARDS or --cards), and every file is
checked against the source folder's SHA256SUMS and models/serving.json before it is packed.
"""
import argparse
import fnmatch
import glob
import hashlib
import json
import os
import re
import sys
import time
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "autoparser"))
from core.secrets_env import secret  # noqa: E402  environment first, then .env (as the server reads it)

MANIFEST = os.path.join(REPO, "addons", "manifest.json")
# the run folder: SCRAPE_AI_RUN (environment, then .env), else <repo>/data/run (git-ignored), as in training/lib.py
RUN_DEFAULT = secret("SCRAPE_AI_RUN") or os.path.join(REPO, "data", "run")  # where install extracts run/ and check looks
SRC_RUN = os.environ.get("SCRAPE_AI_RUN_SRC") or RUN_DEFAULT  # where build reads run/ files from (SCRAPE_AI_RUN_SRC)

# pack -> list of (root, glob relative to that root); "!" excludes. E-commerce and real estate never share a pack.
PACKS = {
    "scrape-ai-ecom": {
        "vertical": "e-commerce",
        "about": "product specialist prod-v5, product eval and sealed sets, gold labels, v5 training rows, flywheel, "
                 "failure-capture pages, eval outputs",
        "files": [
            ("run", "models/prod-v5/**"), ("run", "!models/prod-v5/checkpoint_latest/**"),
            ("run", "data/product_*.jsonl"),
            ("run", "gold/**"), ("run", "!gold/gold_re_*"),
            ("run", "lockbox/**"), ("run", "fresh/**"), ("run", "flywheel/**"),
            ("run", "pod_keep/rows/prod-v5/**"), ("run", "pod_keep/prod2/urls.jsonl"), ("run", "prod/*.jsonl"),
            ("repo", "autoparser/data/failures/**"),
            ("repo", "bench/results/**"), ("repo", "bench/results_pod/**"), ("repo", "bench/results_v5/**"),
        ],
    },
    "scrape-ai-realestate": {
        "vertical": "real estate",
        "about": "listing specialist re-elements, listing dev/test sets, gold labels, crawled US listing pages "
                 "(contain agent names and phones: internal use only)",
        "files": [
            ("run", "models/re-elements/**"),
            ("run", "data/re_*.jsonl"), ("run", "gold/gold_re_*"),
            ("run", "pod_keep/re/**"),
        ],
    },
    "scrape-ai-shared": {
        "vertical": "shared",
        "about": "October generalist laya-ml-r5b (fallback for types without a specialist), the demo's state "
                 "(parsers, keys, replay cache, sitemaps), multi-industry corpus, labeler fixtures, generalist tasks",
        "files": [
            ("run", "laya-ml-r5b/**"),
            ("repo", "autoparser/data/autoparser.db"), ("repo", "autoparser/data/cache/**"),
            ("repo", "autoparser/data/custom/**"), ("repo", "autoparser/data/sitemaps/**"),
            ("repo", "autoparser/data/writer_ledger.jsonl"), ("repo", "autoparser/data/credits.json"),
            ("repo", "corpus/**"), ("repo", "labelers/fixtures/**"), ("repo", "bench/tasks/**"),
        ],
    },
    "scrape-ai-listing": {
        "vertical": "listing pages",
        "about": "listing-page model listing-r1 (12 Nov 2026), one model for every vertical: the Laya-listing checkpoint, "
                 "both scorecards, decode and confidence settings, model card and smoke page, as built by "
                 "minimal/tools/package_listing.py",
        "files": [("run", "models/listing-r1/**")],
    },
    "scrape-ai-competitor-evidence": {
        "vertical": "shared",
        "about": "raw calls and pages of the 27-28 Oct competitor benchmark and its blind-judge packs (optional: only to "
                 "re-score reports/AI parsing competitors.md)",
        "files": [("repo", "competitor-test/data/**"), ("run", "competitor-test/**")],
    },
}
OCTOBER = "packs-2026-10-28"   # the release that holds the five packs above
SERVING = os.path.join(REPO, "models", "serving.json")


def _serving():
    with open(SERVING, encoding="utf-8") as f:
        return json.load(f)


def _model_packs():
    """One pack per finished model in models/serving.json (a model with "pack": null has none yet)."""
    cfg = _serving()
    out = {}
    for mid, m in cfg["models"].items():
        if m.get("pack"):
            out[m["pack"]] = {"vertical": "model", "model": mid, "release": cfg.get("release"),
                              "about": f"{m['title']} model {m['arm']} (page type {m.get('page_type') or 'router'}): "
                                       f"the served version only, its SHA256SUMS, its card and its serving line"}
    return out


PACKS.update(_model_packs())
NEVER = [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.ovpn", "*.db-wal", "*.db-shm"]
STORE = (".safetensors", ".gz", ".tgz", ".zip", ".png", ".jpg", ".jpeg", ".webp")  # already compressed
PATTERNS = {
    "api key (sk-)": r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{20,}",
    "github token": r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}",
    "linear key": r"\blin_api_[A-Za-z0-9]{30,}",
    # pre-signed S3 links on listing pages carry the site's public key id as X-Amz-Credential: not a secret
    "aws key": r"(?<!X-Amz-Credential=)(?<!AWSAccessKeyId=)\bAKIA[0-9A-Z]{16}\b",
    "hf token": r"\bhf_[A-Za-z0-9]{30,}",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "token in url": r"[?&](?:token|api_?key|apikey|x-api-key|access_token)=(?!<|\{|\$|%7B|YOUR|xxx)[A-Za-z0-9_\-]{16,}",
}


OUR_HOSTS = re.compile(r"scrape\.do|zyte\.com|scrapfly\.io|zenrows\.com|scrapingbee\.com|firecrawl\.dev|scrapegraphai\.com|"
                       r"scrapingant\.com|apify\.com|scraperapi\.com|oxylabs\.io|serpapi\.com|brightdata\.com|decodo\.com|"
                       r"scrapingdog\.com|webscrapingapi\.com|linear\.app|github\.com|runpod\.io|"
                       r"huggingface\.co|notion\.com|slack\.com|semrush\.com|ahrefs\.com|elevenlabs\.io|fal\.ai|"
                       r"googleapis\.com", re.I)


def roots(run_dir, models_dir=None):
    return {"run": run_dir, "repo": REPO, "models": models_dir}


def models_dir_of(arg):
    """The models root for the model packs: --models, else SCRAPE_AI_MODELS (environment, then .env). No default."""
    d = arg or secret("SCRAPE_AI_MODELS")
    return os.path.abspath(os.path.expanduser(d)) if d else None


def _source_sums(folder):
    """{relative path: sha256} for the files of a source folder, from its SHA256SUMS or its parent's (the router's
    checkpoint sits in ckpt/ under the file)."""
    for d, prefix in ((folder, ""), (os.path.dirname(folder), os.path.basename(folder) + "/")):
        p = os.path.join(d, "SHA256SUMS")
        if not os.path.exists(p):
            continue
        out = {}
        with open(p, encoding="utf-8") as f:
            for line in f:
                parts = line.strip().split(None, 1)
                if len(parts) != 2:
                    continue
                name = parts[1].strip().lstrip("*").replace("\\", "/")
                while name.startswith("./"):
                    name = name[2:]
                if prefix and not name.startswith(prefix):
                    continue
                out[name[len(prefix):]] = parts[0].lower()
        return out
    return {}


def serving_md(mid, m, cfg):
    """SERVING.md of a model pack: the serving line in full and how to run it."""
    env = {**(cfg.get("common_env") or {})} if m["kind"] == "fields" else {}
    env.update(m.get("env") or {})
    line = " ".join(f"{k}={v}" for k, v in env.items())
    weights = {"fields": f"LAYA_MODEL_DIRS={m.get('page_type')}=<this folder>", "router": "ROUTER_MODEL=<this folder>",
               "reviews": "LISTING_REVIEWS_MODELS=<this folder>",
               "list": "# the listing model folder: <this folder> (minimal/listing/lserve.py ListingModel loads it)"}.get(m["kind"], "")
    sc = m.get("scores") or {}
    lines = [f"# {m['title']}: model `{mid}`, arm `{m['arm']}`", "",
             f"Page type: `{m.get('page_type') or '(router: picks one)'}`. Status: {m.get('status')}.", "",
             "## Serving line (every switch)", "", "```", line, weights, "```", ""]
    if m.get("env_note"):
        lines += [m["env_note"], ""]
    lines += ["From a repo checkout, with this pack installed under SCRAPE_AI_MODELS:", "", "```",
              f"python scripts/serve.py env {mid}                 # the line above, with this folder filled in",
              f"python scripts/serve.py parse {mid} <page.html> --url <its address>",
              "```", "",
              "## Score (from CARD.md)", "",
              f"- Set: {sc.get('set')}",
              f"- Ours as served {sc.get('ours_as_served')}, Scrapfly "
              f"{'-' if sc.get('scrapfly') is None else sc.get('scrapfly')}: {sc.get('standing')}", ""]
    if m.get("model_sha256"):
        lines += [f"model.safetensors sha256: `{m['model_sha256']}`", ""]
    return "\n".join(lines)


def model_pack_files(name, final_dir, cards_dir, tmp):
    """[(root, rel path, abs path)] of one model pack: the served files from the final folder (each checked against
    the source SHA256SUMS and models/serving.json), the card, SERVING.md, LICENSE, NOTICE and a fresh SHA256SUMS of
    the folder."""
    cfg = _serving()
    mid = PACKS[name]["model"]
    m = cfg["models"][mid]
    if not final_dir or not os.path.isdir(final_dir):
        sys.exit(f"{name}: the final weights folder is not set or missing (--final or SCRAPE_AI_FINAL)")
    if not cards_dir or not os.path.isdir(cards_dir):
        sys.exit(f"{name}: the cards folder is not set or missing (--cards or SCRAPE_AI_CARDS)")
    src = os.path.join(final_dir, *m["source"].split("/"))
    sums = _source_sums(src)
    files, digests = [], {}
    for rel in m["source_files"]:
        p = os.path.join(src, *rel.split("/"))
        if not os.path.isfile(p):
            sys.exit(f"{name}: {p} is missing")
        h = sha256(p)
        if sums.get(rel) != h:
            sys.exit(f"{name}: {rel} does not match the source SHA256SUMS ({h[:12]} vs {str(sums.get(rel))[:12]})")
        if rel == "model.safetensors" and m.get("model_sha256") and h != m["model_sha256"]:
            sys.exit(f"{name}: model.safetensors {h[:12]} is not the one models/serving.json names "
                     f"({m['model_sha256'][:12]})")
        files.append((rel, p))
        digests[rel] = h
    work = os.path.join(tmp, mid)
    os.makedirs(work, exist_ok=True)
    card = os.path.join(cards_dir, m["card"])
    if not os.path.isfile(card):
        sys.exit(f"{name}: card {card} is missing")
    import shutil
    shutil.copyfile(card, os.path.join(work, "CARD.md"))
    with open(os.path.join(work, "SERVING.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(serving_md(mid, m, cfg))
    # the licence travels with the weights: models/LICENSE when the weights have their own licence, else the
    # repo's LICENSE; the repo's NOTICE (third-party notices and the marks line)
    lic = os.path.join(REPO, "models", "LICENSE")
    lic = lic if os.path.isfile(lic) else os.path.join(REPO, "LICENSE")
    for rel, src_p in (("LICENSE", lic), ("NOTICE", os.path.join(REPO, "NOTICE"))):
        if not os.path.isfile(src_p):
            sys.exit(f"{name}: {src_p} is missing: a model pack carries the licence and the NOTICE")
        shutil.copyfile(src_p, os.path.join(work, rel))
    for rel in ("CARD.md", "SERVING.md", "LICENSE", "NOTICE"):
        p = os.path.join(work, rel)
        files.append((rel, p))
        digests[rel] = sha256(p)
    with open(os.path.join(work, "SHA256SUMS"), "w", encoding="utf-8", newline="\n") as f:
        for rel in sorted(digests):
            f.write(f"{digests[rel]}  {rel}\n")
    files.append(("SHA256SUMS", os.path.join(work, "SHA256SUMS")))
    base = m["folder"].strip("/")
    return sorted(("models", f"{base}/{rel}", p) for rel, p in files)


def _match(rel, pat):
    rel = rel.replace("\\", "/")
    if pat.endswith("/**"):
        return rel == pat[:-3] or rel.startswith(pat[:-2])
    return rel.count("/") == pat.count("/") and fnmatch.fnmatch(rel, pat)  # "*" stays inside one folder


def pack_files(name, run_dir):
    """[(root, rel path, abs path)] of one pack, sorted."""
    out = {}
    rs = roots(run_dir)
    for root, pat in PACKS[name]["files"]:
        if pat.startswith("!"):
            continue
        base = rs[root]
        first = pat.split("*")[0].rstrip("/")
        start = os.path.join(base, first) if first else base
        cands = []
        if os.path.isfile(start):
            cands = [start]
        else:
            top = start if os.path.isdir(start) else os.path.dirname(start)
            for dp, dns, fns in os.walk(top):
                dns[:] = [d for d in dns if d not in ("__pycache__", ".git", ".venv", "node_modules")]
                cands += [os.path.join(dp, f) for f in fns]
        for p in cands:
            rel = os.path.relpath(p, base).replace("\\", "/")
            if not _match(rel, pat):
                continue
            if any(fnmatch.fnmatch(os.path.basename(rel), n) for n in NEVER):
                continue
            if any(_match(rel, x[1][1:]) for x in PACKS[name]["files"] if x[0] == root and x[1].startswith("!")):
                continue
            out[(root, rel)] = p
    return sorted((r, rel, p) for (r, rel), p in out.items())


def known_secrets():
    """Secret values from every .env in this repo and its sibling folders (values only in memory)."""
    vals = {}
    parent = os.path.dirname(REPO)
    envs = set(glob.glob(os.path.join(REPO, ".env")) + glob.glob(os.path.join(REPO, ".env.*")))
    for depth in ("*", os.path.join("*", "*"), os.path.join("*", "*", "*")):
        envs |= set(glob.glob(os.path.join(parent, depth, ".env")) + glob.glob(os.path.join(parent, depth, ".env.*")))
    for p in envs:
        try:
            text = open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for line in text.splitlines():
            m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
            if m and re.search(r"KEY|TOKEN|SECRET|PASS|PAT\b|AUTH|CRED|COOKIE|SESSION", m.group(1), re.I):
                v = m.group(2).strip().strip("\"'")
                if len(v) >= 12 and not v.lower().startswith(("http", "your", "<")):
                    vals[v.encode()] = m.group(1)
    return vals, len(envs)


def scan(path, secrets, pats):
    """-> list of hit names in one file (gzip members are scanned decompressed)."""
    import gzip
    try:
        data = gzip.open(path).read() if path.endswith(".gz") else open(path, "rb").read()
    except (OSError, EOFError):
        data = open(path, "rb").read()
    hits = [n for v, n in secrets.items() if v in data]
    if not path.endswith((".safetensors", ".png", ".jpg", ".jpeg", ".webp")):
        text = data.decode("utf-8", errors="ignore")
        for n, rx in pats.items():
            if n != "token in url":
                hits += [n] if rx.search(text) else []
                continue
            # scraped pages are full of other sites' public tokens (wishlist ajax, seal widgets): only a token sent to
            # an API we hold keys for counts. Our own key values are caught above whatever the host.
            for m in rx.finditer(text):
                if OUR_HOSTS.search(text[max(0, m.start() - 200):m.start()]):
                    hits.append(n)
                    break
    return hits


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _snapshot_db(p, tmp):
    """A consistent copy of a live SQLite file (the demo server keeps writing; its WAL is not packed)."""
    import sqlite3
    dst = os.path.join(tmp, os.path.basename(p))
    src = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    out = sqlite3.connect(dst)
    src.backup(out)
    out.close()
    src.close()
    return dst


def build(a):
    import tempfile
    secrets, n_env = known_secrets()
    pats = {n: re.compile(p) for n, p in PATTERNS.items()}
    print(f"secret scan: {len(secrets)} known values from {n_env} .env files + {len(pats)} patterns")
    os.makedirs(a.out, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="addons-", dir=a.out)
    man = {"built": time.strftime("%Y-%m-%d %H:%M"), "packs": {}}
    if os.path.exists(MANIFEST) and a.only:
        man = json.load(open(MANIFEST, encoding="utf-8"))
        man["built"] = time.strftime("%Y-%m-%d %H:%M")
    for name in PACKS:
        if a.only and name not in a.only:
            continue
        if PACKS[name].get("model"):
            files = model_pack_files(name, a.final, a.cards, tmp)
        else:
            files = [(r, rel, _snapshot_db(p, tmp) if p.endswith(".db") else p) for r, rel, p in pack_files(name, a.src)]
        bad = []
        print(f"{name}: scanning {len(files)} files", flush=True)
        for n, (root, rel, p) in enumerate(files, 1):
            h = scan(p, secrets, pats)
            if h:
                bad.append((root, rel, sorted(set(h))))
            if n % 2000 == 0:
                print(f"  {n}/{len(files)} scanned, {len(bad)} with hits", flush=True)
        if bad or a.dry_run:
            for root, rel, h in bad[:40]:
                print(f"  SECRET {name}: {root}/{rel}: {', '.join(h)}")
            print(f"{name}: {len(files)} files, {sum(os.path.getsize(p) for _, _, p in files) / 1e6:.0f} MB, "
                  f"{len(bad)} with hits")
            if bad and not a.dry_run:
                sys.exit(f"{name}: {len(bad)} files carry secrets; nothing written. Remove them or add an exclusion.")
            continue
        zp = os.path.join(a.out, name + ".zip")
        raw = 0
        with zipfile.ZipFile(zp, "w", allowZip64=True) as z:
            for root, rel, p in files:
                ct = zipfile.ZIP_STORED if p.lower().endswith(STORE) else zipfile.ZIP_DEFLATED
                z.write(p, f"{root}/{rel}", compress_type=ct)
                raw += os.path.getsize(p)
        if os.path.getsize(zp) >= 2 * 1024 ** 3:
            sys.exit(f"{name}: {os.path.getsize(zp) / 1e9:.2f} GB, over the 2 GB a GitHub release asset may have")
        man["packs"][name] = _entry(name, zp)
        _write_manifest(man)  # after every pack: a later failure keeps the packs already built
        print(f"{name}: {len(files)} files, {raw / 1e6:.0f} MB -> {os.path.getsize(zp) / 1e6:.0f} MB, no secrets")
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    if not a.dry_run:
        print("manifest:", MANIFEST)


def _entry(name, zp):
    with zipfile.ZipFile(zp) as z:
        infos = z.infolist()
    e = {"file": name + ".zip", "release": PACKS[name].get("release") or OCTOBER, "vertical": PACKS[name]["vertical"],
         "about": PACKS[name]["about"], "files": len(infos),
         "unpacked_mb": round(sum(i.file_size for i in infos) / 1e6, 1),
         "zip_mb": round(os.path.getsize(zp) / 1e6, 1), "sha256": sha256(zp)}
    if PACKS[name].get("model"):
        e["model"] = PACKS[name]["model"]
    return e


def _write_manifest(man):
    os.makedirs(os.path.dirname(MANIFEST), exist_ok=True)
    man["packs"] = {n: man["packs"][n] for n in PACKS if n in man["packs"]}
    with open(MANIFEST, "w", encoding="utf-8", newline="\n") as f:
        json.dump(man, f, indent=1)
        f.write("\n")


def index(a):
    """Manifest entries for zips already in --out (built by an earlier run that stopped before writing them)."""
    man = json.load(open(MANIFEST, encoding="utf-8")) if os.path.exists(MANIFEST) else {"packs": {}}
    man["built"] = time.strftime("%Y-%m-%d %H:%M")
    for name in a.only or PACKS:
        zp = os.path.join(a.out, name + ".zip")
        if os.path.exists(zp):
            man["packs"][name] = _entry(name, zp)
            print(f"{name}: indexed, {man['packs'][name]['files']} files, sha256 {man['packs'][name]['sha256'][:16]}")
    _write_manifest(man)


def install(a):
    import shutil
    man = json.load(open(MANIFEST, encoding="utf-8"))["packs"]
    rs = roots(a.run, models_dir_of(a.models))
    zips = []
    for x in a.zips:   # a folder (every pack zip in it), a pattern (shells such as PowerShell pass it unexpanded) or a file
        if os.path.isdir(x):
            zips += sorted(os.path.join(x, n["file"]) for n in man.values() if os.path.isfile(os.path.join(x, n["file"])))
        elif any(ch in x for ch in "*?["):
            zips += sorted(glob.glob(x))
        else:
            zips.append(x)
    if not zips:
        sys.exit(f"no pack zip found in {' '.join(a.zips)}")
    for i, zp in enumerate(zips, 1):
        name = os.path.basename(zp)[:-4]
        if name not in man:
            sys.exit(f"{zp}: not in addons/manifest.json")
        print(f"[{i}/{len(zips)}] {name}: checking sha256 of {os.path.getsize(zp) / 1e6:,.1f} MB ...", flush=True)
        got = sha256(zp)
        if got != man[name]["sha256"]:
            sys.exit(f"{zp}: sha256 {got[:12]}... does not match the manifest ({man[name]['sha256'][:12]}...); not extracted")
        with zipfile.ZipFile(zp) as z:
            used = {i.filename.partition("/")[0] for i in z.infolist()}
            if "models" in used and not rs["models"]:
                sys.exit(f"{zp}: a model pack needs a models folder: set SCRAPE_AI_MODELS (environment or .env) or "
                         f"pass --models <folder>")
            need = sum(i.file_size for i in z.infolist())
            for root in used & set(rs):
                if not rs[root]:
                    continue
                os.makedirs(rs[root], exist_ok=True)
                free = shutil.disk_usage(rs[root]).free
                if free < need + 512 * 1024 ** 2:
                    sys.exit(f"{zp}: {need / 1e9:.2f} GB to extract, {free / 1e9:.2f} GB free under {rs[root]}; "
                             f"nothing extracted")
            for info in z.infolist():
                root, _, rel = info.filename.partition("/")
                if root not in rs or not rs[root] or ".." in rel.split("/") or os.path.isabs(rel):
                    sys.exit(f"{zp}: unexpected entry {info.filename!r}; stopped")
                dest = os.path.join(rs[root], *rel.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with z.open(info) as src, open(dest, "wb") as out:
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        out.write(chunk)
        where = ", ".join(f"{r}/ -> {rs[r]}" for r in sorted(used & set(rs)))
        print(f"{name}: sha256 ok, {man[name]['files']} files: {where}", flush=True)


def check(a):
    man = json.load(open(MANIFEST, encoding="utf-8"))["packs"]
    mroot = models_dir_of(a.models)
    cfg = _serving()
    bad = 0
    for name in man:
        if man[name].get("model"):
            m = cfg["models"].get(man[name]["model"])
            if m is None:
                print(f"{name:34} {'model':12} not in models/serving.json")
                continue
            if not mroot:
                print(f"{name:34} {'model':12} unknown (SCRAPE_AI_MODELS not set; or pass --models)")
                continue
            d = os.path.join(mroot, *m["folder"].split("/"))
            sums = _source_sums(d)
            if not sums:
                state = f"missing (no {m['folder']}/SHA256SUMS)"
            else:
                missing = [r for r in sums if not os.path.isfile(os.path.join(d, *r.split("/")))]
                wrong = [] if missing or not a.hash else [r for r, h in sums.items()
                                                         if sha256(os.path.join(d, *r.split("/"))) != h]
                state = (f"incomplete ({len(missing)} of {len(sums)} files missing)" if missing else
                         f"damaged ({', '.join(wrong[:3])} differ)" if wrong else
                         f"installed{' (sha256 checked)' if a.hash else ''}")
                bad += bool(missing or wrong)
            print(f"{name:34} {'model':12} {state}")
            continue
        files = pack_files(name, a.run)
        # a total count alone passes when the repo/ side has grown (the demo's cache) and run/ is empty
        empty = sorted({r for r, p in PACKS[name]["files"] if not p.startswith("!")} - {f[0] for f in files})
        if empty:
            state = f"missing (nothing under {', '.join(r + '/' for r in empty)})"
        elif len(files) >= man[name]["files"]:
            state = "installed"
        else:
            state = f"missing ({len(files)} of {man[name]['files']} files)"
        print(f"{name:34} {man[name]['vertical']:12} {state}")
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--out", required=True)
    b.add_argument("--src", default=SRC_RUN, help="the run folder to read from")
    b.add_argument("--only", nargs="*", help="build only these packs")
    b.add_argument("--dry-run", action="store_true", help="list files and secret-scan hits, write nothing")
    b.add_argument("--final", default=os.environ.get("SCRAPE_AI_FINAL"), help="model packs: the final weights folder")
    b.add_argument("--cards", default=os.environ.get("SCRAPE_AI_CARDS"), help="model packs: the folder of the cards")
    i = sub.add_parser("install")
    i.add_argument("zips", nargs="+", help="pack zips, a pattern such as packs/extractai-model-*.zip, or a folder of them")
    i.add_argument("--run", default=RUN_DEFAULT)
    i.add_argument("--models", help="where model packs go (default: SCRAPE_AI_MODELS)")
    x = sub.add_parser("index")
    x.add_argument("--out", required=True)
    x.add_argument("--only", nargs="*")
    c = sub.add_parser("check")
    c.add_argument("--run", default=RUN_DEFAULT)
    c.add_argument("--models", help="the model packs' folder (default: SCRAPE_AI_MODELS)")
    c.add_argument("--hash", action="store_true", help="model packs: re-hash every file against its SHA256SUMS")
    a = ap.parse_args()
    {"build": build, "install": install, "check": check, "index": index}[a.cmd](a)
