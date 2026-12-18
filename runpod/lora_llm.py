"""LoRA fine-tune of a small generative model on the SFT data, then merge for vLLM serving.
  python runpod/lora_llm.py --model google/gemma-4-E2B-it --data sft.jsonl --out /workspace/ckpt/gemma-e2b-lora --epochs 1
Uses TRL SFTTrainer (assistant-only loss), bf16, LoRA r=16 on all linear layers.
"""
import argparse
import json
import os

import torch
from datasets import load_dataset
from peft import LoraConfig
from transformers import AutoModelForCausalLM, AutoTokenizer
from trl import SFTConfig, SFTTrainer

ap = argparse.ArgumentParser()
ap.add_argument("--model", required=True)
ap.add_argument("--data", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--epochs", type=float, default=1.0)
ap.add_argument("--lr", type=float, default=2e-4)
ap.add_argument("--batch", type=int, default=4)
ap.add_argument("--accum", type=int, default=4)
ap.add_argument("--max-len", type=int, default=3072)
ap.add_argument("--limit", type=int, default=0)
ap.add_argument("--grad-ckpt", action="store_true")
a = ap.parse_args()

tok = AutoTokenizer.from_pretrained(a.model, trust_remote_code=True)
model = AutoModelForCausalLM.from_pretrained(a.model, torch_dtype=torch.bfloat16, trust_remote_code=True, attn_implementation="sdpa")
ds = load_dataset("json", data_files=a.data, split="train")
if a.limit:
    ds = ds.shuffle(seed=1).select(range(min(a.limit, len(ds))))
# prompt/completion form: loss on the JSON answer only, without needing generation markers in the chat template
ds = ds.map(lambda ex: {"prompt": ex["messages"][:-1], "completion": ex["messages"][-1:]}, remove_columns=["messages"])
cfg = SFTConfig(output_dir=a.out + "-run", num_train_epochs=a.epochs, per_device_train_batch_size=a.batch,
                gradient_accumulation_steps=a.accum, learning_rate=a.lr, lr_scheduler_type="cosine", warmup_steps=30,
                bf16=True, logging_steps=20, save_strategy="no", max_length=a.max_len, completion_only_loss=True,
                gradient_checkpointing=a.grad_ckpt, report_to=[])
lora = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules="all-linear", task_type="CAUSAL_LM")
trainer = SFTTrainer(model=model, args=cfg, train_dataset=ds, processing_class=tok, peft_config=lora)
trainer.train()
merged = trainer.model.merge_and_unload()
merged.save_pretrained(a.out)
tok.save_pretrained(a.out)
try:  # multimodal bases (Gemma 4, Qwen3.5) need their processor files next to the weights for vLLM
    from transformers import AutoProcessor
    AutoProcessor.from_pretrained(a.model, trust_remote_code=True).save_pretrained(a.out)
except Exception as e:
    print("no processor saved:", e)
json.dump({"base": a.model, "examples": len(ds), "epochs": a.epochs}, open(os.path.join(a.out, "lora_run.json"), "w"))
print("merged model saved to", a.out)
