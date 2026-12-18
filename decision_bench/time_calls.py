"""Time per model call of a Laya checkpoint on this machine's GPU, on the recorded questions: the number another
arm's own timing on the same machine is compared with. Speed depends on the architecture and the token budgets, not
on what the weights were trained on, so the published base checkpoint stands in for any fine-tune of it.

  python time_calls.py --base laya:multilingual@<rev> --eval eval_rows.jsonl [--limit 800] [--max-len 0] [--head-max-len 0]
"""
import argparse
import json
import statistics
import time


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True)
    ap.add_argument("--eval", required=True)
    ap.add_argument("--limit", type=int, default=800)
    ap.add_argument("--max-len", type=int, default=0)
    ap.add_argument("--head-max-len", type=int, default=0)
    a = ap.parse_args()
    import torch
    import laya
    from bake_laya import base_dir, patch_loader
    patch_loader(False)
    agent = laya.load(base_dir(a.base, "/tmp/time_calls", 2, 512, 256, False))
    if a.head_max_len:
        agent.cfg["head_max_len"] = a.head_max_len
    rows = [json.loads(l) for l in open(a.eval, encoding="utf-8")][:a.limit]
    for r in rows[:5]:   # warm-up, not measured
        agent.predict(r["state"], r["questions"], max_len=a.max_len or r.get("max_len") or 512)
    ms = []
    for r in rows:
        t0 = time.perf_counter()
        agent.predict(r["state"], r["questions"], max_len=a.max_len or r.get("max_len") or 512)
        ms.append(1000 * (time.perf_counter() - t0))
    ms.sort()
    print("TIME-OK " + json.dumps({"base": a.base, "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
                                   "calls": len(ms), "ms_mean": round(statistics.mean(ms), 1), "ms_p50": round(ms[len(ms) // 2], 1),
                                   "ms_p90": round(ms[int(0.9 * (len(ms) - 1))], 1), "max_len": a.max_len or "row", "head_max_len": a.head_max_len or "checkpoint"}))


if __name__ == "__main__":
    main()
