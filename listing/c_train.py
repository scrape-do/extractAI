"""Approach C training: Laya choice rows from the weak labels, a domain-disjoint dev split, a local fine-tune.

  python listing/c_train.py rows                 ->  OUT/rows/c_train.jsonl, c_dev.jsonl (+ stats)
  python listing/c_train.py train [--base r5b]   ->  OUT/models/c-laya (one checkpoint; delete after the eval run)
  python listing/c_train.py dev --ckpt <dir>     ->  dev accuracy of main-list and field choices

Labels come only from page markup, embedded JSON and the sites' own data endpoints (train_labels.py).
"""
import argparse
import hashlib
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import approach_c as AC  # noqa: E402
from rank import same_item  # noqa: E402

ROWS = os.path.join(C.OUT, os.environ.get("C_ROWS", "rows"))
LAB = os.path.join(C.OUT, os.environ.get("C_LABELS", "labels"))


def is_dev(url):
    # sha256: the task corpora were already split by md5 buckets, so md5 here would not be uniform
    return int(hashlib.sha256(C.reg_domain(url).encode()).hexdigest()[:12], 16) % 7 == 0


def rows(a):
    os.makedirs(ROWS, exist_ok=True)
    st = Counter()
    with open(os.path.join(ROWS, "c_train.jsonl"), "w", encoding="utf-8") as ft, \
            open(os.path.join(ROWS, "c_dev.jsonl"), "w", encoding="utf-8") as fd:
        for f in sorted(os.listdir(LAB)):
            if not f.endswith(".json") or f.startswith("_"):
                continue
            lab = C.jload(os.path.join(LAB, f))
            raw, meta = C.load_page(lab["pid"], lab.get("sub") or "train_pages")
            doc = C.parse_doc(raw)
            lm = C.by_lid(doc)
            try:
                rs, iou = AC.make_rows(doc, lab["url"], lab.get("entity", "product"), lab, lambda x, y: same_item(lm, x, y))
            except Exception as e:  # noqa
                st["error"] += 1
                continue
            out = fd if is_dev(lab["url"]) else ft
            for r in rs:
                out.write(json.dumps(r, ensure_ascii=False) + "\n")
                st[("dev_" if out is fd else "train_") + r["_kind"]] += 1
                if r["_kind"] == "main":
                    st[("dev_" if out is fd else "train_") + ("main_none" if r["expected"]["main"] == "none" else "main_pos")] += 1
    C.jdump(dict(st), os.path.join(ROWS, "c_stats.json"))
    print(dict(st))


def train(a):
    import guard
    from laya.train import finetune, TrainConfig
    guard.wait_ok(gpu=True, label="C train")
    base = {"r5b": os.path.join(C.RUN_ROOT, "laya-ml-r5b"), "prod-v5": os.path.join(C.RUN_ROOT, "models", "prod-v5")}.get(a.base, a.base)
    out = os.path.join(C.OUT, "models", "c-laya")
    cfg = TrainConfig(epochs=a.epochs, loss="soft-ce", shuffle_options=("choice",), micro_batch=a.micro_batch,
                      grad_accum=a.grad_accum, gradient_checkpointing=True, calib_frac=0.0)
    summary = finetune(os.path.join(ROWS, "c_train.jsonl"), base, out, cfg, device="cuda")
    C.jdump(summary if isinstance(summary, dict) else {"summary": str(summary)}, os.path.join(C.OUT, "models", "c-laya-train.json"))
    print("saved", out)


class _Stop(Exception):
    pass


