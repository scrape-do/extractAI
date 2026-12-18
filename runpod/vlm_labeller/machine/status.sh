#!/usr/bin/env bash
# One screen on how this labelling machine is doing.
cd /workspace/vt
tail -n 4 run.log 2>/dev/null
echo "parts arrived: $(ls -d html_in/part_*/ 2>/dev/null | wc -l)  uploads unpacking: $(ls html_in/*.tgz 2>/dev/null | wc -l)  ALL-UPLOADED: $(cat ALL-UPLOADED 2>/dev/null || echo no)"
echo "index rows: $(wc -l < index.jsonl 2>/dev/null || echo 0)  render errors: $(grep -c '"error"' index.jsonl 2>/dev/null || echo 0)  answers: $(ls answers 2>/dev/null | wc -l)  raw: $(ls raw 2>/dev/null | wc -l)  refused/errors: $(wc -l < errors.jsonl 2>/dev/null || echo 0)"
tail -n 1 render.log 2>/dev/null | cut -c1-220
tail -n 1 label.log 2>/dev/null | cut -c1-420
echo "done flags: $(ls RENDER-DONE LABEL-DONE 2>/dev/null | tr '\n' ' ')  disk: $(df -h /workspace | tail -1 | awk '{print $4}') free  load: $(cut -d' ' -f1-3 /proc/loadavg)  gpu: $(nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader 2>/dev/null)"
