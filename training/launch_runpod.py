"""Step 3: train the round on a rented GPU through the existing RunPod tooling, under a hard spend cap.

  python training/launch_runpod.py --round <round> --page-type ecommerce_product --model-id prod-v5-2027q1 \
      --base <run>/models/prod-v5 --max-usd 10 --dry-run          (<run>: the SCRAPE_AI_RUN folder)

What it does (every step printed first; --dry-run stops after the plan):
  1 validates rows/train.jsonl and rows/dev.jsonl with laya.train.dry_run (the trainer's own reader and tokenizer,
    no weights loaded; the base's tokenizer is copied to a temp folder so the live model folder is never touched)
  2 estimates GPU hours from the measured v5 rate (110,514 questions x 3 epochs in 1 h 50 on one RTX 4090 = 50 per s)
    plus a fixed overhead, and REFUSES when the estimate is above --max-usd
  3 launches through runpod/pod.mjs (or vpod.mjs): the pod is booked for at most --max-usd / price hours and deletes
    itself at that time even if this PC is off; pod.mjs also refuses when its own ledger budget would be passed
  4 pushes the code, the rows and (continue mode) the base checkpoint, runs setup.sh, trains each seed with
    training/finetune_seed.py (runpod/finetune_laya.py unchanged + a seed), pulls the checkpoints, takes the pod down

Base: "continue" from the live checkpoint (default for a quarterly refresh) or "multilingual" (untuned Laya, for a
new page type or when the candidate generator changed so old and new rows no longer match).
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

V5_RATE = 110514 * 3 / (110 * 60)   # questions x epochs per second, prod-v5 on one RTX 4090 (measured, spec 5.8)
OVERHEAD_H = 0.75                    # boot, setup.sh, pushes, pulls of 0.64 GB checkpoints (estimate)
PRICE_4090 = 0.89                    # $/h paid for the 4090s of 24 Oct 2026 (runpod/ledger.json)
SMALL_FILES = ("rl_agent_config.json", "questions.json")


def validate_rows(path, base_dir):
    """laya.train.dry_run on a temp copy of the base's tokenizer and config (no weights read, nothing written)."""
    from laya.train import dry_run, TrainConfig
    tmp = tempfile.mkdtemp(prefix="laya-tok-")
    try:
        for f in SMALL_FILES:
            if os.path.exists(os.path.join(base_dir, f)):
                shutil.copy(os.path.join(base_dir, f), tmp)
        for d in ("tokenizer", "encoder"):
            shutil.copytree(os.path.join(base_dir, d), os.path.join(tmp, d))
        return dry_run(path, tmp, TrainConfig(epochs=3, loss="soft-ce", shuffle_options=("choice",)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ledger_left(pod_cli):
    p = os.path.join(lib.REPO, "runpod", "ledger.json")
    if not os.path.exists(p):
        return None
    led = json.load(open(p, encoding="utf-8"))
    spent = sum(x["pricePerHr"] * (x.get("hoursRun") or x["plannedHours"]) for x in led.get("pods", []))
    return {"budget": led.get("budget"), "committed": round(spent, 2), "left": round(led.get("budget", 0) - spent, 2)}


def live_price(pod_cli, gpu):
    r = subprocess.run(["node", pod_cli, "gpus"], capture_output=True, text=True, timeout=60)
    names = {"4090": "RTX 4090", "5090": "RTX 5090", "a40": "A40", "a6000": "A6000", "l4": "NVIDIA L4", "h100": "H100"}
    for line in r.stdout.splitlines():
        if names.get(gpu, gpu) in line and "community $" in line:
            try:
                return float(line.split("community $")[1].split("/h")[0])
            except ValueError:
                pass
    return None


def stage_base(src, dst):
    """The base model without checkpoint_latest/ (a second 0.64 GB copy): hard links on the same drive, else copies."""
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d != "checkpoint_latest"]
        rel = os.path.relpath(root, src)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in files:
            s, d = os.path.join(root, f), os.path.join(dst, rel, f)
            if not os.path.exists(d):
                try:
                    os.link(s, d)
                except OSError:
                    shutil.copy2(s, d)


def run(cmd, dry):
    print("  $ " + " ".join(cmd))
    if dry:
        return 0
    return subprocess.run(cmd, cwd=lib.REPO).returncode


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--round", required=True, help="round folder with rows/ (build_dataset.py)")
    ap.add_argument("--page-type", required=True, choices=lib.PAGE_TYPES)
    ap.add_argument("--model-id", required=True, help="name of the new model, e.g. prod-v5-2027q1")
    ap.add_argument("--base", required=True, help="the live model's folder (continue) or 'multilingual' (from scratch)")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--encoder-lr", type=float, default=None, help="continue mode default 1.25e-5 (half of Laya's)")
    ap.add_argument("--head-lr", type=float, default=None, help="continue mode default 5e-5 (half of Laya's)")
    ap.add_argument("--gpu", default="4090")
    ap.add_argument("--price", type=float, default=None, help="$/h; default: live RunPod price (dry run: 0.89, Oct 2026)")
    ap.add_argument("--max-usd", type=float, default=10.0, help="hard cap for this round's GPU")
    ap.add_argument("--pod-cli", default=os.path.join("runpod", "pod.mjs"),
                    help="runpod/pod.mjs (key: RUNPOD_API_KEY, environment or .env) or runpod/vpod.mjs (RUNPOD_KEY_FILE)")
    ap.add_argument("--pod-name", default="")
    ap.add_argument("--skip-validate", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="validate, estimate and print the plan; launch nothing")
    a = ap.parse_args()
    rows = os.path.join(a.round, "rows")
    train, dev = os.path.join(rows, "train.jsonl"), os.path.join(rows, "dev.jsonl")
    if not os.path.exists(train):
        sys.exit(f"STOP: {train} not found. Build the rows first: python training/build_dataset.py --export "
                 f"{os.path.join(a.round, 'export')} --page-type {a.page_type} --out {a.round} --origin internal "
                 "(it spends nothing; its --dry-run writes no rows, so this step needs a real run of it)")
    if not os.path.exists(dev):
        dev = os.path.join(rows, "test.jsonl")
        print("note: no rows/dev.jsonl, finetune_laya.py's before/after line uses rows/test.jsonl")
    continue_mode = a.base != "multilingual"
    if continue_mode and not os.path.exists(os.path.join(a.base, "rl_agent_config.json")):
        sys.exit(f"base {a.base} is not a Laya model folder")
    enc_lr = a.encoder_lr if a.encoder_lr is not None else (1.25e-5 if continue_mode else None)
    head_lr = a.head_lr if a.head_lr is not None else (5e-5 if continue_mode else None)

    # 1 rows
    print("== 1 rows (laya.train.dry_run: the trainer's own reader, no weights)")
    tok_base = a.base if continue_mode else None
    if tok_base and not a.skip_validate:
        tr = validate_rows(train, tok_base)
        dv = validate_rows(dev, tok_base)
        items = tr["valid_items"]
        if tr["skipped"] or not items:
            print(f"STOP: rows rejected by the trainer: {tr['skipped']}"); sys.exit(1)
    else:
        items = sum(len(json.loads(l)["expected"]) for l in open(train, encoding="utf-8"))
        print(f"  {items} questions counted (multilingual base: tokenizer check runs on the pod)")

    # 2 estimate and cap
    if a.price:
        price, price_from = a.price, "given"
    elif a.dry_run:
        price, price_from = PRICE_4090, "assumed: the 4090 price paid on 24 Oct 2026"
    else:
        price, price_from = live_price(a.pod_cli, a.gpu), "live RunPod price"
        if not price:
            sys.exit(f"no live price for {a.gpu}: pass --price")
    rate = V5_RATE  # only the 4090 rate is measured; other GPUs are assumed equal (estimate)
    train_h = items * a.epochs * a.seeds / rate / 3600
    est_h = train_h + OVERHEAD_H
    est_usd = est_h * price
    cap_h = round(a.max_usd / price, 2)
    led = ledger_left(a.pod_cli)
    print("== 2 estimate")
    print(f"  questions {items} x epochs {a.epochs} x seeds {a.seeds} at {rate:.1f}/s (measured, 4090) = {train_h * 60:.1f} min "
          f"+ overhead {OVERHEAD_H} h (estimate) = {est_h:.2f} h x ${price}/h ({price_from}) = ${est_usd:.2f}")
    print(f"  cap ${a.max_usd} -> pod booked for at most {cap_h} h, then it deletes itself")
    if led:
        print(f"  RunPod ledger (runpod/ledger.json): budget ${led['budget']}, committed ${led['committed']}, left ${led['left']}")
    if est_usd > a.max_usd:
        print(f"REFUSED: estimate ${est_usd:.2f} is above the cap ${a.max_usd}"); sys.exit(3)
    hours = min(cap_h, max(1.0, math.ceil(est_h * 1.5 * 4) / 4))

    # 3 the on-pod script
    pod = a.pod_name or ("tr-" + a.model_id)[:24]
    base_remote = f"/workspace/{os.path.basename(os.path.normpath(a.base))}" if continue_mode else "multilingual"
    lr = (f" --encoder-lr {enc_lr}" if enc_lr else "") + (f" --head-lr {head_lr}" if head_lr else "")
    script = ["#!/usr/bin/env bash", f"# {a.model_id}: {a.seeds} seeds, base {a.base} (generated by training/launch_runpod.py)",
              "set -o pipefail", "cd /workspace/scrape-ai && . ../venv-laya/bin/activate", "mkdir -p /workspace/ckpt /workspace/logs"]
    for s in range(1, a.seeds + 1):
        script += [f"python -u training/finetune_seed.py --seed {s} -- --train /workspace/pod/rows/train.jsonl "
                   f"--test /workspace/pod/rows/{os.path.basename(dev)} --base {base_remote} --out /workspace/ckpt/{a.model_id}-s{s} "
                   f"--epochs {a.epochs}{lr} > /workspace/logs/train-s{s}.log 2>&1 || {{ echo SEED-{s}-FAILED; exit 1; }}",
                   f"echo seed {s}: $(grep -E '^(before|after)' /workspace/logs/train-s{s}.log | tr '\\n' ' ')"]
    script += ["echo ROUND-TRAIN-OK"]
    print("== 3 on-pod script (pod/train.sh)")
    print("\n".join("  | " + x for x in script))

    # 4 the plan
    print(f"== 4 plan ({'DRY RUN, nothing launched' if a.dry_run else 'running'})")
    stage = os.path.join(a.round, "pod")
    base_stage = os.path.join(a.round, "pod_base", os.path.basename(os.path.normpath(a.base))) if continue_mode else None
    if not a.dry_run:
        if continue_mode:
            stage_base(a.base, base_stage)
        os.makedirs(os.path.join(stage, "rows"), exist_ok=True)
        for f in ("train.jsonl", os.path.basename(dev)):
            shutil.copy(os.path.join(rows, f), os.path.join(stage, "rows", f))
        open(os.path.join(stage, "train.sh"), "w", encoding="utf-8", newline="\n").write("\n".join(script) + "\n")
        lib.write_json(os.path.join(a.round, "spend.json"), {"model_id": a.model_id, "pod": pod, "gpu": a.gpu, "price": price,
                                                            "cap_usd": a.max_usd, "booked_hours": hours, "estimate_usd": round(est_usd, 2),
                                                            "started": time.strftime("%Y-%m-%d %H:%M")})
    node = ["node", a.pod_cli]
    steps = [node + ["up", pod, "--gpu", a.gpu, "--hours", str(hours)],
             node + ["push", pod, lib.REPO],
             node + ["push", pod, stage]]
    if continue_mode:
        steps.append(node + ["push", pod, base_stage])  # weights + configs only, no checkpoint_latest/
    steps += [node + ["run", pod, "bash /workspace/scrape-ai/runpod/setup.sh laya"],
              node + ["run", pod, "mkdir -p /workspace/logs && nohup bash /workspace/pod/train.sh > /workspace/logs/round.log 2>&1 &"]]
    for cmd in steps:
        if run(cmd, a.dry_run) != 0:
            print("STOP: step failed; taking the pod down")
            run(node + ["down", pod], a.dry_run)
            sys.exit(1)
    print(f"  (every 5 min) $ node {a.pod_cli} run {pod} \"tail -2 /workspace/logs/round.log\"  until ROUND-TRAIN-OK or FAILED")
    if not a.dry_run:
        deadline = time.time() + hours * 3600
        while time.time() < deadline:
            time.sleep(300)
            r = subprocess.run(node + ["run", pod, "tail -3 /workspace/logs/round.log"], cwd=lib.REPO, capture_output=True, text=True)
            print(time.strftime("%H:%M"), " | ".join((r.stdout or "").strip().splitlines())[-300:], flush=True)
            if "ROUND-TRAIN-OK" in (r.stdout or "") or "FAILED" in (r.stdout or ""):
                break
    for cmd in [node + ["pull", pod, "/workspace/ckpt", os.path.join(a.round, "ckpt")],
                node + ["pull", pod, "/workspace/logs", os.path.join(a.round, "pod_logs")],
                node + ["down", pod]]:
        run(cmd, a.dry_run)
    print("next: python training/eval_gate.py --page-type", a.page_type, "--round", a.round,
          "--cand-model", os.path.join(a.round, "ckpt", f"{a.model_id}-s<best seed>"), "--live-name <live id>")
    print("DRY-RUN-OK" if a.dry_run else "LAUNCH-OK")


if __name__ == "__main__":
    main()
