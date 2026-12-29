"""Laya listing: train one seed from exported rows (runs on a rented GPU or locally; no page parsing, no dev scoring).

  local:  python listing/ll_run.py export --name final --seeds 0,1,2 --epochs 2      ->  OUT/ll/export/<name>/rows_s<seed>_e<epoch>.jsonl.gz
  pod:    python ll_pod.py --rows <dir> --base <laya checkpoint dir> --out <dir> --seed 0 --epochs 2
Each epoch's rows are sampled at home (ll_run.train_rows), so a pod run and a local run of the same seed see the same data.
The checkpoint is saved in Laya's own layout after every epoch (<out>/epoch<k>); DONE.json marks the end.
"""
import argparse
import gzip
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def read_rows(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--lr", type=float, default=2.5e-5)
    ap.add_argument("--budget", type=int, default=12000)
    ap.add_argument("--accum", type=int, default=2)
    ap.add_argument("--max-len", type=int, default=1536)
    ap.add_argument("--vram-frac", type=float, default=0.95)
    ap.add_argument("--grad-ckpt", type=int, default=0)
    ap.add_argument("--keep", default="last", help="last: only the last epoch's checkpoint stays; all: every epoch")
    a = ap.parse_args()
    import torch
    import laya.train as LT
    import ll_model as M
    os.makedirs(a.out, exist_ok=True)
    log = open(os.path.join(a.out, "train.log"), "a", encoding="utf-8")

    def say(*x):
        s = " ".join(str(v) for v in x)
        print(s, flush=True)
        log.write(time.strftime("%H:%M:%S ") + s + "\n")
        log.flush()
    model, tok, cfg = LT.load_checkpoint(a.base)
    device = torch.device("cuda")
    torch.cuda.set_per_process_memory_fraction(a.vram_frac)
    say("gpu", torch.cuda.get_device_name(0), "seed", a.seed, "epochs", a.epochs, "budget", a.budget, "accum", a.accum)

    def make_rows(ep):
        p = os.path.join(a.rows, f"rows_s{a.seed}_e{ep}.jsonl.gz")
        if not os.path.exists(p):
            p = os.path.join(a.rows, f"rows_s{a.seed}_e0.jsonl.gz")
        return read_rows(p)

    def on_epoch(ep, h):
        d = os.path.join(a.out, f"epoch{ep + 1}")
        LT.save_checkpoint(model, tok, dict({k: v for k, v in cfg.items() if k not in ("training", "temperature")},
                                            max_len=a.max_len, fine_tuned=True), d)
        if a.keep == "last" and ep > 0:
            import shutil
            shutil.rmtree(os.path.join(a.out, f"epoch{ep}"), ignore_errors=True)
        say("saved", d)
    hist = M.train(model, tok, make_rows, a.max_len, device, epochs=a.epochs, enc_lr=a.lr, head_lr=4 * a.lr, budget=a.budget,
                   accum=a.accum, seed=a.seed, on_epoch=on_epoch, log=say, grad_ckpt=bool(a.grad_ckpt))
    json.dump({"hist": hist, "seed": a.seed, "gpu": torch.cuda.get_device_name(0)}, open(os.path.join(a.out, "DONE.json"), "w"))
    say("DONE")


if __name__ == "__main__":
    main()