def curve(a):
    """Longer C run with a dev curve: Laya's own training loop, dev choice accuracy after every epoch (main-list and
    field-slot questions apart), the best epoch's weights kept in RAM and saved once at the end (one checkpoint on disk),
    early stop after `patience` epochs without a gain."""
    import torch
    import guard
    import laya.train as LT
    guard.wait_ok(gpu=True, label="C curve")
    base = {"r5b": os.path.join(C.RUN_ROOT, "laya-ml-r5b")}.get(a.base, a.base)
    model, tok, cfg = LT.load_checkpoint(base)
    dev = LT.resolve_device("cuda")
    # Windows backs GPU allocations with commit charge: cap the allocator, and freeze the 197M-parameter token
    # embedding matrix (as B does) so the optimizer state stays small (added after the 05:27 freeze, disclosed)
    torch.cuda.set_per_process_memory_fraction(a.vram_frac)
    for n, prm in model.named_parameters():
        if "tok_embeddings" in n:
            prm.requires_grad_(False)
    model.to(dev)
    max_len, head_max_len = cfg.get("max_len", 512), cfg.get("head_max_len", 192)
    config = LT.TrainConfig(epochs=a.epochs, loss="soft-ce", shuffle_options=("choice",), micro_batch=a.micro_batch,
                            grad_accum=a.grad_accum, gradient_checkpointing=True, calib_frac=0.0)
    items, skipped = LT.items_from_rows(tok, LT.read_data(os.path.join(ROWS, "c_train.jsonl")), max_len, head_max_len)
    dsets = {}
    for kind in ("main", "fields"):
        fp = os.path.join(ROWS, f"c_dev_{kind}.jsonl")
        with open(fp, "w", encoding="utf-8") as f:
            for line in open(os.path.join(ROWS, "c_dev.jsonl"), encoding="utf-8"):
                if json.loads(line)["_kind"] == kind:
                    f.write(line)
        dsets[kind], _ = LT.items_from_rows(tok, LT.read_data(fp), max_len, head_max_len)
    print(f"C curve: train items {len(items)}, dev main {len(dsets['main'])}, dev fields {len(dsets['fields'])}", flush=True)
    hist, best = [], {"score": -1.0, "state": None, "epoch": 0}

    def acc(its):
        recs = LT.calibration_records(model, tok, its, dev, max_len, head_max_len)
        import numpy as np
        return sum(int(np.argmax(lg) == np.argmax(np.asarray(t))) for _, lg, t, _ in recs) / max(1, len(recs))

    def on_end(ep, loss):
        am, af = acc(dsets["main"]), acc(dsets["fields"])
        score = 0.5 * am + 0.5 * af
        hist.append({"epoch": ep + 1, "train_loss": round(loss, 4), "dev_main_acc": round(am, 4), "dev_field_acc": round(af, 4)})
        C.jdump(hist, os.path.join(C.OUT, "scores", "c_curve.json"))
        print("dev", hist[-1], flush=True)
        model.train()
        if score > best["score"]:
            best.update(score=score, epoch=ep + 1,
                        state={k: v.detach().to("cpu", torch.bfloat16).clone() for k, v in model.state_dict().items()})
        elif ep + 1 - best["epoch"] >= a.patience:
            raise _Stop()
        if os.path.exists(guard.PAUSE):
            raise _Stop()

    try:
        LT.train_model(model, tok, items, config, dev, max_len, head_max_len, on_epoch_end=on_end)
    except _Stop:
        print("early stop", flush=True)
    model.load_state_dict({k: v.float() for k, v in best["state"].items()})
    out = os.path.join(C.OUT, "models", "c-laya")
    LT.save_checkpoint(model, tok, dict(cfg, max_len=max_len, head_max_len=head_max_len, fine_tuned=True), out)
    print("saved best epoch", best["epoch"], "to", out, flush=True)


def dev(a):
    import laya
    ag = laya.load(a.ckpt, device="cuda")
    per = Counter()
    for line in open(os.path.join(ROWS, "c_dev.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        ans = ag.predict(r["state"], r["questions"]).get("answers", {})
        for q, exp in r["expected"].items():
            k = "main" if q == "main" else "field"
            per[k + "_n"] += 1
            per[k + "_ok"] += int(ans.get(q, {}).get("choice") == exp)
    res = {k.replace("_ok", "_acc"): round(per[k] / max(1, per[k.replace("_ok", "_n")]), 4) for k in per if k.endswith("_ok")}
    res.update({k: v for k, v in per.items() if k.endswith("_n")})
    print(res)
    C.jdump(res, os.path.join(C.OUT, "scores", "c_dev_" + os.path.basename(a.ckpt.rstrip("/\\")) + ".json"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--base", default="r5b")
    ap.add_argument("--ckpt")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--micro-batch", type=int, default=4)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--patience", type=int, default=2)
    ap.add_argument("--vram-frac", type=float, default=0.45)
    a = ap.parse_args()
    {"rows": rows, "train": train, "dev": dev, "curve": curve}[a.cmd](a)
