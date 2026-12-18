#!/usr/bin/env bash
# Rented machine only, after LABEL-DONE: pages the model server refused with HTTP 4xx are asked once more with the
# label client of /workspace/vt_fix (it leaves out a second screenshot that is only a sliver). The first pass's
# refusals stay in errors_first_pass.jsonl; errors.jsonl then holds what is still refused.
cd /workspace/vt || exit 1
[ -e LABEL-DONE ] || { echo "RETRY-NOT-YET: the first pass has not finished"; exit 1; }
[ -s errors.jsonl ] || { echo "RETRY-DONE: nothing was refused"; exit 0; }
cp /workspace/vt_fix/label_pages.py /workspace/vt/label_pages.py
[ -e errors_first_pass.jsonl ] || cp errors.jsonl errors_first_pass.jsonl
: > errors.jsonl
mv LABEL-DONE LABEL-DONE.first
. /workspace/venv-vlm/bin/activate
python -u label_pages.py --root /workspace/vt --model Qwen/Qwen3.5-27B --concurrency 24 > label_retry.log 2>&1
echo "RETRY-DONE: first pass refused $(wc -l < errors_first_pass.jsonl), still refused $(wc -l < errors.jsonl), one tile sent for $(wc -l < one_tile.jsonl 2>/dev/null || echo 0); $(tail -n 1 label_retry.log | cut -c1-120)"
