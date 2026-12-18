"""Assemble the hand-over folder: this code + the models laid out per the models contract + a filled manifest.

  python bundle.py                                    -> $SCRAPE_AI_BUNDLE_OUT (models hard-linked from $SCRAPE_AI_RUN)
  python bundle.py --out <folder> --run <packs folder> [--dry-run] [--force] [--zip <file.zip>]
--out defaults to SCRAPE_AI_BUNDLE_OUT and --run to SCRAPE_AI_RUN (environment); with a variable not set, pass the flag.

Models: every file of a model folder except training checkpoints (checkpoint_*/) goes to
<out>/models/<page_type>/<model_id>/. Files of 1 MB and more (the weights, the tokenizer) are NTFS hard links to the
packs folder, so the bundle takes no extra disk; smaller files (configs, reports) are copied, so editing one in the
bundle can never change the original. Hard links need the bundle on the same volume as the packs: when a link fails
the script stops and reports, it never falls back to copying gigabytes.
Manifest: <out>/models/manifest.json with each model's sha256 (weights, plus every file), training date, base and eval
numbers, and no machine paths. An existing manifest keeps its active/shadow choices and any other models; only the
bundled models' entries are refreshed. Runtime state in the folder (data/, __pycache__/) and code files the source no
longer has are removed first, so the folder is exactly this code + models. --zip writes one zip of the whole folder (weights stored, text deflated); it needs about 1.4 GB free.
The models in the bundle are the release packs' files (ADDONS.md); the bundle is a deploy folder, not a release.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
LINK_MIN = 1 << 20  # files from 1 MB up are hard-linked; smaller ones copied

# (page_type, model_id, folder under <run>/models): the two field specialists in production since 24-25 Oct 2026, and
# the listing model of 12 Nov 2026 (a folder built by tools/package_listing.py; its model_card.json says kind "listing")
MODELS = [("ecommerce_product", "prod-v5", "prod-v5"), ("real_estate_listing", "re-elements", "re-elements"),
          ("listing_page", "listing-r1", "listing-r1")]
# where each model comes from, without machine paths (the add-on pack and the folder inside it, ADDONS.md)
ORIGIN = {"prod-v5": "scrape-ai add-on pack scrape-ai-ecom (packs-2026-10-28), run/models/prod-v5",
          "re-elements": "scrape-ai add-on pack scrape-ai-realestate (packs-2026-10-28), run/models/re-elements",
          "listing-r1": "scrape-ai listing research (scrape-ai/listing), round r1, packaged with tools/package_listing.py"}
# page types that have a slot in the manifest but no model yet: {page_type: note}. None today.
EMPTY_SLOTS = {}
# accuracy measured outside the checkpoint (docs/MODELS.md, reports/AI parsing competitors.md, 28 Oct 2026)
EVAL_NOTES = {
    "prod-v5": {"fields_right_new_sites_first_10_pages": 0.81, "fields_right_with_site_parser": 0.94,
                "sealed_set_25_unseen_shops_laya_alone": 0.795, "sealed_set_25_unseen_shops_both_readers": 0.895,
                "measured": "2026-10-28", "source": "scrape-ai docs/MODELS.md"},
    "re-elements": {"fields_right_new_sites_first_10_pages": 0.85, "fields_right_with_site_parser": 0.95,
                    "measured": "2026-10-28", "source": "scrape-ai docs/MODELS.md"},
}
CODE_SKIP_DIRS = {"__pycache__", "data", "models", ".pytest_cache"}
CODE_SKIP_FILES = {".env"}


def sha256_file(path, chunk=4 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def model_files(src):
    """Relative paths of the files a model folder ships (training checkpoints left out)."""
    out = []
    for root, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if not d.startswith("checkpoint"))
        for fn in sorted(files):
            out.append(os.path.relpath(os.path.join(root, fn), src).replace(os.sep, "/"))
    return out


def same_volume(a, b):
    a, b = os.path.abspath(a), os.path.abspath(b)
    return os.path.splitdrive(a)[0].lower() == os.path.splitdrive(b)[0].lower()


def clean_out(out, dry):
    """The hand-over folder holds no runtime state: data/ (SQLite, events, pid), __pycache__/, and no code file that
    the source no longer has (models/ is left alone). -> list of removed paths."""
    removed = []
    if not os.path.isdir(out):
        return removed
    keep = set()
    for root, dirs, files in os.walk(HERE):
        dirs[:] = [d for d in dirs if d not in CODE_SKIP_DIRS]
        for fn in files:
            keep.add(os.path.normcase(os.path.relpath(os.path.join(root, fn), HERE)))
    for root, dirs, files in os.walk(out, topdown=True):
        rel_root = os.path.relpath(root, out)
        if rel_root == "models" or rel_root.startswith("models" + os.sep):
            dirs[:] = []
            continue
        for d in list(dirs):
            if d in ("__pycache__", ".pytest_cache") or (rel_root == "." and d == "data"):
                removed.append(os.path.join(root, d))
                dirs.remove(d)
        for fn in files:
            rel = os.path.normcase(os.path.relpath(os.path.join(root, fn), out))
            if rel not in keep and fn not in CODE_SKIP_FILES:
                removed.append(os.path.join(root, fn))
    if not dry:
        for pth in removed:
            shutil.rmtree(pth) if os.path.isdir(pth) else os.remove(pth)
    return removed


def copy_code(out, dry):
    n = 0
    for root, dirs, files in os.walk(HERE):
        dirs[:] = [d for d in dirs if d not in CODE_SKIP_DIRS]
        rel = os.path.relpath(root, HERE)
        for fn in files:
            if fn in CODE_SKIP_FILES or fn.endswith((".pyc", ".pyo")):
                continue
            dst = os.path.join(out, rel, fn)
            n += 1
            if not dry:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(os.path.join(root, fn), dst)
    return n


def place_model(src, dst, force, dry):
    """Hard-link (>= 1 MB) or copy each file. -> {"linked", "copied", "bytes_linked", "bytes_copied"}. Raises on a link failure."""
    st = {"linked": 0, "copied": 0, "bytes_linked": 0, "bytes_copied": 0}
    for rel in model_files(src):
        s, d = os.path.join(src, rel), os.path.join(dst, rel)
        size = os.path.getsize(s)
        big = size >= LINK_MIN
        if os.path.exists(d):
            if big and os.path.samefile(s, d):
                st["linked"] += 1
                st["bytes_linked"] += size
                continue
            if not big and not force and sha256_file(s) == sha256_file(d):
                st["copied"] += 1
                st["bytes_copied"] += size
                continue
            if not force:
                raise SystemExit(f"STOP: {d} exists and differs from {s}; rerun with --force to replace it")
            if not dry:
                os.remove(d)
        if dry:
            st["linked" if big else "copied"] += 1
            st["bytes_linked" if big else "bytes_copied"] += size
            continue
        os.makedirs(os.path.dirname(d), exist_ok=True)
        if big:
            try:
                os.link(s, d)
            except OSError as e:
                raise SystemExit(f"STOP: hard link failed for {rel} ({e}). Not copying instead: the bundle must sit on "
                                 f"the same NTFS volume as {src}. Nothing else was changed for this file.")
            if not os.path.samefile(s, d):
                raise SystemExit(f"STOP: {d} is not a hard link of {s} after os.link")
            st["linked"] += 1
            st["bytes_linked"] += size
        else:
            shutil.copy2(s, d)
            st["copied"] += 1
            st["bytes_copied"] += size
    return st


def model_entry(model_id, folder, source):
    files = {rel: sha256_file(os.path.join(folder, rel)) for rel in model_files(folder)}
    weights = os.path.join(folder, "model.safetensors")
    cfg = {}
    try:
        with open(os.path.join(folder, "rl_agent_config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    ev = {}
    try:
        with open(os.path.join(folder, "report.json"), encoding="utf-8") as f:
            rep = json.load(f)
        a = rep.get("after") or {}
        ev["checkpoint_eval_questions"] = {k: a.get(k) for k in ("all", "pick", "verify", "questions")}
        ev["train_items"] = (rep.get("train") or {}).get("train_items")
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    ev.update(EVAL_NOTES.get(model_id, {}))
    card = {}
    try:
        with open(os.path.join(folder, "model_card.json"), encoding="utf-8") as f:
            card = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    if card.get("kind") == "listing":  # a listing model folder: its numbers and dates come from its model card
        ck = card.get("checkpoint") or {}
        return {"kind": "listing", "sha256": files.pop("model.safetensors"), "files": files,
                "trained": ck.get("trained"), "base": ck.get("base") or cfg.get("encoder"),
                "eval": {"sealed_test": card.get("sealed_test"), "dev": card.get("dev")}, "source": source,
                "size_mb": round(sum(os.path.getsize(os.path.join(folder, r)) for r in model_files(folder)) / 1e6)}
    return {"sha256": files.pop("model.safetensors"), "files": files,
            "trained": time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(weights))),
            "base": cfg.get("encoder"), "eval": ev, "source": source,
            "size_mb": round(sum(os.path.getsize(os.path.join(folder, r)) for r in model_files(folder)) / 1e6)}


def write_manifest(out, entries, dry):
    path = os.path.join(out, "models", "manifest.json")
    try:
        with open(path, encoding="utf-8") as f:
            man = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        man = {"schema": 1, "page_types": {}}
    pts = man.setdefault("page_types", {})
    for pt, mid, entry in entries:
        e = pts.setdefault(pt, {"active": None, "shadow": None, "shadow_sample": 0.0, "models": {}})
        e.setdefault("models", {})[mid] = entry
        if not e.get("active"):
            e["active"] = mid
            e.pop("note", None)  # the note of an empty slot ("not trained yet") no longer holds
    for pt, note in EMPTY_SLOTS.items():
        e = pts.setdefault(pt, {"active": None, "shadow": None, "shadow_sample": 0.0, "models": {}})
        if not e.get("models"):
            e["note"] = note
    man["schema"] = 1
    man["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    if not dry:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(man, f, indent=1)
        os.replace(tmp, path)
    return man


def make_zip(out, zpath):
    n = 0
    with zipfile.ZipFile(zpath, "w") as z:
        for root, dirs, files in os.walk(out):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", "data")]
            for fn in files:
                p = os.path.join(root, fn)
                arc = os.path.relpath(p, os.path.dirname(out)).replace(os.sep, "/")
                comp = zipfile.ZIP_STORED if fn.endswith(".safetensors") else zipfile.ZIP_DEFLATED
                z.write(p, arc, compress_type=comp)
                n += 1
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.environ.get("SCRAPE_AI_BUNDLE_OUT") or None,
                    required=not os.environ.get("SCRAPE_AI_BUNDLE_OUT"),
                    help="the hand-over folder (default: SCRAPE_AI_BUNDLE_OUT); on the packs folder's volume")
    ap.add_argument("--run", default=os.environ.get("SCRAPE_AI_RUN") or None, required=not os.environ.get("SCRAPE_AI_RUN"),
                    help="the packs folder holding models/prod-v5, models/re-elements and models/listing-r1 "
                         "(default: SCRAPE_AI_RUN)")
    ap.add_argument("--dry-run", action="store_true", help="list what would happen, write nothing")
    ap.add_argument("--force", action="store_true", help="replace bundle files that differ from the source")
    ap.add_argument("--zip", default="", help="also write the whole bundle as one zip here (needs ~1.4 GB free)")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    if same_volume(out, HERE) and os.path.commonpath([out, HERE]) == HERE:
        sys.exit("STOP: --out must be outside the code folder")
    for pt, mid, folder in MODELS:
        src = os.path.join(a.run, "models", folder)
        if not os.path.exists(os.path.join(src, "model.safetensors")):
            sys.exit(f"STOP: {src} has no model.safetensors (install the add-on pack first, ADDONS.md; the listing "
                     "model folder is built by tools/package_listing.py)")
        if not same_volume(src, out):
            sys.exit(f"STOP: {out} is not on the same volume as {src}: hard links cannot cross volumes, and this script "
                     "does not copy model weights. Pick an --out on that volume.")
    t0 = time.time()
    gone = clean_out(out, a.dry_run)
    if gone:
        print(f"removed {len(gone)} runtime or stale paths from {out}: "
              + ", ".join(os.path.relpath(x, out) for x in gone[:8]) + (" ..." if len(gone) > 8 else ""))
    n_code = copy_code(out, a.dry_run)
    print(f"code: {n_code} files -> {out}{' (dry run)' if a.dry_run else ''}")
    entries = []
    for pt, mid, folder in MODELS:
        src = os.path.join(a.run, "models", folder)
        dst = os.path.join(out, "models", pt, mid)
        st = place_model(src, dst, a.force, a.dry_run)
        print(f"{pt}/{mid}: {st['linked']} hard links ({st['bytes_linked'] / 1e6:.0f} MB, no new disk), "
              f"{st['copied']} copies ({st['bytes_copied'] / 1e3:.0f} KB)")
        entries.append((pt, mid, model_entry(mid, dst if not a.dry_run else src, ORIGIN.get(mid, f"models/{folder}"))))
    for pt in EMPTY_SLOTS:
        if not a.dry_run:
            os.makedirs(os.path.join(out, "models", pt), exist_ok=True)
    man = write_manifest(out, entries, a.dry_run)
    for pt, e in man["page_types"].items():
        print(f"manifest {pt}: active={e.get('active')} models={sorted(e.get('models') or {})}"
              + (f" sha256={e['models'][e['active']]['sha256'][:16]}" if e.get("active") else ""))
    if a.zip:
        if a.dry_run:
            print(f"zip: would write {a.zip}")
        else:
            print(f"zip: {make_zip(out, a.zip)} files -> {a.zip}")
    print(f"done in {time.time() - t0:.1f} s")


if __name__ == "__main__":
    main()
