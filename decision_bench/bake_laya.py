"""One arm of the base-model comparison inside Laya's own framework: same input format, same trainer, same loss and
the same serving path for every arm; only the starting weights and the token budgets differ.

  python bake_laya.py --arm mmbert-laya --base laya:multilingual[@<hub revision>] --train rows.jsonl --eval eval_rows.jsonl --out out/
  python bake_laya.py --arm xlmr-large  --base hf:FacebookAI/xlm-roberta-large      ...   (a plain encoder, new decision head)

  --base laya:<checkpoint>   a published Laya checkpoint (encoder + trained decision head): english | multilingual
  --base hf:<repo id>[@rev]  any Hugging Face encoder; a new, untrained decision head is put on it (laya.common.DecisionModel)
  --base hub:<repo id>[@rev] another maker's checkpoint in Laya's layout (encoder + its own trained head)
  --base dir:<path>          a local Laya checkpoint folder
Steps: build or fetch the starting checkpoint, fine-tune it on --train with laya.train.finetune, answer every row of
--eval through laya.load(...).predict (what the engine calls), write <out>/<arm>/answers.jsonl and report.json, then
delete the trained weights unless --keep. Runs alone on a GPU; no file outside --out is written.
"""
import argparse
import json
import os
import shutil
import sys
import time


def base_dir(spec, work, head_layers, max_len, head_max_len, trust):
    kind, _, name = spec.partition(":")
    if kind == "dir":
        return name
    if kind == "laya":
        from huggingface_hub import snapshot_download
        ck, _, rev = name.partition("@")
        sub = "" if ck in ("", "english") else ck + "/"
        d = snapshot_download("convaiinnovations/laya", revision=rev or None,
                              allow_patterns=[sub + n for n in ("rl_agent_config.json", "model.safetensors", "tokenizer/*", "encoder/*")])
        d = os.path.join(d, ck) if sub else d
        if not os.path.exists(os.path.join(d, "model.safetensors")):
            sys.exit(f"ARM-FAILED: no Laya checkpoint at {d}")
        return d
    if kind == "hub":   # another maker's checkpoint in Laya's layout (rl_agent_config.json, model.safetensors, encoder/, tokenizer/)
        from huggingface_hub import snapshot_download
        repo, _, rev = name.partition("@")
        d = snapshot_download(repo, revision=rev or None,
                              allow_patterns=["rl_agent_config.json", "model.safetensors", "tokenizer/*", "encoder/*"])
        if not os.path.exists(os.path.join(d, "rl_agent_config.json")):
            sys.exit(f"ARM-FAILED: {repo} is not in Laya's checkpoint layout")
        return d
    if kind != "hf":
        sys.exit(f"ARM-FAILED: unknown --base {spec}")
    import torch
    from transformers import AutoModel, AutoTokenizer
    from laya.common import DecisionModel
    from laya.train import save_checkpoint
    name, _, rev = name.partition("@")   # hf:<repo>@<revision>: the download is pinned
    cfg = {"encoder": name, "head_layers": head_layers, "max_len": max_len, "head_max_len": head_max_len, "max_prefixes": 6,
           "act_costs": {"escalate": 0.5}, "cost_wrong_act": 3.0, "amp_dtype": "bf16", "model_name": "rl-agent"}
    kw = {"trust_remote_code": True} if trust else {}
    if rev:
        kw["revision"] = rev
    try:   # weights as plain tensors when the repo has them
        enc = AutoModel.from_pretrained(name, attn_implementation="sdpa", use_safetensors=True, **kw)
    except OSError:
        # only a pickled pytorch_model.bin: transformers reads it with torch.load(weights_only=True), which refuses
        # anything but tensors, so no code in the file can run
        print(f"note: {name} has no safetensors file; reading pytorch_model.bin with weights_only", flush=True)
        enc = AutoModel.from_pretrained(name, attn_implementation="sdpa", **kw)
    tok = AutoTokenizer.from_pretrained(name, **kw)
    # ModernBERT-family tokenizers name only <bos>/<eos>; Laya's own checkpoint maps the start and separator tokens
    # onto them (its tokenizer_config.json: cls_token "<bos>", sep_token "<eos>"). The same mapping here.
    if tok.cls_token is None and tok.bos_token is not None:
        tok.cls_token = tok.bos_token
    if tok.sep_token is None and tok.eos_token is not None:
        tok.sep_token = tok.eos_token
    for need in ("mask_token", "cls_token", "sep_token", "pad_token"):
        if getattr(tok, need, None) is None:
            sys.exit(f"ARM-FAILED: the tokenizer of {name} has no {need}; Laya's input format needs it")
    torch.manual_seed(0)
    model = DecisionModel(enc, head_layers, len(cfg["act_costs"]) + 1)
    d = os.path.join(work, "base")
    save_checkpoint(model, tok, cfg, d)
    n = sum(p.numel() for p in model.parameters())
    print(f"base built: {name}, {n / 1e6:.0f}M parameters with a new {head_layers}-layer decision head -> {d}", flush=True)
    return d


