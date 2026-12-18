"""Run any of the 12 models with its card's serving line, from models/serving.json (docs/USE.md, docs/INTEGRATE.md).

  python scripts/serve.py list                                 the models, their packs and whether they are installed
  python scripts/serve.py check [--hash]                       every installed model folder against its SHA256SUMS
  python scripts/serve.py env <model> [--format sh|ps|cmd|dotenv|json]
                                                               the environment of the model's serving line
  python scripts/serve.py run <model> -- <command ...>         run any command in that environment
  python scripts/serve.py parse <model|auto> <inputs ...> [--out results.jsonl]
                                                               parse HTML files, folders of them or URLs (batch)
  python scripts/serve.py manifest                             write minimal/'s models/manifest.json for the installed models
  python scripts/serve.py minimal <model> [--port 8080]        start minimal/ (the HTTP service) for one model

The models root is SCRAPE_AI_MODELS (the environment, else the repo's .env), or --models <folder>; each pack installs
its model under it (scripts/addons.py install). --weights <folder> serves another folder with the same line (a
candidate, or a model you trained).

In Python (set the environment before the engine is imported: it reads its switches at import time):

    import sys; sys.path.insert(0, "scripts")
    import serve
    page_type = serve.apply("event")       # the card's switches + the weights; ai/ goes on sys.path
    import engine
    engine.preload_specialists()
    out = engine.parse(html, url, memory={"site_type": page_type})

One model per process: models set different values of the same switch (CAND_K, OPT_FMT, ...), and the engine reads
them once per process. The Scrape.do token (SCRAPE_DO_TOKEN, for --fetch scrapedo) is read from the environment or
.env and never printed.
"""
import argparse
import gzip
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVING = os.path.join(REPO, "models", "serving.json")
HTML_EXT = (".html", ".htm", ".html.gz", ".htm.gz")


class Problem(Exception):
    """A user-facing error: printed as one line, exit code 2."""


# ---------------------------------------------------------------- configuration

def config():
    with open(SERVING, encoding="utf-8") as f:
        return json.load(f)


def _dotenv(name):
    """A value from the repo's .env (non-secret settings such as SCRAPE_AI_MODELS); None when absent."""
    p = os.path.join(REPO, ".env")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip()
            if k.startswith("export "):
                k = k[7:].strip()
            if k == name:
                v = v.strip().strip("\"'")
                return v or None
    return None


def setting(name):
    v = os.environ.get(name)
    return v if v not in (None, "") else _dotenv(name)


def secret(name):
    """A key from the environment, then .env, read by the repo's own reader (autoparser/core/secrets_env.py), which
    never prints a value. Loaded from its file so nothing is added to sys.path."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_scrape_ai_secrets_env",
                                                  os.path.join(REPO, "autoparser", "core", "secrets_env.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.secret(name)


def models_root(arg=None, must_exist=True):
    root = arg or setting("SCRAPE_AI_MODELS")
    if not root:
        raise Problem("no models folder: set SCRAPE_AI_MODELS (environment or .env) or pass --models <folder> "
                      "(the folder the model packs were installed into, docs/USE.md)")
    root = os.path.abspath(os.path.expanduser(root))
    if must_exist and not os.path.isdir(root):
        raise Problem(f"models folder {root} does not exist: install the packs first (python scripts/addons.py install ...)")
    return root


def model_entry(cfg, mid):
    if mid not in cfg["models"]:
        raise Problem(f"unknown model {mid!r}; one of: {', '.join(cfg['models'])}")
    return cfg["models"][mid]


def model_by_page_type(cfg, page_type):
    for mid, m in cfg["models"].items():
        if m.get("page_type") == page_type:
            return mid
    return None


def weights_dir(cfg, mid, root=None, weights=None):
    m = model_entry(cfg, mid)
    if weights:
        d = os.path.abspath(os.path.expanduser(weights))
    else:
        d = os.path.join(models_root(root), *m["folder"].split("/"))
    return d


def environment(cfg, mid, root=None, weights=None, candidate=False):
    """{name: value} of the model's serving line, with the weights folder handed to the engine (absolute path)."""
    m = model_entry(cfg, mid)
    env = {}
    if m["kind"] == "fields":
        env.update(cfg.get("common_env") or {})
    env.update(m.get("env") or {})
    if candidate:
        c = m.get("candidate")
        if not c:
            raise Problem(f"{mid} has no candidate in models/serving.json")
        if not weights:
            raise Problem(f"the candidate {c['arm']} has no pack: pass --weights <its folder>")
        env.update(c.get("env") or {})
    d = weights_dir(cfg, mid, root, weights)
    if m["kind"] == "fields":
        env["LAYA_MODEL_DIRS"] = f"{m['page_type']}={d}"
    elif m["kind"] == "router":
        env["ROUTER_MODEL"] = d
    elif m["kind"] == "reviews":
        env["LISTING_REVIEWS_MODELS"] = d
    return env


