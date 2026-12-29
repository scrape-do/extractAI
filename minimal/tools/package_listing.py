"""Build a listing model folder (models/listing_page/<name>/) from a trained Laya-listing model.

  python tools/package_listing.py --ckpt <checkpoint dir> --fnet <round>.fnet.pt --sel <round>.sel.json \
      --gate <round>.gate.json --ranker <ranker json> --name listing-r2 --out <folder>
      [--scorecard <fam_scorecard.json>] [--card <round>.json] [--sealed <json>] [--smoke <dir>] [--force] [--dry-run]

The model folder is <out>/<name>/ (or <out> itself when its last part is <name>). What goes in:
  model.safetensors, rl_agent_config.json, encoder/, tokenizer/   from --ckpt (training checkpoints checkpoint_*/ left out).
                        Files of 1 MB and more are hard links when --ckpt is on the same drive, else copies.
  fnet.safetensors      the measurements net of --fnet (its "all" net; the per-fold nets are for training only),
                        rewritten as safetensors so that the folder holds no pickle
  ranker.json           --ranker: the rules engine's scorecard (research: models/ranker2.json, what run.py P2-D2-R loads)
  scorecard.json        --scorecard: the scorecard whose view goes into Laya's input (research: models/fam_scorecard.json;
                        default: fam_scorecard.json next to --ranker)
  decode.json           the decode settings of --sel (key "P") and the round's input format (adrule_front, from --card)
  gate.json             the confidence gate of --gate (checks, cut, confidence per count, dev operating points)
  smoke.html, smoke.json   the made-up listing page every load must parse (default: smoke/listing_page.* of this folder)
  model_card.json       training data, dates, dev numbers (marked: the settings were chosen on those pages), the
                        sealed-test numbers (--sealed, else null) and the sha256 of every other file
--card is the round's model card of the training run (<round>.json: training pages, best epoch, arguments); default:
next to --sel. The last line printed is the model folder. Nothing outside <out> is changed; --ckpt is only read.
After this: add the folder to models/manifest.json (minimal/README.md, or training/package_model.py) and POST /v1/admin/reload.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LINK_MIN = 1 << 20
GATE_KEEP = ("kind", "name", "checks", "cut", "cut_sure", "conf", "target", "target_reached", "hidden_reading", "pages", "base",
             "by_votes", "loo")


def sha256_file(path, chunk=4 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def jload(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def jdump(obj, path):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")


def ckpt_files(src):
    out = []
    for root, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if not d.startswith("checkpoint"))
        for fn in sorted(files):
            out.append(os.path.relpath(os.path.join(root, fn), src).replace(os.sep, "/"))
    return out


def place(src, dst):
    """Hard link (>= 1 MB, same drive) or copy. -> "linked" | "copied"."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        os.remove(dst)
    if os.path.getsize(src) >= LINK_MIN:
        try:
            os.link(src, dst)
            return "linked"
        except OSError:
            pass
    shutil.copy2(src, dst)
    return "copied"


def fnet_to_safetensors(src, dst):
    """<round>.fnet.pt ({"folds": [...], "all": {"state", "mu", "sd"}}) -> the "all" net as safetensors."""
    import torch
    from safetensors.torch import save_file
    d = torch.load(src, map_location="cpu", weights_only=True)  # tensors and plain containers only: no code runs
    a = d["all"]
    t = {k: v.detach().float().contiguous() for k, v in a["state"].items()}
    t["mu"], t["sd"] = a["mu"].detach().float().contiguous(), a["sd"].detach().float().contiguous()
    save_file(t, dst)
    return {k: list(v.shape) for k, v in t.items()}


def pages(a, n):
    return None if a is None else round(a * n)


