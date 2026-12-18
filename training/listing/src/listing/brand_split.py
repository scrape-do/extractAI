"""One rule that keeps test brands and training brands apart (overnight run, 11-12 Nov 2026).

Three teams work at the same time (test set eval4, label factory, model training). Each must decide alone, without
asking the others, whether a site may be used. This file is that decision.

  python listing/brand_split.py freeze                ->  OUT/seeds/seen_brands_frozen.json (run once, at the start)
  python listing/brand_split.py <url-or-host> [...]   ->  brand, bucket and what each side may do with it

eval4_allowed(x)     the brand's sha1 falls in bucket 0 of 5 AND the brand was never used before the freeze (no earlier
                     corpus, page folder, seed file or label file). Only the sealed test set eval4 takes such brands.
training_allowed(x)  everything else, except the brands of eval2 (dev, exact gold) and eval3 (sealed test).
                     A bucket-0 brand that was already in an earlier training corpus stays usable for training.

A brand is common.brand_of(): amazon.de and amazon.com are one brand, so a brand is on one side only.
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

TEST_BUCKET, BUCKETS = 0, 5
FROZEN = os.path.join(C.OUT, "seeds", "seen_brands_frozen.json")


def bucket(url_or_host):
    return int(hashlib.sha1(C.brand_of(url_or_host).encode("utf-8")).hexdigest(), 16) % BUCKETS


def _brands(folder):
    """Brands of the pages in a folder of <pid>.json metas or gold files (each carries the page url)."""
    out = set()
    if not os.path.isdir(folder):
        return out
    for name in os.listdir(folder):
        if not name.endswith(".json") or name.startswith("_"):
            continue
        try:
            url = json.load(open(os.path.join(folder, name), encoding="utf-8")).get("url")
        except (OSError, ValueError, AttributeError):
            continue
        if url:
            out.add(C.brand_of(url))
    return out


def _held_now():
    """Brands of eval2 (dev) and eval3 (sealed test), read from their page and gold folders."""
    out = set()
    for root in (C.RUN, C.OUT):
        for sub in ("eval2_pages", "eval3_pages", os.path.join("gold2", "materialised"),
                    os.path.join("gold3", "materialised")):
            out |= _brands(os.path.join(root, sub))
    return out


def freeze():
    """Every brand used anywhere before tonight, plus the eval2/eval3 brands. Written once; later runs only read it."""
    import eval3_plan
    _, seen = eval3_plan.used()
    held = _held_now()
    for f in os.listdir(os.path.join(C.OUT, "seeds")):          # eval3 candidates that were fetched or considered
        if f.startswith("eval3") and f.endswith(".jsonl"):
            seen |= {C.brand_of(r["url"]) for r in C.read_jsonl(os.path.join(C.OUT, "seeds", f)) if r.get("url")}
    seen |= held
    C.jdump({"frozen": "2026-11-11", "seen": sorted(seen), "held_out": sorted(held)}, FROZEN)
    return len(seen), len(held)


_state = None


def _load():
    global _state
    if _state is None:
        d = json.load(open(FROZEN, encoding="utf-8"))
        _state = (set(d["seen"]), set(d["held_out"]))
    return _state


def eval4_allowed(url_or_host):
    seen, _ = _load()
    return bucket(url_or_host) == TEST_BUCKET and C.brand_of(url_or_host) not in seen


def training_allowed(url_or_host):
    seen, held = _load()
    b = C.brand_of(url_or_host)
    return b not in held and not (bucket(url_or_host) == TEST_BUCKET and b not in seen)


if __name__ == "__main__":
    if sys.argv[1:] == ["freeze"]:
        if os.path.exists(FROZEN):
            sys.exit(f"already frozen: {FROZEN}")
        print("seen brands %d, held-out (eval2 + eval3) %d" % freeze())
    else:
        for a in sys.argv[1:]:
            print(f"{a}\tbrand={C.brand_of(a)}\tbucket={bucket(a)}\teval4_allowed={eval4_allowed(a)}"
                  f"\ttraining_allowed={training_allowed(a)}")
