"""Fine-tune Laya on the generated rows, then report test-split accuracy before/after.
  python runpod/finetune_laya.py --train data/train/train.jsonl --test data/train/test.jsonl --base english|multilingual --out ckpt/laya-ft
"""
import argparse, json, os, sys
from huggingface_hub import snapshot_download
from laya.train import finetune, TrainConfig
import laya

ap = argparse.ArgumentParser()
ap.add_argument("--train", required=True); ap.add_argument("--test", required=True)
ap.add_argument("--base", default="multilingual"); ap.add_argument("--out", default="ckpt/laya-ft")
ap.add_argument("--epochs", type=int, default=3); ap.add_argument("--loss", default="soft-ce")
ap.add_argument("--micro-batch", type=int, default=8); ap.add_argument("--grad-accum", type=int, default=8)
# continued training from a good checkpoint can use gentler rates than Laya's defaults (encoder 2.5e-5, head 1e-4)
ap.add_argument("--encoder-lr", type=float, default=None); ap.add_argument("--head-lr", type=float, default=None)
a = ap.parse_args()
d = snapshot_download("convaiinnovations/laya")
base = a.base if os.path.isdir(a.base) else (os.path.join(d, "multilingual") if a.base == "multilingual" and os.path.isdir(os.path.join(d, "multilingual")) else d)


def accuracy(agent, path):
    ok = n = 0
    per = {}
    for line in open(path, encoding="utf-8"):
        r = json.loads(line)
        ans = agent.predict(r["state"], r["questions"]).get("answers", {})
        for qid, exp in r["expected"].items():
            a_ = ans.get(qid, {})
            got = a_.get("choice") if "choice" in a_ else (a_.get("noul", 0) >= 0.5 if "noul" in a_ else None)
            hit = (got == exp) if not isinstance(exp, bool) else (got == exp)
            kind = "type" if qid == "site_type" else ("verify" if isinstance(exp, bool) else "pick")
            p = per.setdefault(kind, [0, 0]); p[0] += 1; p[1] += hit
            n += 1; ok += hit
    return {"all": round(ok / max(n, 1), 4), **{k: round(v[1] / v[0], 4) for k, v in per.items()}, "questions": n}


import gc, torch
ag = laya.load(base)
before = accuracy(ag, a.test)
print("before", before, flush=True)
del ag; gc.collect(); torch.cuda.empty_cache()
rates = {k: v for k, v in (("encoder_lr", a.encoder_lr), ("head_lr", a.head_lr)) if v is not None}
summary = finetune(a.train, base, a.out, TrainConfig(epochs=a.epochs, loss=a.loss, shuffle_options=("choice",),
                                                     micro_batch=a.micro_batch, grad_accum=a.grad_accum, **rates))
gc.collect(); torch.cuda.empty_cache()
try:
    after = accuracy(laya.load(a.out), a.test)
except Exception as e:
    after = {"error": repr(e)[:300]}
print("after", after, flush=True)
json.dump({"before": before, "after": after, "train": summary if isinstance(summary, dict) else str(summary)}, open(os.path.join(a.out, "report.json"), "w"), indent=1, default=str)
