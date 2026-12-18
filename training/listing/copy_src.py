"""Copy the code the listing retraining needs into training/listing/src/ (verbatim) and write SOURCES.md.

  python training/listing/copy_src.py [--check]

The copy mirrors the repo layout (src/listing, src/ai, src/autoparser/core), so the copied common.py finds ai/ and
autoparser/ next to itself exactly as in the repo. Which listing modules: the import closure of ROOTS, computed from
the code (a module a root imports, at any depth, is copied). Code, briefs and docs only: no data, no gold, no test
pages, no secrets (.env is never copied). --check compares the copy with the repo and exits 1 on any difference.
"""
import argparse
import ast
import hashlib
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SRC = os.path.join(HERE, "src")

ROOTS = [  # what the retraining runs; their imports come along
    "ll_data", "ll_feat", "ll_model", "ll_run", "ll_sel", "ll_gate", "ll_final", "ll_pod", "ll_report",   # the model
    "factory", "factory_api", "factory_calib", "expand_specs",                                       # labels
    "labels2", "train_labels",                                                                       # weak pages
    "eval4_plan", "eval4_fetch", "eval4_tool", "gold_tool", "gold_all",                             # a fresh sealed set
    "score", "brand_split", "guard", "run", "p2", "rank",                                            # rules, scoring
]
DOCS = ["listing/README.md", "listing/FACTORY.md", "listing/EVAL4.md"]
DIRS = ["listing/factory_briefs", "listing/tests"]
AI_ROOTS = ["candidates"]
EXTRA = ["autoparser/core/__init__.py", "autoparser/core/secrets_env.py"]


def closure(folder, roots):
    local = {f[:-3] for f in os.listdir(folder) if f.endswith(".py")}
    seen, stack = set(), [r for r in roots if r in local]
    while stack:
        m = stack.pop()
        if m in seen:
            continue
        seen.add(m)
        tree = ast.parse(open(os.path.join(folder, m + ".py"), encoding="utf-8").read())
        for n in ast.walk(tree):
            names = []
            if isinstance(n, ast.Import):
                names = [a.name.split(".")[0] for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
                names = [n.module.split(".")[0]]
            stack += [x for x in names if x in local and x not in seen]
    return sorted(seen)


def _imports(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            out.add(n.module.split(".")[0])
    return out


def plan():
    listing_dir = os.path.join(REPO, "listing")
    listing_mods = closure(listing_dir, ROOTS)
    local = {f[:-3] for f in os.listdir(listing_dir) if f.endswith(".py")}
    files = [f"listing/{m}.py" for m in listing_mods]
    files += [f"ai/{m}.py" for m in closure(os.path.join(REPO, "ai"), AI_ROOTS)]
    files += EXTRA + [d for d in DOCS if os.path.exists(os.path.join(REPO, d))]
    for d in DIRS:
        for f in sorted(os.listdir(os.path.join(REPO, d))):
            if not f.endswith((".py", ".md")):
                continue
            if d == "listing/tests" and f.endswith(".py"):
                # A test of a listing module outside the retraining closure (e.g. test_reviews.py -> reviews.py) would
                # fail to import in the copy: it stays out.
                if (_imports(os.path.join(REPO, d, f)) & local) - set(listing_mods):
                    continue
            files.append(f"{d}/{f}")
    return files


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    files = plan()
    if a.check:
        bad = [f for f in files if not os.path.exists(os.path.join(SRC, f)) or
               sha(os.path.join(SRC, f)) != sha(os.path.join(REPO, f))]
        print("COPY-OK" if not bad else f"COPY-STALE: {len(bad)} files differ from the repo: {bad[:10]}")
        sys.exit(1 if bad else 0)
    if os.path.isdir(SRC):
        shutil.rmtree(SRC)
    rows = []
    for f in files:
        dst = os.path.join(SRC, f)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(REPO, f), dst)
        rows.append((f, os.path.getsize(dst), sha(dst)[:12]))
    lines = ["# Sources of `training/listing/src/`", "",
             "Verbatim copies of repo files, made by `python training/listing/copy_src.py` (the import closure of the",
             "retraining entry points; `--check` compares the copy with the repo). The layout mirrors the repo, so the copied",
             "`listing/common.py` finds `ai/` and `autoparser/` next to itself. Code, briefs and docs only: no data, no gold,",
             "no test pages, no `.env`.", "",
             f"{len(rows)} files.", "", "| Copy (`src/...`) | Origin (repo root) | Bytes | sha256 (12) |", "|---|---|---|---|"]
    lines += [f"| `{f}` | `{f}` | {n:,} | `{h}` |" for f, n, h in rows]
    open(os.path.join(HERE, "SOURCES.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print(f"copied {len(rows)} files to {SRC}")


if __name__ == "__main__":
    main()
