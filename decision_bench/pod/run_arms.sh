#!/usr/bin/env bash
# run_arms.sh <group>: one group of arms of the base-model comparison on one rented GPU (24 GB is enough).
# Encoder arms run inside Laya's own framework with the final product model's settings (soft cross-entropy, effective
# batch 64, 512/256 tokens, no gradient checkpointing); only the starting weights, or the one setting an arm is about,
# differ. Micro-batch 16 x 4 instead of 32 x 2: the same batch per update, half the memory.
#   g1  laya-ml, mmbert-raw, laya-ml-s2, mmbert-small
#   g2  laya-ml-wide, laya-ml-rlcd, thx01
#   g3  granite, laya-ml-pd (the incumbent with the page-data label policy), bge-m3
#   g5  mmbert-wide-pd     g6  mmbert-raw-s2     g3b  granite again
#   lm  qwen35-0.8b (the older text-only Qwen3-0.6B in its place if that checkpoint cannot be loaded)
#   lm2 qwen35-2b
set -o pipefail
G=${1:?group}
J=/workspace/job-bake
cd $J && . /workspace/venv/bin/activate
mkdir -p out logs
export HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false
arm() {   # arm <script> <name> <args...>
  script=$1; name=$2; shift 2
  [ -s out/$name/report.json ] && { echo "have $name"; return 0; }
  echo "$(date -u +%H:%M:%S) start $name"
  if python -u $script --arm $name --train ${TRAIN:-$J/train_25.jsonl} --eval $J/eval_rows.jsonl --out $J/out "$@" > logs/$name.log 2>&1; then
    echo "$(date -u +%H:%M:%S) $(tail -n 1 logs/$name.log)"
  else
    echo "$(date -u +%H:%M:%S) ARM-FAILED $name: $(tail -c 700 logs/$name.log | tr '\r' '\n' | tail -n 4 | tr '\n' ' ')"
  fi
}
LAYA=laya:multilingual@7b928d828b7b0e022f929d9bd2e44165aa270148
# language-model arms: 16 x 4 on a card of 30 GB or more, 8 x 8 on 24 GB (the same 64 questions per update)
MEM=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n 1)
if [ "${MEM:-0}" -ge 30000 ]; then LM_BATCH=${LM_BATCH:-16}; LM_ACCUM=${LM_ACCUM:-4}; else LM_BATCH=${LM_BATCH:-8}; LM_ACCUM=${LM_ACCUM:-8}; fi
C="--set gradient_checkpointing=0 --micro-batch 16 --grad-accum 4"
case $G in
  g1)
    arm bake_laya.py laya-ml      --base $LAYA $C
    arm bake_laya.py mmbert-raw   --base hf:jhu-clsp/mmBERT-base@c5955035435e2bf121cde7f3c8863ef52ff35d82 $C
    arm bake_laya.py laya-ml-s2   --base $LAYA $C --seed 2
    arm bake_laya.py mmbert-small --base hf:jhu-clsp/mmBERT-small@abc32620dd4f6ab06f5fbe905dc25f310618e09f $C
    ;;
  g2)
    arm bake_laya.py laya-ml-wide --base $LAYA --set gradient_checkpointing=0 --micro-batch 8 --grad-accum 8 --max-len 1024 --head-max-len 512 --eval-max-len 1024
    arm bake_laya.py laya-ml-rlcd --base $LAYA $C --loss rlcd
    arm bake_laya.py thx01        --base hub:doofz/THX-01@b323afcef149f9288a9d0daef4badd67b9b87c61 $C
    ;;
  g3)
    arm bake_laya.py granite      --base hf:ibm-granite/granite-embedding-311m-multilingual-r2@44399559930365213510b1ee2eb15ded83374f0e $C
    # not a base-model arm: the incumbent on the same rows with one label policy changed (decision_bench/relabel_pagedata.py)
    TRAIN=$J/train_25_pd.jsonl arm bake_laya.py laya-ml-pd --base $LAYA $C
    arm bake_laya.py bge-m3       --base hf:BAAI/bge-m3@5617a9f61b028005a4858fdac845db406aefb181 --set gradient_checkpointing=0 --micro-batch 8 --grad-accum 8
    ;;
  g3b)   # the Granite arm again after the tokenizer mapping fix (it stopped at once in g3)
    arm bake_laya.py granite      --base hf:ibm-granite/granite-embedding-311m-multilingual-r2@44399559930365213510b1ee2eb15ded83374f0e $C
    ;;
  g5)    # the three small gains together: plain mmBERT-base, the wide option budget, the page-data label policy
    TRAIN=$J/train_25_pd.jsonl arm bake_laya.py mmbert-wide-pd --base hf:jhu-clsp/mmBERT-base@c5955035435e2bf121cde7f3c8863ef52ff35d82 --set gradient_checkpointing=0 --micro-batch 8 --grad-accum 8 --max-len 1024 --head-max-len 512 --eval-max-len 1024
    ;;
  g6)    # a second seed of the plain encoder: how much of its lead over the Laya checkpoint is the seed
    arm bake_laya.py mmbert-raw-s2 --base hf:jhu-clsp/mmBERT-base@c5955035435e2bf121cde7f3c8863ef52ff35d82 $C --seed 2
    ;;
  g7)    # the larger encoder with the wide option budget and the page-data label policy
    TRAIN=$J/train_25_pd.jsonl arm bake_laya.py bge-m3-wide-pd --base hf:BAAI/bge-m3@5617a9f61b028005a4858fdac845db406aefb181 --set gradient_checkpointing=0 --micro-batch 4 --grad-accum 16 --max-len 1024 --head-max-len 512 --eval-max-len 1024
    ;;
  lm)
    arm bake_lm.py qwen35-0.8b --model Qwen/Qwen3.5-0.8B-Base --revision dc7cdfe2ee4154fa7e30f5b51ca41bfa40174e68 --epochs 2 --batch $LM_BATCH --grad-accum $LM_ACCUM --lr 2e-5 --max-len 1536
    [ -s out/qwen35-0.8b/report.json ] || arm bake_lm.py qwen3-0.6b --model Qwen/Qwen3-0.6B --revision c1899de289a04d12100db370d81485cdf75e47ca --epochs 2 --batch $LM_BATCH --grad-accum $LM_ACCUM --lr 2e-5 --max-len 1536
    ;;
  lm2)
    arm bake_lm.py qwen35-2b --model Qwen/Qwen3.5-2B-Base --revision b1485b2fa6dfa1287294f269f5fb618e03d52d7c --epochs 1 --batch 8 --grad-accum 8 --lr 1e-5 --max-len 1536
    ;;
  *) echo "unknown group $G"; exit 2 ;;
esac
echo "$(date -u +%H:%M:%S) ALL-ARMS-DONE"