def patch_loader(trust):
    """laya.common.build_model asks every encoder for attn_implementation='sdpa'; fall back when an architecture has none."""
    import laya.common as C
    from transformers import AutoModel
    orig_cfg, orig_pre = AutoModel.from_config, AutoModel.from_pretrained

    def from_config(cfg, *a, **kw):
        try:
            return orig_cfg(cfg, *a, **kw)
        except (ValueError, TypeError):
            kw.pop("attn_implementation", None)
            return orig_cfg(cfg, *a, **kw)

    def from_pretrained(name, *a, **kw):
        if trust:
            kw.setdefault("trust_remote_code", True)
        try:
            return orig_pre(name, *a, **kw)
        except (ValueError, TypeError):
            kw.pop("attn_implementation", None)
            return orig_pre(name, *a, **kw)
    AutoModel.from_config, AutoModel.from_pretrained = staticmethod(from_config), staticmethod(from_pretrained)
    return C


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--train", required=True)
    ap.add_argument("--eval", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--micro-batch", type=int, default=32)
    ap.add_argument("--grad-accum", type=int, default=2)
    ap.add_argument("--encoder-lr", type=float, default=2.5e-5)
    ap.add_argument("--head-lr", type=float, default=1e-4)
    ap.add_argument("--loss", default="soft-ce")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--max-len", type=int, default=512)
    ap.add_argument("--head-max-len", type=int, default=256)
    ap.add_argument("--head-layers", type=int, default=2)
    ap.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE", help="another laya.train.TrainConfig field")
    ap.add_argument("--eval-max-len", type=int, default=0, help="answer every eval row with this budget instead of the row's own")
    ap.add_argument("--trust-remote-code", action="store_true", help="only for an encoder whose repo code was read first")
    ap.add_argument("--keep", action="store_true", help="keep the trained weights")
    ap.add_argument("--limit-train", type=int, default=0)
    ap.add_argument("--limit-eval", type=int, default=0)
    a = ap.parse_args()

    import dataclasses
    import torch
    import laya
    import importlib.metadata as md
    from laya.train import TrainConfig, finetune
    patch_loader(a.trust_remote_code)
    work = os.path.join(a.out, a.arm)
    os.makedirs(work, exist_ok=True)
    t0 = time.time()
    base = base_dir(a.base, work, a.head_layers, a.max_len, a.head_max_len, a.trust_remote_code)
    train = a.train
    if a.limit_train:
        train = os.path.join(work, "train_head.jsonl")
        with open(a.train, encoding="utf-8") as fi, open(train, "w", encoding="utf-8", newline="\n") as fo:
            for i, line in enumerate(fi):
                if i >= a.limit_train:
                    break
                fo.write(line)
    extra = {}
    names = {f.name for f in dataclasses.fields(TrainConfig)}
    for item in a.set:
        k, _, v = item.partition("=")
        if k not in names:
            sys.exit(f"ARM-FAILED: TrainConfig has no field {k}")
        for cast in (int, float):
            try:
                v = cast(v)
                break
            except ValueError:
                pass
        extra[k] = v
    cfg = TrainConfig(epochs=a.epochs, loss=a.loss, shuffle_options=("choice",), micro_batch=a.micro_batch, grad_accum=a.grad_accum,
                      encoder_lr=a.encoder_lr, head_lr=a.head_lr, seed=a.seed, max_len=a.max_len, head_max_len=a.head_max_len, **extra)
    ck = os.path.join(work, "ckpt")
    t1 = time.time()
    summary = finetune(train, base, ck, cfg)
    train_s = time.time() - t1
    if torch.cuda.is_available():
        peak = torch.cuda.max_memory_allocated() / 2 ** 30
        torch.cuda.empty_cache()
    else:
        peak = None

    agent = laya.load(ck)
    rows = [json.loads(l) for l in open(a.eval, encoding="utf-8")]
    if a.limit_eval:
        rows = rows[:a.limit_eval]
    if rows:   # one unmeasured call first: the first forward pass pays for start-up work
        agent.predict(rows[0]["state"], rows[0]["questions"], max_len=a.eval_max_len or rows[0].get("max_len") or a.max_len)
    t2 = time.time()
    nq = 0
    with open(os.path.join(work, "answers.jsonl"), "w", encoding="utf-8", newline="\n") as fo:
        for r in rows:
            res = agent.predict(r["state"], r["questions"], max_len=a.eval_max_len or r.get("max_len") or a.max_len)
            ans = res.get("answers", res)
            out = {}
            for q, v in ans.items():
                if not isinstance(v, dict):
                    continue
                if "noul" in v:
                    out[q] = {"noul": float(v["noul"])}
                else:
                    out[q] = {"choice": v.get("choice"), "confidence": v.get("confidence"),
                              "probabilities": {k: round(float(p), 5) for k, p in (v.get("probabilities") or {}).items()}}
            nq += len(out)
            fo.write(json.dumps({"id": r["id"], "answers": out}, ensure_ascii=False) + "\n")
    eval_s = time.time() - t2
    n_par = sum(p.numel() for p in agent.model.parameters()) if hasattr(agent, "model") else None
    rep = {"arm": a.arm, "base": a.base, "laya": md.version("laya"), "torch": torch.__version__,
           "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
           "config": {k: getattr(a, k) for k in ("epochs", "micro_batch", "grad_accum", "encoder_lr", "head_lr", "loss", "seed",
                                                 "max_len", "head_max_len", "head_layers")} | {"set": extra},
           "parameters_m": round(n_par / 1e6) if n_par else None,
           "train_seconds": round(train_s), "train_peak_gb": round(peak, 1) if peak else None,
           "train_items": (summary or {}).get("train_items") if isinstance(summary, dict) else None,
           "loss_by_epoch": (summary or {}).get("history") if isinstance(summary, dict) else None,
           "eval_rows": len(rows), "eval_questions": nq, "eval_seconds": round(eval_s, 1),
           "eval_ms_per_row": round(1000 * eval_s / max(1, len(rows)), 1), "total_seconds": round(time.time() - t0)}
    json.dump(rep, open(os.path.join(work, "report.json"), "w", encoding="utf-8"), indent=1, default=str)
    if not a.keep:
        shutil.rmtree(ck, ignore_errors=True)
        if a.base.startswith("hf:"):
            shutil.rmtree(os.path.join(work, "base"), ignore_errors=True)
    print("ARM-OK " + json.dumps({k: rep[k] for k in ("arm", "parameters_m", "train_seconds", "train_peak_gb", "eval_rows",
                                                      "eval_ms_per_row")}), flush=True)


if __name__ == "__main__":
    main()
