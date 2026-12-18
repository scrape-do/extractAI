#!/usr/bin/env bash
# pull_answers.sh <pod> [sample]: bring one labelling machine's results to this disk. May be run while it still works.
#   answers/NNNNNN.json            merged into work/vlm_train/answers/
#   from_<pod>/                    index.jsonl (render index with errors), usage.jsonl, errors.jsonl, raw/, the reports,
#                                  the logs and the installed versions
#   index.jsonl                    the render indexes of all machines pulled so far, sorted by n
# Only answers written since this machine's last successful pull travel (a marker file on the machine, moved on only
# after the answers are on this disk): unpacking 16,000 small files took two minutes, too long for a last pull before
# a machine's booked end. With "sample": also 25 random rendered pages (screenshots and text) into sample_pages/.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"   # the repo this script sits in
pod=$1; sample=${2:-}
H=${SCRAPE_AI_RUN:?set SCRAPE_AI_RUN to the run folder}/training/2026-11-product-v10/work/vlm_train
cd "$REPO" || exit 1
extra=""
if [ "$sample" = sample ]; then
  node runpod/pod.mjs run $pod "cd /workspace/vt && rm -rf sample_$pod && mkdir sample_$pod && for n in \$(grep '\"tiles\"' index.jsonl | shuf -n 25 --random-source=<(yes) | python3 -c \"import sys,json; print(' '.join('%06d' % json.loads(l)['n'] for l in sys.stdin))\"); do cp pages/\${n}_*.png pages/\$n.txt sample_$pod/; done; ls sample_$pod | wc -l" 2>&1 | tail -1
  extra="sample_$pod"
fi
node runpod/pod.mjs run $pod "cd /workspace/vt && touch /workspace/pull_marker.new && if [ -e /workspace/pull_marker ]; then find answers -name '*.json' -newer /workspace/pull_marker > /workspace/pull_list.txt; else find answers -name '*.json' > /workspace/pull_list.txt; fi; tar -czf /workspace/out_$pod.tgz -T /workspace/pull_list.txt raw index.jsonl usage.jsonl \$(ls errors.jsonl errors_first_pass.jsonl one_tile.jsonl label_retry.log label_report.json render_report.json render_versions.txt run.log render.log label.log serve.log RENDER-DONE LABEL-DONE 2>/dev/null) $extra; echo \"answers in this pull: \$(wc -l < /workspace/pull_list.txt), archive \$(ls -la /workspace/out_$pod.tgz | awk '{print \$5}') bytes\"" 2>&1 | tail -1
mkdir -p $H/from_$pod $H/answers
rm -f $H/from_$pod/out_$pod.tgz
MSYS_NO_PATHCONV=1 node runpod/pod.mjs pull $pod /workspace/out_$pod.tgz $H/from_$pod 2>&1 | tail -1
[ -s $H/from_$pod/out_$pod.tgz ] || { echo "PULL-FAILED $pod"; exit 1; }
cd $H/from_$pod && rm -rf answers && tar -xzf out_$pod.tgz || { echo "PULL-FAILED $pod: the archive did not unpack"; exit 1; }
rm out_$pod.tgz
if [ -d answers ]; then cp -rf answers/. $H/answers/ || { echo "PULL-FAILED $pod: copy"; exit 1; }; rm -rf answers; fi
cd "$REPO" && node runpod/pod.mjs run $pod "mv -f /workspace/pull_marker.new /workspace/pull_marker && echo marker moved" 2>&1 | tail -1
cd $H/from_$pod
if [ -d sample_$pod ]; then mkdir -p $H/sample_pages && cp -f sample_$pod/* $H/sample_pages/ && rm -rf sample_$pod; fi
cat $H/from_vlm-*/index.jsonl 2>/dev/null | python -c "
import sys, json
rows = {}
for l in sys.stdin:
    if l.strip():
        r = json.loads(l)
        if r['n'] not in rows or r.get('tiles'):
            rows[r['n']] = r
with open('$H/index.jsonl', 'w', encoding='utf-8', newline='\n') as f:
    for n in sorted(rows):
        f.write(json.dumps(rows[n], ensure_ascii=False) + '\n')
print('index rows', len(rows), 'rendered', sum(1 for r in rows.values() if r.get('tiles')), 'render errors', sum(1 for r in rows.values() if r.get('error')))
"
echo "PULL-OK $pod: answers on disk $(ls $H/answers | wc -l), raw $(ls $H/from_$pod/raw 2>/dev/null | wc -l), refused/errors $(cat $H/from_$pod/errors.jsonl 2>/dev/null | wc -l)"
