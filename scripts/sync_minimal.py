"""Keep minimal/ (the HTTP service's copy of the engine) in step with ai/ and listing/ (docs/MODIFY.md, section 6).

  python scripts/sync_minimal.py              compare only: which engine files differ, and the listing copies' check
  python scripts/sync_minimal.py --write      copy the engine files that differ, refresh the listing copies
  python scripts/sync_minimal.py --tests      then run the three test suites (minimal, autoparser, training)

minimal/engine/ mirrors the files of ai/ that the service imports (ENGINE below; no data files since 18 Dec 2026, when
the brand name list and its two word lists were removed: nothing built from data is read when serving). The listing
copies are minimal/tools/listing_sync.py's job (verbatim, patched and trimmed copies of listing/). Exit code 1 when
something differs and --write was not given, so a check can gate a commit.
"""
import argparse
import filecmp
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGINE = ["brand_read", "cand_modes", "candidates", "dates", "engine", "fields", "fix_codes", "fix_price", "fix_stock",
          "page_shot", "product_finders", "spans", "stock_read", "stock_words", "re_finders", "r2_readers", "speed",
          "date_reader", "v21_marks", "brand_v22", "re_price2", "re_bath2", "re_bed2", "re_area3"]
DATA = []   # data files copied beside the engine: none (the brand lists were removed on 18 Dec 2026)
SWITCHES = {"RE_FINDERS": "1", "RE_MARKUP_GUARD": "1", "RE_AGENT_GUARD": "1", "RE_RENT": "1", "RE_LANG": "1",
            "RE_PRICE_STRICT": "1", "RE_FORMS": "1", "RE_FORMS3": "1", "RE_FORMS4": "1", "RE_NONE_KEEP": "0.95",
            "RE_BATH2": "1", "RE_CUR2": "1", "RE_PRICE2": "1", "RE_AREA3": "1", "RE_BATH4": "1", "SPEED": "1",
            "DATE_READER": "1", "ROUTER_STATE": "cueL", "READER_PLUS": "1", "SPANS": "0"}


def engine_diff():
    rows = []
    for f in [n + ".py" for n in ENGINE] + DATA:
        src, dst = os.path.join(REPO, "ai", f), os.path.join(REPO, "minimal", "engine", f)
        if not os.path.exists(src):
            rows.append((f, "not in ai/"))
        elif not os.path.exists(dst):
            rows.append((f, "missing in minimal/engine"))
        elif not filecmp.cmp(src, dst, shallow=False):
            rows.append((f, "differs"))
        else:
            rows.append((f, "same"))
    return rows


def run(cmd, cwd):
    print("$", " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=cwd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="copy what differs (minimal/engine and minimal/listing)")
    ap.add_argument("--tests", action="store_true", help="run the test suites afterwards")
    a = ap.parse_args()
    py = sys.executable
    rows = engine_diff()
    stale = [f for f, st in rows if st in ("differs", "missing in minimal/engine")]
    for f, st in rows:
        if st != "same":
            print(f"engine  {f:28} {st}")
    print(f"engine  {len(rows) - len(stale)} of {len(rows)} files the same")
    if a.write:
        for f in stale:
            shutil.copyfile(os.path.join(REPO, "ai", f), os.path.join(REPO, "minimal", "engine", f))
            print(f"engine  {f:28} copied")
    lst = [py, "-X", "utf8", "tools/listing_sync.py", "--repo", REPO] + ([] if a.write else ["--check"])
    code = run(lst, os.path.join(REPO, "minimal"))
    if a.write:
        code = run([py, "-X", "utf8", "tools/listing_sync.py", "--repo", REPO, "--check"], os.path.join(REPO, "minimal"))
    env = {**os.environ, **SWITCHES}
    imp = subprocess.call([py, "-X", "utf8", "-c",
                           "import engine, candidates, cand_modes, re_finders, fields, speed, date_reader, v21_marks, "
                           "brand_v22, re_price2, re_bath2, re_bed2, re_area3, r2_readers; "
                           "print('minimal/engine imports with every switch on')"],
                          cwd=os.path.join(REPO, "minimal", "engine"), env=env)
    failed = 0
    if a.tests:
        env_t = {**os.environ, "CUDA_VISIBLE_DEVICES": "-1"}   # "-1": an empty value deletes the variable on Windows
        for name, cwd, args in (("minimal", "minimal", ["-s", "tests"]), ("autoparser", "autoparser", ["-s", "tests"]),
                                ("training", ".", ["-s", "training/tests"])):
            print(f"== tests: {name}", flush=True)
            failed += subprocess.call([py, "-X", "utf8", "-m", "unittest", "discover"] + args,
                                      cwd=os.path.join(REPO, cwd), env=env_t) != 0
    if failed or imp != 0:
        return 1
    if not a.write and (stale or code != 0):
        print("out of step: run with --write, then the tests")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
