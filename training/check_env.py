"""One-command check that this machine can run the training loop (training/README.md, Prerequisites).

  .venv\\Scripts\\python.exe training\\check_env.py            (from the scrape-ai repo root; Windows)
  .venv/bin/python training/check_env.py                       (macOS, Linux)
  ... --page-type real_estate_listing

Prints one line per prerequisite: OK or MISSING, which step needs it, and the fix (usually an add-on pack, ADDONS.md).
Never prints a secret: keys are only checked for presence. Exit 0 when every check needed by steps 1-5 passes.
--dry-run is accepted for symmetry with the other scripts (this script only reads).
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

PACK_OF = [  # (path fragment under SCRAPE_AI_RUN or the repo, add-on pack that ships it); scripts/addons.py PACKS
    ("models/prod-v5", "scrape-ai-ecom"), ("data/product_", "scrape-ai-ecom"), ("gold/gold_re_", "scrape-ai-realestate"),
    ("gold/", "scrape-ai-ecom"), ("lockbox/", "scrape-ai-ecom"), ("bench/results", "scrape-ai-ecom"),
    ("autoparser/data/failures", "scrape-ai-ecom"), ("models/re-elements", "scrape-ai-realestate"),
    ("data/re_", "scrape-ai-realestate"), ("autoparser/data/autoparser.db", "scrape-ai-shared"),
    ("autoparser/data/cache", "scrape-ai-shared"), ("data/tasks_", "no pack: generalist-era sets on the PC that built them"),
]


def pack_for(path):
    p = path.replace("\\", "/")
    for frag, pack in PACK_OF:
        if frag in p:
            return pack
    return "?"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--page-type", default="ecommerce_product", choices=lib.PAGE_TYPES)
    ap.add_argument("--dry-run", action="store_true", help="no effect: this script only reads")
    a = ap.parse_args()
    rows, bad = [], 0

    def check(ok, what, steps, fix, required=True):
        nonlocal bad
        bad += (not ok) and required
        rows.append((("OK" if ok else "MISSING" if required else "missing (optional)"), what, steps, "" if ok else fix))

    exe = os.path.abspath(sys.executable).replace("\\", "/")
    check("/.venv/" in exe and exe.startswith(lib.REPO.replace("\\", "/")), f"Python is the repo's .venv ({sys.version.split()[0]})",
          "all", "run with .venv\\Scripts\\python.exe (AGENTS.md step 2); the tests fail elsewhere (tldextract, laya)")
    for mod, steps in (("tldextract", "2 split"), ("laya", "2 rows, 3 train check"), ("torch", "2 rows, 4 gate"),
                       ("lxml", "2 labels"), ("trafilatura", "2 labels"), ("huggingface_hub", "3 train")):
        check(importlib.util.find_spec(mod) is not None, f"python module {mod}", steps, "pip install -r requirements.txt in the .venv")
    for d in ("ai", "bench", "runpod", "autoparser"):
        check(os.path.isdir(os.path.join(lib.REPO, d)), f"repo folder {d}/", "all", "run from a full scrape-ai checkout")
    run = lib.run_root()
    check(os.path.isdir(run), f"SCRAPE_AI_RUN = {run}", "all", "set SCRAPE_AI_RUN in .env; install the packs (ADDONS.md)")
    gates = json.load(open(lib.GATES, encoding="utf-8"))[a.page_type]
    for s in gates["sets"]:
        if "${ROUND}" in s["tasks"]:
            continue
        for k in ("tasks", "gold"):
            p = lib.expand(s.get(k))
            if p:
                check(os.path.exists(p), f"eval set {s['name']} {k}: {p}", "2 exclusion, 4 gate", f"pack {pack_for(p)}")
    for p in gates.get("never_train", []):
        p = lib.expand(p)
        check(os.path.exists(p), f"never-train set {p}", "2 exclusion", f"pack {pack_for(p)}")
    for p in gates.get("never_train_optional", []):
        p = lib.expand(p)
        check(os.path.exists(p), f"never-train set {p}", "2 exclusion", pack_for(p), required=False)
    for name, sets in gates.get("predictions", {}).items():
        for sname, p in sets.items():
            p = lib.expand(p)
            check(os.path.exists(p), f"stored predictions {name}/{sname}", "4 gate without a GPU run", f"pack {pack_for(p)}",
                  required=name in ("prod-v5", "re-elements"))
    live = os.path.join(run, "models", "prod-v5" if a.page_type == "ecommerce_product" else "re-elements")
    check(os.path.exists(os.path.join(live, "model.safetensors")), f"live model {live}", "3 continue base, 4 gate, 5 package",
          f"pack {pack_for(live)}")
    db = os.path.join(lib.AUTOPARSER, "data", "autoparser.db")
    check(os.path.exists(db), f"a store to export (demo: {db})", "1 export", "pack scrape-ai-shared, or --db <live store>")
    node = shutil.which("node")
    ver = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip() if node else ""
    major = int(ver.lstrip("v").split(".")[0]) if ver else 0
    check(major >= 22, f"node {ver or 'not found'} (>= 22.13, package.json)", "3 train", "install Node.js 22 LTS")
    for tool in ("ssh", "scp", "tar"):
        check(shutil.which(tool) is not None, f"{tool} on PATH", "3 train (pod.mjs push/pull/run)", "Git for Windows or OpenSSH")
    ssh_key = os.path.expanduser(os.environ.get("RUNPOD_SSH_KEY") or os.path.join("~", ".ssh", "runpod_ed25519"))
    check(os.path.exists(ssh_key + ".pub"), f"ssh key {ssh_key}(.pub) (RUNPOD_SSH_KEY)", "3 train",
          f"ssh-keygen -t ed25519 -f {ssh_key} (pod.mjs puts the .pub on each pod), or set RUNPOD_SSH_KEY to your key")
    sys.path.insert(0, lib.AUTOPARSER)
    from core.secrets_env import read_env_key  # values are only tested for presence, never printed
    key_file = os.environ.get("RUNPOD_KEY_FILE")    # vpod.mjs: a separate file with a RUNPOD_API_KEY= line
    has_pod = bool(os.environ.get("RUNPOD_API_KEY") or read_env_key("RUNPOD_API_KEY"))
    has_vpod = bool(key_file and read_env_key("RUNPOD_API_KEY", os.path.expanduser(key_file)))
    check(has_pod or has_vpod, "RUNPOD_API_KEY (pod.mjs: the environment or this repo's .env; vpod.mjs: RUNPOD_KEY_FILE)",
          "3 train", "add RUNPOD_API_KEY=<key> to the environment or .env")
    check(bool(os.environ.get("SDOAI_ADMIN_TOKEN")), "SDOAI_ADMIN_TOKEN in the environment", "6-9 switch (only if the API sets one)",
          "export the token minimal/ runs with", required=False)
    pol = lib.load_policy()
    check(pol["ai_written_labels"]["granted"], "labels from AI-written parsers (policy.json ai_written_labels)",
          "2 parser labels", "markup + referee labels work without it", required=False)

    w = max(len(r[1]) for r in rows)
    for st, what, steps, fix in rows:
        print(f"{st:<18} {what:<{w}}  [{steps}]" + (f"  -> {fix}" if fix else ""))
    print(f"\n{'READY' if not bad else f'NOT READY: {bad} required item(s) missing'} for steps 1-5 ({a.page_type})")
    sys.exit(0 if not bad else 1)


if __name__ == "__main__":
    main()