def apply(mid, models=None, weights=None, candidate=False, device=None):
    """Set this process's environment for one model and put the engine on sys.path. Call before importing engine.
    -> the engine page type (None for the router)."""
    cfg = config()
    m = model_entry(cfg, mid)
    if "engine" in sys.modules or "candidates" in sys.modules:
        raise Problem("serve.apply() must run before the engine is imported (it reads its switches at import time)")
    env = environment(cfg, mid, models, weights, candidate)
    os.environ.update(env)
    if device == "cpu":
        os.environ["CUDA_VISIBLE_DEVICES"] = "-1"   # "-1", not "": on Windows an empty value deletes the variable
    for p in code_paths(m):
        if p not in sys.path:
            sys.path.insert(0, p)
    return m.get("page_type")


def code_paths(m):
    """The folders a model's code imports from (flat imports, as the engine has them). List pages run on minimal's
    listing engine, which puts minimal/listing and minimal/engine on sys.path itself."""
    subs = {"fields": ["ai"], "router": ["ai"], "reviews": ["ai", "listing"], "list": ["minimal/listing"]}[m["kind"]]
    return [os.path.join(REPO, *sub.split("/")) for sub in subs]


# ---------------------------------------------------------------- list, check, env, run

def _sums(folder):
    """{relative path: sha256} from a folder's SHA256SUMS (formats 'hash  ./path' and 'hash *path')."""
    p = os.path.join(folder, "SHA256SUMS")
    out = {}
    if not os.path.exists(p):
        return out
    with open(p, encoding="utf-8") as f:
        for line in f:
            parts = line.strip().split(None, 1)
            if len(parts) != 2:
                continue
            name = parts[1].strip().lstrip("*").replace("\\", "/")
            while name.startswith("./"):
                name = name[2:]
            out[name] = parts[0].lower()
    return out


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_list(a):
    cfg = config()
    try:
        root = models_root(a.models)
    except Problem:
        root = None
    print(f"models root: {root or '(not set: SCRAPE_AI_MODELS)'}")
    print(f"{'model':16} {'page type':20} {'served arm':16} {'pack':34} installed")
    for mid, m in cfg["models"].items():
        if root:
            d = os.path.join(root, *m["folder"].split("/"))
            inst = "yes" if os.path.exists(os.path.join(d, "SHA256SUMS")) else "no"
        else:
            inst = "?"
        pack = m.get("pack") or "(none yet)"
        print(f"{mid:16} {str(m.get('page_type') or '-'):20} {m['arm'][:16]:16} {pack:34} {inst}")
    return 0


def cmd_check(a):
    cfg = config()
    root = models_root(a.models)
    bad = 0
    for mid, m in cfg["models"].items():
        if not m.get("pack"):
            continue
        d = os.path.join(root, *m["folder"].split("/"))
        sums = _sums(d)
        if not sums:
            print(f"{mid:16} not installed ({d})")
            continue
        missing = [n for n in sums if not os.path.exists(os.path.join(d, *n.split("/")))]
        wrong = []
        if a.hash and not missing:
            wrong = [n for n, h in sums.items() if _sha256(os.path.join(d, *n.split("/"))) != h]
        want = m.get("model_sha256")
        if want and sums.get("model.safetensors") not in (None, want):
            wrong.append("model.safetensors (SHA256SUMS differs from models/serving.json)")
        if missing or wrong:
            bad += 1
            print(f"{mid:16} BROKEN: missing {missing[:3]} wrong {wrong[:3]}")
        else:
            print(f"{mid:16} ok ({len(sums)} files{', sha256 checked' if a.hash else ''})")
    return 1 if bad else 0


def _quote(v, fmt):
    if fmt in ("sh", "dotenv"):
        return shlex.quote(v)
    if fmt == "ps":
        return "'" + v.replace("'", "''") + "'"
    return v


