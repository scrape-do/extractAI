#!/usr/bin/env bash
# Stress test on the pod: October generalist (round 5b), type given, dev product pages:
# original vs class names scrambled vs bare (no attributes) x finder method vs element method (span model off in both, like the new product arms).
cd /workspace/scrape-ai && . ../venv-laya/bin/activate
export LAYA_MODEL_DIR=/workspace/laya-ml-r5b SPANS_MODEL=/workspace/gliner-r1_checkpoint-epoch-1 FORCE_TYPE=ecommerce_product
fail=0
for v in orig scrambled bare; do
  f=/workspace/evalsets/product_dev.jsonl; [ $v != orig ] && f=/workspace/evalsets/product_dev_$v.jsonl
  for m in finders:0 elements:0; do
    mode=${m%%:*}; sp=${m#*:}
    CAND_MODE=$mode SPANS=$sp python -u bench/run.py --backend laya --tasks "$f" --tag "stress-$mode-$v" > "/workspace/logs/stress-$mode-$v.log" 2>&1
    rc=$?; [ $rc -ne 0 ] && fail=1
    n=$(wc -l < "bench/results/laya-laya-stress-$mode-$v.jsonl" 2>/dev/null || echo 0)
    echo "$mode $v exit $rc rows $n"
  done
done
[ $fail -eq 0 ] && echo STRESS-OK || echo STRESS-FAILED