def dev_block(sel, gate):
    """Dev numbers from the selection file (settings were chosen on these pages, so they flatter the model)."""
    n = (sel.get("dev") or {}).get("pages") or gate.get("pages")

    def row(x):
        if not x:
            return None
        return {"pages_fully_right": pages(x.get("exact_typed"), n), "fully_right": x.get("exact_typed"),
                "first_and_last_right": x.get("boundary"), "entries_f1": x.get("f1"), "type_accuracy": x.get("type_acc"),
                "ads_precision": x.get("ads_p"), "ads_recall": x.get("ads_r")}

    def point(p):
        if not p:
            return None
        return {"pages": p.get("answered"), "share_of_pages": p.get("coverage"), "fully_right": p.get("precision"),
                "first_and_last_right": p.get("fl_precision")}
    pts = gate.get("points") or {}
    return {"pages": n, "caveat": "the decode settings and the gate were chosen on these pages: read these numbers next to the "
                                  "sealed test, never alone",
            "rules": row(sel.get("ship")), "laya_own_decisions": row(sel.get("own")), "rules+laya": row(sel.get("dev")),
            "confidence": {"sure": point(pts.get("sure")), "sure_or_likely": point(pts.get("likely"))}}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ckpt", required=True, help="the trained checkpoint folder (model.safetensors, tokenizer/, encoder/)")
    ap.add_argument("--fnet", required=True, help="<round>.fnet.pt: the measurements nets of the round")
    ap.add_argument("--sel", required=True, help="<round>.sel.json: the decode settings chosen on dev (key P)")
    ap.add_argument("--gate", required=True, help="<round>.gate.json: the confidence gate")
    ap.add_argument("--ranker", required=True, help="the rules engine's scorecard (ranker2.json)")
    ap.add_argument("--name", required=True, help="the model id, e.g. listing-r2")
    ap.add_argument("--out", required=True, help="where the model folder goes: <out>/<name>/")
    ap.add_argument("--scorecard", default="", help="the scorecard in Laya's input (default: fam_scorecard.json next to --ranker)")
    ap.add_argument("--card", default="", help="the round's training card <round>.json (default: next to --sel)")
    ap.add_argument("--sealed", default="", help="a JSON file with the sealed-test numbers for the model card")
    ap.add_argument("--smoke", default=os.path.join(HERE, "smoke"), help="folder holding listing_page.html and listing_page.json")
    ap.add_argument("--force", action="store_true", help="replace an existing model folder")
    ap.add_argument("--dry-run", action="store_true", help="check the inputs and print the plan; write nothing")
    a = ap.parse_args()

    out = os.path.abspath(a.out)
    dst = out if os.path.basename(out.rstrip("\\/")) == a.name else os.path.join(out, a.name)
    sel, gate = jload(a.sel), jload(a.gate)
    rnd = sel.get("name") or gate.get("name")
    scorecard = a.scorecard or os.path.join(os.path.dirname(os.path.abspath(a.ranker)), "fam_scorecard.json")
    card_p = a.card or os.path.join(os.path.dirname(os.path.abspath(a.sel)), f"{rnd}.json")
    need = {"--ckpt model.safetensors": os.path.join(a.ckpt, "model.safetensors"), "--fnet": a.fnet, "--ranker": a.ranker,
            "--scorecard": scorecard, "--smoke listing_page.html": os.path.join(a.smoke, "listing_page.html"),
            "--smoke listing_page.json": os.path.join(a.smoke, "listing_page.json")}
    missing = [f"{k} ({v})" for k, v in need.items() if not os.path.exists(v)]
    if missing:
        sys.exit("STOP: missing input: " + "; ".join(missing))
    if "P" not in sel:
        sys.exit("STOP: --sel has no key P (the decode settings)")
    if not all(k in gate for k in ("checks", "cut", "cut_sure", "conf")):
        sys.exit("STOP: --gate is not a gate file (checks, cut, cut_sure, conf)")
    if gate.get("name") and sel.get("name") and gate["name"] != sel["name"]:
        sys.exit(f"STOP: --sel is of round {sel['name']} and --gate of round {gate['name']}")
    card = jload(card_p) if os.path.exists(card_p) else {}
    args = card.get("args") or {}
    if not card:
        print(f"note: no training card at {card_p}: adrule_front is taken as false and the model card has no training numbers")
    if os.path.exists(dst) and not a.force:
        sys.exit(f"STOP: {dst} exists (a model id is not reused; --force replaces it)")
    files = ckpt_files(a.ckpt)
    print(f"model folder: {dst}\ncheckpoint: {len(files)} files from {a.ckpt}; round {rnd}; adrule_front {bool(args.get('adrule_front'))}")
    if a.dry_run:
        print("dry run: nothing written")
        print(dst)
        return

    if os.path.exists(dst):
        shutil.rmtree(dst)
    os.makedirs(dst)
    st = {"linked": 0, "copied": 0}
    for rel in files:
        st[place(os.path.join(a.ckpt, rel), os.path.join(dst, rel))] += 1
    # the tokenizer config in the form laya loads it, so that loading never rewrites a file of the folder (and its sha256).
    # In a child process with UTF-8 mode: laya opens the file with the platform's default encoding
    import subprocess
    r = subprocess.run([sys.executable, "-X", "utf8", "-W", "error", "-c",
                        "import sys; from laya.agent import _fix_tokenizer_config as f; f(sys.argv[1])", dst],
                       capture_output=True, text=True)
    if r.returncode:
        print("note: tokenizer config not normalised: " + (r.stderr or "").strip().splitlines()[-1][:200])
    shapes = fnet_to_safetensors(a.fnet, os.path.join(dst, "fnet.safetensors"))
    shutil.copy2(a.ranker, os.path.join(dst, "ranker.json"))
    shutil.copy2(scorecard, os.path.join(dst, "scorecard.json"))
    jdump({"P": sel["P"], "mode": sel.get("chosen"), "adrule_front": bool(args.get("adrule_front")), "round": rnd,
           "max_len": 1536, "source": os.path.basename(a.sel)}, os.path.join(dst, "decode.json"))
    g = {k: gate[k] for k in GATE_KEEP if k in gate}
    g["points"] = {k: {x: y for x, y in v.items() if x != "wrong"} for k, v in (gate.get("points") or {}).items()}
    jdump(g, os.path.join(dst, "gate.json"))
    shutil.copy2(os.path.join(a.smoke, "listing_page.html"), os.path.join(dst, "smoke.html"))
    smoke = jload(os.path.join(a.smoke, "listing_page.json"))
    smoke["html_file"] = "smoke.html"
    jdump(smoke, os.path.join(dst, "smoke.json"))

    weights = os.path.join(dst, "model.safetensors")
    cfg = jload(os.path.join(dst, "rl_agent_config.json")) if os.path.exists(os.path.join(dst, "rl_agent_config.json")) else {}
    hashes = {rel: sha256_file(os.path.join(dst, rel)) for rel in ckpt_files(dst) if rel != "model_card.json"}
    mc = {
        "model_id": a.name, "page_type": "listing_page", "kind": "listing", "packaged": time.strftime("%Y-%m-%d %H:%M"),
        "what": "Laya-listing: Laya fine-tuned to read a listing page with the rule system's answer in its input and to decide "
                "per card: an entry or not, an ad or not, the first and the last entry. Served as 'rules+laya' (the rules' "
                "list, changed only where Laya is sure; Laya's types) next to the rule system alone ('rules').",
        "checkpoint": {"round": rnd, "sha256": hashes.get("model.safetensors"), "base": cfg.get("encoder"),
                       "started_from": args.get("init") or args.get("base"), "best_epoch": card.get("best_epoch"),
                       "max_len": cfg.get("max_len"), "trained": time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(weights)))},
        "training": {"exact_pages": card.get("train_pages"), "sites": card.get("train_brands"), "weak_pages": card.get("weak_pages"),
                     "weak_pages_with_card_labels": card.get("weak_card_pages"), "sets": args.get("sets"), "epochs": args.get("epochs"),
                     "rule_views_hidden_share": args.get("hide_views"), "seed": args.get("seed"),
                     "labels": "exact pages: gold of the first eval set, per-site parser outputs on learning pages and "
                               "spec-expansion pages (labels from AI-written parsers); weak "
                               "pages: the sites' own data. Phones and e-mails masked, contact blocks left out."},
        "decode": sel["P"], "decode_mode": sel.get("chosen"),
        "gate": {"checks": gate["checks"], "cut": gate["cut"], "sure": gate["cut_sure"], "confidence_by_count": gate["conf"]},
        "dev": dev_block(sel, gate),
        "sealed_test": jload(a.sealed) if a.sealed else None,
        "weak_spots": ["news front pages", "search engine result pages", "some job boards",
                       "ads without a label inside the card: most ads are still missed (ads_recall of the sealed test)"],
        "measurements_net": {"file": "fnet.safetensors", "tensors": shapes},
        "files": hashes,
    }
    jdump(mc, os.path.join(dst, "model_card.json"))
    size = sum(os.path.getsize(os.path.join(dst, r)) for r in ckpt_files(dst))
    print(f"files: {st['linked']} hard-linked, {st['copied']} copied from the checkpoint; {len(hashes) + 1} files, {size / 1e6:.0f} MB")
    print(f"sha256 model.safetensors {hashes.get('model.safetensors')}")
    print(dst)


if __name__ == "__main__":
    main()