def cmd_env(a):
    cfg = config()
    env = environment(cfg, a.model, a.models, a.weights, a.candidate)
    if a.format == "json":
        print(json.dumps(env, indent=1))
        return 0
    for k, v in env.items():
        if a.format == "sh":
            print(f"export {k}={_quote(v, 'sh')}")
        elif a.format == "ps":
            print(f"$env:{k} = {_quote(v, 'ps')}")
        elif a.format == "cmd":
            print(f"set \"{k}={v}\"")
        else:
            print(f"{k}={_quote(v, 'dotenv')}")
    return 0


def cmd_run(a):
    cfg = config()
    if not a.command:
        raise Problem("give the command after --, for example: serve.py run event -- python my_script.py")
    env = {**os.environ, **environment(cfg, a.model, a.models, a.weights, a.candidate)}
    if a.device == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = "-1"
    env["PYTHONPATH"] = os.pathsep.join(code_paths(model_entry(cfg, a.model)) + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    cmd = list(a.command)
    import shutil   # Windows does not search a relative path with forward slashes: hand over a full path
    cmd[0] = os.path.abspath(cmd[0]) if os.path.exists(cmd[0]) else (shutil.which(cmd[0], path=env.get("PATH")) or cmd[0])
    return subprocess.call(cmd, env=env)


# ---------------------------------------------------------------- inputs

def _read_html(path):
    if path.lower().endswith(".gz"):
        with gzip.open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _placeholder_url(path):
    return "https://unknown.invalid/" + urllib.parse.quote(os.path.basename(path))


def gather(a):
    """[(url, file or None)] from the positional inputs, --list and --url."""
    items = []
    for x in a.inputs:
        if x.startswith(("http://", "https://")):
            items.append((x, None))
        elif os.path.isdir(x):
            for dp, _, fns in os.walk(x):
                for fn in sorted(fns):
                    if fn.lower().endswith(HTML_EXT):
                        items.append((None, os.path.join(dp, fn)))
        elif os.path.isfile(x) and x.lower().endswith(HTML_EXT):
            items.append((None, x))
        else:
            raise Problem(f"not a URL, an HTML file (.html, .htm, .html.gz) or a folder: {x}")
    if a.list:
        base = os.path.dirname(os.path.abspath(a.list))
        with open(a.list, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("{"):
                    r = json.loads(line)
                    url, p = r.get("url"), r.get("file") or r.get("html") or r.get("path")
                else:
                    url, _, p = line.partition("\t")
                    p = p.strip() or None
                if p and not os.path.isabs(p):
                    p = os.path.join(base, p)
                items.append((url, p))
    if a.url:
        if len(items) != 1 or items[0][1] is None:
            raise Problem("--url goes with exactly one HTML file")
        items = [(a.url, items[0][1])]
    if not items:
        raise Problem("no inputs: give HTML files, folders, URLs or --list <file>")
    # absolute paths: `auto` hands the list to other processes that read it from a temporary folder
    return [(u or _placeholder_url(p), os.path.abspath(p) if p else None) for u, p in items]


def fetch(url, how, render=False):
    """Page HTML for a URL: 'direct' (plain HTTP from this machine) or 'scrapedo' (the Scrape.do API, SCRAPE_DO_TOKEN)."""
    if how == "scrapedo":
        token = secret("SCRAPE_DO_TOKEN")
        if not token:
            raise Problem("--fetch scrapedo needs SCRAPE_DO_TOKEN (environment or .env)")
        q = {"token": token, "url": url}
        if render:
            q["render"] = "true"
        req = urllib.request.Request("https://api.scrape.do/?" + urllib.parse.urlencode(q))
    else:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; scrape-ai-serve/1.0)"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            body = r.read()
            charset = r.headers.get_content_charset() or "utf-8"
            return r.status, body.decode(charset, "replace")
    except urllib.error.HTTPError as e:   # the message names the status only: the request URL holds the token
        return e.code, None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise Problem(f"fetch failed for {url}: {type(e).__name__}") from None


# ---------------------------------------------------------------- parse (one model in this process)

def _clean(v):
    return json.loads(json.dumps(v, ensure_ascii=False, default=str))


def field_conf(source, value):
    """A field's confidence from its source tag, as minimal/core/laya.py field_conf gives it to the HTTP service:
    "laya:0.87" -> 0.87 (a yes/no answer: |2p - 1|), "agree:0.97" -> 0.97, structured/page/only-candidate -> 1.0."""
    import re
    if source is None or value is None:
        return None
    m = re.match(r"([a-z]+(?:-[a-z]+)*):(\d(?:\.\d+)?)$", str(source))
    if m:
        tag, p = m.group(1), float(m.group(2))
        if tag in ("laya", "laya-fill") and isinstance(value, bool):
            return round(abs(2 * p - 1), 3)
        return p
    if str(source) in ("page", "only-candidate", "structured", "memory"):
        return 1.0
    return None


def confidences(data, source):
    conf = {n: field_conf(source.get(n), v) for n, v in data.items()}
    if data.get("currency") is not None and conf.get("currency") is None:   # the currency carries the price's
        conf["currency"] = conf.get("price") if data.get("price") is not None else 1.0
    return conf


def parse_in_process(a, mid, items, out):
    cfg = config()
    m = model_entry(cfg, mid)
    page_type = apply(mid, a.models, a.weights, a.candidate, a.device)
    if m["kind"] in ("fields", "router"):
        import torch
        if a.threads:
            torch.set_num_threads(a.threads)
        import engine
        t0 = time.time()
        if m["kind"] == "router":
            engine.load_page_router()
        else:
            engine.preload_specialists()
        load_s = round(time.time() - t0, 1)
    elif m["kind"] == "reviews":
        import reviews as R
        load_s = 0.0
    else:   # list pages: minimal's listing engine (rules + Laya-listing) on the installed pack's folder (or --weights)
        folder = weights_dir(cfg, mid, a.models, a.weights)
        if not os.path.isdir(folder):
            raise Problem(f"no listing model folder at {folder}: install the pack extractai-model-list-pages "
                          "(python scripts/addons.py install ...) or pass --weights <a listing model folder>")
        import lserve as L
        t0 = time.time()
        lm = L.ListingModel(folder).load(device=a.device or "auto", want_laya=a.list_engine != "rules")
        load_s = round(time.time() - t0, 1)
    n = 0
    for url, path in items:
        rec = {"model": mid, "url": url, "file": path}
        try:
            if path:
                html = _read_html(path)
            else:
                status, html = fetch(url, a.fetch, a.render)
                rec["fetch_status"] = status
                if html is None:
                    raise Problem(f"fetch answered {status}")
            t = time.time()
            if m["kind"] == "fields":
                o = engine.parse(html, url, memory={"site_type": page_type}, hide_structured=a.alone)
                rec.update(page_type=o["site_type"], data=_clean(o["data"]), source=_clean(o["source"]),
                           confidence=confidences(o["data"], o["source"]))
            elif m["kind"] == "router":
                cls, conf = engine.router_page_type(html, url)
                rec.update(router_class=cls, confidence=conf,
                           page_type=engine.router_site_type(cls, engine.Page(html, url), url),
                           model_for_page=_model_for_class(cfg, cls))
            elif m["kind"] == "reviews":
                o = R.read_reviews(html, url, mode="model" if a.alone else "served")
                rec.update(data=_clean(o))
            else:
                res = lm.parse(html, url, a.entity, engine=a.list_engine)
                rec.update(data=_clean(L.contract(res)), engine=res.get("engine"))
            rec["ms"] = int((time.time() - t) * 1000)
        except Problem as e:
            rec["error"] = str(e)
        except Exception as e:   # one bad page never stops a batch; the error is in its record
            rec["error"] = f"{type(e).__name__}: {e}"[:400]
        out.write(json.dumps(rec, ensure_ascii=False) + "\n")
        out.flush()
        n += 1
    print(f"{mid}: {n} pages, model load {load_s} s", file=sys.stderr)


def _model_for_class(cfg, cls):
    if cls in (None, "", "none"):
        return None
    if cls == "list_page":
        return "list-pages"
    return model_by_page_type(cfg, cls)


def cmd_parse(a):
    if a.model != "auto":
        model_entry(config(), a.model)   # an unknown model id fails before any input is read
    items = gather(a)
    out = open(a.out, "w", encoding="utf-8") if a.out else sys.stdout
    try:
        if a.model != "auto":
            parse_in_process(a, a.model, items, out)
            return 0
        return parse_auto(a, items, out)
    finally:
        if a.out:
            out.close()


def parse_auto(a, items, out):
    """The router first (one process), then one process per page type it found (each with its own serving line)."""
    cfg = config()
    me = [sys.executable, os.path.abspath(__file__)]
    common = (["--models", a.models] if a.models else []) + (["--device", a.device] if a.device else []) + \
             (["--threads", str(a.threads)] if a.threads else []) + (["--fetch", a.fetch] if a.fetch else []) + \
             (["--alone"] if a.alone else [])
    with tempfile.TemporaryDirectory(prefix="serve-auto-") as tmp:
        lst = os.path.join(tmp, "all.jsonl")
        with open(lst, "w", encoding="utf-8") as f:
            for url, p in items:
                if p is None:   # fetch once here, so the router and the page model read the same HTML
                    status, html = fetch(url, a.fetch, a.render)
                    if html is None:
                        out.write(json.dumps({"model": "router", "url": url, "fetch_status": status,
                                              "error": f"fetch answered {status}"}) + "\n")
                        continue
                    p = os.path.join(tmp, f"page{len(os.listdir(tmp)):05d}.html")
                    with open(p, "w", encoding="utf-8") as g:
                        g.write(html)
                f.write(json.dumps({"url": url, "file": p}) + "\n")
        routed = os.path.join(tmp, "routed.jsonl")
        if subprocess.call(me + ["parse", "router", "--list", lst, "--out", routed] + common) != 0:
            raise Problem("the router run failed (see above)")
        groups = {}
        with open(routed, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                out.write(json.dumps(r, ensure_ascii=False) + "\n")
                target = r.get("model_for_page")
                if target and cfg["models"].get(target, {}).get("pack"):
                    groups.setdefault(target, []).append({"url": r["url"], "file": r["file"]})
        for target, rows in groups.items():
            gl, go = os.path.join(tmp, f"{target}.list.jsonl"), os.path.join(tmp, f"{target}.out.jsonl")
            with open(gl, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(r) + "\n" for r in rows)
            code = subprocess.call(me + ["parse", target, "--list", gl, "--out", go] + common)
            if code != 0:
                print(f"{target}: the run failed (exit {code}); its pages have no field record", file=sys.stderr)
                continue
            with open(go, encoding="utf-8") as f:
                for line in f:
                    out.write(line)
    return 0


# ---------------------------------------------------------------- minimal/ (the HTTP service)

def write_manifest(cfg, root):
    """models/manifest.json of minimal's models contract (minimal/README.md) for every installed field model and, when
    its pack is installed, the list-pages model (page type listing_page, "kind": "listing"). The file is rebuilt from
    models/serving.json and the installed packs each time. A process loads only the page types SDOAI_PAGE_TYPES names
    (`serve.py minimal <model>` names its own), so an entry costs nothing in a process that does not load it."""
    man = {"schema": 1, "updated": time.strftime("%Y-%m-%dT%H:%M:%S"), "page_types": {}}
    for mid, m in cfg["models"].items():
        if m["kind"] not in ("fields", "list"):   # the router and reviews are not served from the manifest
            continue
        d = os.path.join(root, *m["folder"].split("/"))
        sums = _sums(d)
        if "model.safetensors" not in sums:
            continue
        files = {n: h for n, h in sums.items() if n != "model.safetensors" and not n.endswith(".md")}   # CARD.md, SERVING.md: docs
        model_id = m["folder"].split("/")[-1]
        entry = {"sha256": sums["model.safetensors"], "files": files, "base": "jhu-clsp/mmBERT-base",
                 "source": f"scrape-ai model pack {m.get('pack')}", "eval": m.get("scores")}
        if m["kind"] == "list":   # a listing model folder (minimal/core/listing.py answers it)
            entry = {"kind": "listing", **entry}
        man["page_types"][m["page_type"]] = {
            "active": model_id, "shadow": None, "shadow_sample": 0.0, "models": {model_id: entry}}
    if not man["page_types"]:
        raise Problem(f"no installed field or list-pages model under {root}: install a model pack first")
    p = os.path.join(root, "manifest.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(man, f, indent=1)
        f.write("\n")
    os.replace(tmp, p)
    return p, list(man["page_types"])


def cmd_manifest(a):
    cfg = config()
    root = models_root(a.models)
    p, pts = write_manifest(cfg, root)
    print(f"{p}: {', '.join(pts)}")
    return 0


def cmd_minimal(a):
    cfg = config()
    m = model_entry(cfg, a.model)
    if m["kind"] not in ("fields", "list"):
        raise Problem(f"{a.model} is not served by minimal/ through this command (kind {m['kind']}); "
                      "see docs/INTEGRATE.md")
    root = models_root(a.models)
    _, pts = write_manifest(cfg, root)
    if m["kind"] == "list" and m["page_type"] not in pts:
        raise Problem(f"{a.model} is not installed under {root}: install the pack {m.get('pack')} first "
                      "(python scripts/addons.py install ...)")
    env = {**os.environ, **environment(cfg, a.model, a.models)}
    env.update(SDOAI_MODELS_DIR=root, SDOAI_PAGE_TYPES=m["page_type"], SDOAI_DEVICE=a.device or "auto",
               PYTHONHASHSEED=env.get("PYTHONHASHSEED", "0"))
    if a.data:
        env["AP_DATA_DIR"] = os.path.abspath(a.data)
    if a.admin_local:
        env["SDOAI_ADMIN_LOCAL"] = "1"
    if a.tier1_only:
        env["SDOAI_AUTOPARSER"] = "0"
    cmd = [sys.executable, os.path.join(REPO, "minimal", "server.py"), "--port", str(a.port)] + (a.extra or [])
    print(f"minimal/ for {a.model} ({m['page_type']}, {m['arm']}) on http://127.0.0.1:{a.port}", file=sys.stderr)
    return subprocess.call(cmd, env=env, cwd=os.path.join(REPO, "minimal"))


# ---------------------------------------------------------------- command line

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, weights=True):
        p.add_argument("--models", help="the models root (default: SCRAPE_AI_MODELS)")
        if weights:
            p.add_argument("--weights", help="serve this folder instead of the installed pack (same serving line)")
            p.add_argument("--candidate", action="store_true", help="the model's candidate line (models/serving.json)")

    p = sub.add_parser("list")
    p.add_argument("--models")
    p = sub.add_parser("check")
    p.add_argument("--models")
    p.add_argument("--hash", action="store_true", help="re-hash every file (slow: about 680 MB a model)")
    p = sub.add_parser("env")
    p.add_argument("model")
    p.add_argument("--format", choices=("sh", "ps", "cmd", "dotenv", "json"), default="dotenv")
    common(p)
    p = sub.add_parser("run")
    p.add_argument("model")
    p.add_argument("--device", choices=("auto", "cpu", "cuda"))
    common(p)
    p = sub.add_parser("parse")
    p.add_argument("model", help="a model id, or auto (the router picks the model page by page)")
    p.add_argument("inputs", nargs="*", help="HTML files (.html, .htm, .html.gz), folders of them, or URLs")
    p.add_argument("--list", help="a file of 'url<TAB>path' lines or JSON lines {url, file}")
    p.add_argument("--url", help="the page's address, for exactly one HTML file")
    p.add_argument("--out", help="JSON lines file (default: standard output)")
    p.add_argument("--fetch", choices=("direct", "scrapedo"), default="direct", help="how URLs are fetched")
    p.add_argument("--render", action="store_true", help="with --fetch scrapedo: render the page in a browser")
    p.add_argument("--device", choices=("auto", "cpu", "cuda"))
    p.add_argument("--threads", type=int, help="torch threads on CPU")
    p.add_argument("--alone", action="store_true", help="the model alone: the page's markup hidden (evaluation)")
    p.add_argument("--entity", default="generic", help="list pages: product, listing, job, article, serp, generic")
    p.add_argument("--list-engine", default="rules+laya", choices=("rules", "rules+laya"), help="list pages only")
    common(p)
    p = sub.add_parser("manifest")
    p.add_argument("--models")
    p = sub.add_parser("minimal")
    p.add_argument("model")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--device", choices=("auto", "cpu", "cuda", "cuda:0"))
    p.add_argument("--data", help="AP_DATA_DIR: the service's SQLite, events and ledger (default minimal/data)")
    p.add_argument("--admin-local", action="store_true", help="SDOAI_ADMIN_LOCAL=1: admin routes for loopback clients")
    p.add_argument("--tier1-only", action="store_true", help="SDOAI_AUTOPARSER=0: /v1/parse only, no parser builds")
    p.add_argument("--models")
    argv = list(sys.argv[1:] if argv is None else argv)
    tail = []
    if "--" in argv:   # serve.py run <model> [options] -- <command ...>; serve.py minimal <model> [options] -- <server args>
        i = argv.index("--")
        argv, tail = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    a.command = a.extra = tail
    try:
        return {"list": cmd_list, "check": cmd_check, "env": cmd_env, "run": cmd_run, "parse": cmd_parse,
                "manifest": cmd_manifest, "minimal": cmd_minimal}[a.cmd](a)
    except Problem as e:
        print(f"serve.py: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
