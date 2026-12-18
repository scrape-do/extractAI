#!/usr/bin/env bash
# read_line.sh <round folder> <model name> [modes] : a model of a round (<round>/models/<name>/ckpt) through the
# engine on the four design sets and the competitor pages, 1,024 tokens. The serving line is the one proposed for the
# round-v11 candidate (15 Dec 2026); TAKE and TABLE override its two refitted thresholds:
#   bash decision_bench/round/read_line.sh $SCRAPE_AI_RUN/training/2026-12-product-v12 v13-s2 "1 0"
#   TAKE=original_price=0.05,rating=0.05,review_count=0.1 TABLE=price=0.7,in_stock=0.7,brand=0.8 bash ... (the line of 27 Nov)
V=${1:?round folder}; name=${2:?model name}; modes=${3:-1 0}
cd "$(dirname "$0")/../.." || exit 1
COMMON="PRICE_CUR_EXT=1 BRAND_RANK=1 BRAND_OPTS=3 STOCK_EVIDENCE=2 MARKUP_OPTS=2 OPT_FMT=2 OPTION_FLAGS=1 LIVE_OPTS=${LIVE:-review0+codes+oldprice} BRAND_CHECK=0 READ_FIXES=sku,currency,tidy LAYA_FIELD_MIN=sku=0.05 LAYA_OPTIONAL_MIN=0"
take=${TAKE:-original_price=0.1,rating=0.3,review_count=0.1}
table=${TABLE:-in_stock=0.9,brand=0.6}
echo "LAYA_TAKE_MIN=$take LAYA_DATA_STANDS=$table modes=$modes" | tee $V/read_$name.line
LINE_OVERRIDE="$COMMON LAYA_TAKE_MIN=$take LAYA_DATA_STANDS=$table" MODES="$modes" \
  bash decision_bench/read_model.sh $name $V/models/$name/ckpt $V/read 1024
