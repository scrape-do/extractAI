"""Fine-tune the span extractor (GLiNER2.5-multi) on our span examples.
  python runpod/train_spans.py --data spans_train.jsonl --out /workspace/ckpt/gliner-r1 --epochs 2
A 2% slice is held out for the trainer's own eval. The output loads with AutoExtractor.from_pretrained(<out>/...)
(the script prints the exact directory to point SPANS_MODEL at).
"""
import argparse
import json
import os
import random



ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--base", default="fastino/gliner2.5-multi-v1")
ap.add_argument("--epochs", type=int, default=2)
ap.add_argument("--batch", type=int, default=8)
a = ap.parse_args()

def to_record(line):  # the trainer's loader expects {"input": text, "output": {"entities": {...}}}
    d = json.loads(line)
    ents = {}
    for label, mentions in d["entities"].items():
        # the trainer marks EVERY occurrence of a mention: drop ambiguous ones ("5", or a string repeated all over the page)
        keep = [m for m in mentions if len(m) >= 2 and d["text"].count(m) <= 8]
        if keep:
            ents[label] = keep
    if not ents:
        return None
    return json.dumps({"input": d["text"], "output": {"entities": ents}}, ensure_ascii=False) + "\n"


rows = [r for r in (to_record(l) for l in open(a.data, encoding="utf-8") if l.strip()) if r]
random.Random(7).shuffle(rows)
n_eval = max(200, len(rows) // 50)
os.makedirs(a.out, exist_ok=True)
tr, ev = os.path.join(a.out, "train.jsonl"), os.path.join(a.out, "eval.jsonl")
open(tr, "w", encoding="utf-8").writelines(rows[n_eval:])
open(ev, "w", encoding="utf-8").writelines(rows[:n_eval])
print(f"train {len(rows) - n_eval}, eval {n_eval}", flush=True)
# GLiNER2.5 ("extractor" architecture) loads with AutoExtractor and trains with ExtractorTrainer
from gliner2 import AutoExtractor
from gliner2.training.trainer import ExtractorTrainer, TrainingConfig

model = AutoExtractor.from_pretrained(a.base)
cfg = TrainingConfig(output_dir=a.out, num_epochs=a.epochs, batch_size=a.batch, bf16=True, fp16=False, allow_invalid_samples=True, encoder_lr=1e-5,
                     task_lr=5e-5, eval_strategy="epoch", warmup_ratio=0.05)
res = ExtractorTrainer(model=model, config=cfg).train(train_data=tr, eval_data=ev)
print(json.dumps(res, default=str)[:2000])
final = os.path.join(a.out, "final")
model.save_pretrained(final)
print("saved final model to", final)
for root, dirs, files in os.walk(a.out):
    if any(f.endswith((".safetensors", ".bin")) for f in files):
        print("model dir:", root)
