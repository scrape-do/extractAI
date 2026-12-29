"""One arm of the base-model comparison outside Laya: a small language model used as a chooser. It reads the page state,
the question and the lettered options, and the answer is read from the scores of the option letters at the last
position: one forward pass per question, no text is generated.

  python bake_lm.py --arm qwen-0.6b --model Qwen/Qwen3-0.6B --train rows.jsonl --eval eval_rows.jsonl --out out/

Same rows, same questions and the same answers file as bake_laya.py (decision_bench/export.py describes both). Options
are shuffled in training ("none of these" stays last), as Laya's trainer does. Full fine-tuning by default; --lora R
trains adapters of rank R instead (needs the peft package). Runs alone on a GPU; writes only under --out.
"""
import argparse
import json
import math
import os
import random
import shutil
import sys
import time

LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def options_of(q):
    """-> (keys, texts): what the model may answer and the text shown for each. A yes/no question becomes two options."""
    if q.get("type") == "noul":
        crit = q.get("criteria") or {}
        return ["false", "true"], [str(crit.get("false") or "no"), str(crit.get("true") or "yes")]
    crit = q.get("criteria") or {}
    keys = list(crit)
    return keys, [str(crit[k]) for k in keys]


def prompt_parts(state, q, keys, texts, order):
    st = state if isinstance(state, str) else json.dumps(state, ensure_ascii=False)
    lines = [f"{LETTERS[i]}. {texts[j]}" for i, j in enumerate(order)]
    tail = f"\n\nQuestion: {q.get('instructions') or ''}\nOptions:\n" + "\n".join(lines) + "\nAnswer:"
    return st, tail


class Data:
    def __init__(self, tok, max_len, letter_ids):
        self.tok, self.max_len, self.letter_ids = tok, max_len, letter_ids

    def encode(self, state, q, order):
        keys, texts = options_of(q)
        st, tail = prompt_parts(state, q, keys, texts, order)
        tail_ids = self.tok(tail, add_special_tokens=False)["input_ids"]
        room = max(16, self.max_len - len(tail_ids) - 1)
        st_ids = self.tok(st, add_special_tokens=False)["input_ids"][:room]
        ids = ([self.tok.bos_token_id] if self.tok.bos_token_id is not None else []) + st_ids + tail_ids
        return ids[-self.max_len:], keys


def order_for(q, rnd):
    keys, _ = options_of(q)
    idx = list(range(len(keys)))
    if q.get("type") == "noul" or rnd is None:
        return idx
    real = [i for i in idx if keys[i] != "none"]
    rnd.shuffle(real)
    return real + [i for i in idx if keys[i] == "none"]


