#!/bin/bash
# 4090: once the first queue has benchmarked round 2 and round-3 epoch 1 (it then only waits for round 4), replace it
# with bench_queue2.sh, whose list is r4, r4b, r5b, r5a (round 5 became two variants).
until grep -q 'BENCH-r3e1-DONE' /workspace/bench_queue.log; do sleep 30; done
P=$(pgrep -f '/workspace/bench_queue.sh' | head -1 || true)
[ -n "$P" ] && kill -- -"$(ps -o pgid= -p "$P" | tr -d ' ')" 2>/dev/null
sleep 5
setsid nohup /workspace/bench_queue2.sh > /workspace/bench_queue2.log 2>&1 &
echo "swapped to bench_queue2 at $(date +%T)"
