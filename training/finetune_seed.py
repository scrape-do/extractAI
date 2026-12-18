"""runpod/finetune_laya.py with a training seed (TRAINING.md: three seeds per round; take-off depends on the seed).
It runs the existing script unchanged: only laya.train.TrainConfig's default seed is set before it starts.

  python training/finetune_seed.py --seed 2 -- --train rows/train.jsonl --test rows/dev.jsonl --base <dir> --out ckpt/x-s2
  python training/finetune_seed.py --seed 1 --set label_smoothing=0.1 -- ...     any other TrainConfig field, same way
"""
import argparse
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "runpod", "finetune_laya.py")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE",
                    help="a laya.train.TrainConfig field finetune_laya.py has no option for (label_smoothing=0.1); repeatable")
    ap.add_argument("--dry-run", action="store_true", help="print what would run, start nothing")
    ap.add_argument("rest", nargs=argparse.REMAINDER, help="-- then finetune_laya.py's own arguments")
    a = ap.parse_args()
    rest = a.rest[1:] if a.rest[:1] == ["--"] else a.rest
    extra = {}
    for item in a.set:
        k, _, v = item.partition("=")
        for cast in (int, float):
            try:
                v = cast(v)
                break
            except ValueError:
                pass
        extra[k] = v
    if a.dry_run:
        print(f"would run: {SCRIPT} {' '.join(rest)} with TrainConfig.seed={a.seed}" + (f" and {extra}" if extra else ""))
        return
    import dataclasses
    import laya.train as T
    base_cls = T.TrainConfig
    unknown = set(extra) - {f.name for f in dataclasses.fields(base_cls)}
    if unknown:
        sys.exit(f"--set: TrainConfig has no field {sorted(unknown)}")

    def seeded(*args, **kw):
        kw.setdefault("seed", a.seed)
        for k, v in extra.items():
            kw.setdefault(k, v)
        return base_cls(*args, **kw)
    T.TrainConfig = seeded  # finetune_laya.py does `from laya.train import finetune, TrainConfig` after this
    sys.argv = [SCRIPT] + rest
    runpy.run_path(SCRIPT, run_name="__main__")


if __name__ == "__main__":
    main()