def collate(batch, pad):
    import torch
    n = max(len(b) for b in batch)
    ids = torch.full((len(batch), n), pad, dtype=torch.long)
    att = torch.zeros((len(batch), n), dtype=torch.long)
    for i, b in enumerate(batch):   # left padding: the answer position is the last one in every row
        ids[i, n - len(b):] = torch.tensor(b)
        att[i, n - len(b):] = 1
    return ids, att


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--revision", default=None)
    ap.add_argument("--train", required=True)
    ap.add_argument("--eval", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--grad-accum", type=int, default=4)
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--max-len", type=int, default=1536)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--lora", type=int, default=0)
    ap.add_argument("--limit-train", type=int, default=0)
    ap.add_argument("--limit-eval", type=int, default=0)
    ap.add_argument("--eval-batch", type=int, default=32)
    a = ap.parse_args()

    import torch
    from transformers import AutoTokenizer
    torch.manual_seed(a.seed)
    rnd = random.Random(a.seed)
    work = os.path.join(a.out, a.arm)
    os.makedirs(work, exist_ok=True)
    dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    tok = AutoTokenizer.from_pretrained(a.model, revision=a.revision)
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    letter_ids = []
    for ch in LETTERS:
        ids = tok(" " + ch, add_special_tokens=False)["input_ids"]
        if len(ids) != 1:
            sys.exit(f"ARM-FAILED: ' {ch}' is {len(ids)} tokens for {a.model}; the letter read-out needs one")
        letter_ids.append(ids[0])
    import transformers as T
    model = err = None
    for cls in ("AutoModelForCausalLM", "AutoModelForImageTextToText", "AutoModelForMultimodalLM"):
        C = getattr(T, cls, None)
        if C is None:
            continue
        try:   # fp32 weights: a 2e-5 step is below what bf16 can add to a weight; the forward pass runs in bf16
            model = C.from_pretrained(a.model, revision=a.revision, use_safetensors=True, dtype=torch.float32)
            print(f"loaded {a.model} as {cls} -> {type(model).__name__}", flush=True)
            break
        except Exception as e:   # noqa: BLE001  (the next class is tried; the last error is reported)
            err = e
    if model is None:
        sys.exit(f"ARM-FAILED: cannot load {a.model}: {type(err).__name__}: {str(err)[:300]}")
    if a.lora:
        from peft import LoraConfig, get_peft_model
        model = get_peft_model(model, LoraConfig(r=a.lora, lora_alpha=2 * a.lora, lora_dropout=0.05, target_modules="all-linear", task_type="CAUSAL_LM"))
    model.to(dev)
    n_par = sum(p.numel() for p in model.parameters())
    data = Data(tok, a.max_len, letter_ids)
    lid = torch.tensor(letter_ids, device=dev)

    items = []   # (state, question, expected key)
    with open(a.train, encoding="utf-8") as f:
        for i, line in enumerate(f):
            if a.limit_train and i >= a.limit_train:
                break
            r = json.loads(line)
            for name, q in r["questions"].items():
                e = r["expected"].get(name)
                if e is None:
                    continue
                keys, _ = options_of(q)
                e = ("true" if e else "false") if isinstance(e, bool) else str(e)
                if e in keys and len(keys) <= len(LETTERS):
                    items.append((r["state"], q, e))
    print(f"{len(items)} training questions, {n_par / 1e6:.0f}M parameters, device {dev}", flush=True)

    core = model.base_model          # the decoder stack without the output layer
    out_layer = model.get_output_embeddings()

    def scores(ids, att):
        """(batch, 26): one score per option letter, from the last position only. The full output layer over every
        position would be batch x length x vocabulary numbers; this is batch x 26."""
        with torch.autocast(dev.type, dtype=torch.bfloat16, enabled=dev.type == "cuda"):
            h = core(input_ids=ids.to(dev), attention_mask=att.to(dev))
            h = (h.last_hidden_state if hasattr(h, "last_hidden_state") else h[0])[:, -1, :]
            w = out_layer.weight.index_select(0, lid)
            s_ = h.to(w.dtype) @ w.T if dev.type != "cuda" else torch.nn.functional.linear(h, w.to(h.dtype))
            if getattr(out_layer, "bias", None) is not None:
                s_ = s_ + out_layer.bias.index_select(0, lid).to(s_.dtype)
        return s_.float()

    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=a.lr, weight_decay=0.01)
    steps = max(1, math.ceil(len(items) / a.batch / a.grad_accum) * a.epochs)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=a.lr, total_steps=steps, pct_start=0.06, anneal_strategy="cos")
    t1 = time.time()
    model.train()
    hist = []
    for ep in range(a.epochs):
        order = list(range(len(items)))
        random.Random(a.seed + ep).shuffle(order)
        tot = n = 0
        opt.zero_grad(set_to_none=True)
        for b0 in range(0, len(order), a.batch):
            batch, target, width = [], [], []
            for i in order[b0:b0 + a.batch]:
                st, q, e = items[i]
                o = order_for(q, rnd)
                ids, keys = data.encode(st, q, o)
                batch.append(ids)
                target.append(o.index(keys.index(e)))
                width.append(len(keys))
            ids, att = collate(batch, tok.pad_token_id)
            s = scores(ids, att)
            mask = torch.arange(len(LETTERS), device=dev)[None, :] >= torch.tensor(width, device=dev)[:, None]
            loss = torch.nn.functional.cross_entropy(s.masked_fill(mask, -1e4), torch.tensor(target, device=dev))
            (loss / a.grad_accum).backward()
            n += 1
            tot += loss.item()
            if n % a.grad_accum == 0 or b0 + a.batch >= len(order):
                torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
                opt.step()
                sched.step() if sched.last_epoch < steps else None
                opt.zero_grad(set_to_none=True)
            if n % 200 == 0:
                print(f"epoch {ep + 1}/{a.epochs} step {n} loss {tot / n:.4f} {time.time() - t1:.0f}s", flush=True)
        hist.append(round(tot / max(1, n), 4))
        print(f"epoch {ep + 1}/{a.epochs} mean loss {hist[-1]}", flush=True)
    train_s = time.time() - t1
    peak = torch.cuda.max_memory_allocated() / 2 ** 30 if dev.type == "cuda" else None

    model.eval()
    rows = [json.loads(l) for l in open(a.eval, encoding="utf-8")]
    if a.limit_eval:
        rows = rows[:a.limit_eval]
    t2 = time.time()
    nq = 0
    with torch.no_grad(), open(os.path.join(work, "answers.jsonl"), "w", encoding="utf-8", newline="\n") as fo:
        for r in rows:
            names = [n_ for n_, q in r["questions"].items() if len(options_of(q)[0]) <= len(LETTERS)]
            enc = [data.encode(r["state"], r["questions"][n_], order_for(r["questions"][n_], None)) for n_ in names]
            out = {}
            for b0 in range(0, len(enc), a.eval_batch):
                ids, att = collate([e[0] for e in enc[b0:b0 + a.eval_batch]], tok.pad_token_id)
                s = scores(ids, att)
                for j, (_, keys) in enumerate(enc[b0:b0 + a.eval_batch]):
                    p = torch.softmax(s[j, :len(keys)], -1).tolist()
                    name = names[b0 + j]
                    if r["questions"][name].get("type") == "noul":
                        out[name] = {"noul": round(p[keys.index("true")], 5)}
                    else:
                        best = max(range(len(keys)), key=lambda i: p[i])
                        out[name] = {"choice": keys[best], "confidence": round(p[best], 5),
                                     "probabilities": {k: round(x, 5) for k, x in zip(keys, p)}}
            nq += len(out)
            fo.write(json.dumps({"id": r["id"], "answers": out}, ensure_ascii=False) + "\n")
    eval_s = time.time() - t2
    rep = {"arm": a.arm, "base": a.model, "torch": torch.__version__, "gpu": torch.cuda.get_device_name(0) if dev.type == "cuda" else "cpu",
           "config": {k: getattr(a, k) for k in ("epochs", "batch", "grad_accum", "lr", "max_len", "seed", "lora")},
           "parameters_m": round(n_par / 1e6), "train_seconds": round(train_s), "train_peak_gb": round(peak, 1) if peak else None,
           "train_items": len(items), "loss_by_epoch": hist, "eval_rows": len(rows), "eval_questions": nq,
           "eval_seconds": round(eval_s, 1), "eval_ms_per_row": round(1000 * eval_s / max(1, len(rows)), 1)}
    json.dump(rep, open(os.path.join(work, "report.json"), "w", encoding="utf-8"), indent=1)
    shutil.rmtree(os.path.join(work, "ckpt"), ignore_errors=True)
    print("ARM-OK " + json.dumps({k: rep[k] for k in ("arm", "parameters_m", "train_seconds", "train_peak_gb", "eval_rows", "eval_ms_per_row")}), flush=True)


if __name__ == "__main__":
    main()
