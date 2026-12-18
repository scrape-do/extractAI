# models/

`serving.json` (in git) is the serving configuration of the 12 models: for each its pack, its folder, every switch
of its serving line, its card and its scores. `scripts/serve.py` reads it; `scripts/addons.py` builds the model packs
from it. Human-readable: [../docs/MODELS.md](../docs/MODELS.md).

Model weights are not in git (this folder ignores everything but this file and `serving.json`). They ship as packs
([../ADDONS.md](../ADDONS.md)) and install under the folder named by `SCRAPE_AI_MODELS`, one folder per model:

```
<SCRAPE_AI_MODELS>/
  manifest.json                       written by `python scripts/serve.py manifest` for minimal/ (its models contract)
  ecommerce_product/pr-v21b1/         model.safetensors, encoder/, tokenizer/, rl_agent_config.json,
  news_article/art-drq-s1/            train_report.json, SHA256SUMS, CARD.md, SERVING.md
  job_posting/job-k20-s2/
  vehicle_listing/veh-p6-s1/
  hotel_or_travel/hot-qwna-s2/
  local_business/r6-b7vr-f2-s3/
  event/evt-mq7-s1r/
  discussion/f-d-s1/
  real_estate_listing/l2b-mk3-s1/
  listing_page/listing-r1/            the list-page model: model.safetensors, fnet.safetensors, ranker.json, decode.json,
                                      gate.json, scorecard.json, smoke.html, encoder/, tokenizer/, SHA256SUMS, CARD.md, ...
  router/q-mixC-2p-s4/
  reviews/p7-reviews-v3/              reviews_v0.json, card_v1.json, SHA256SUMS, CARD.md, SERVING.md
```

The `<page type>/<arm>/` layout is `minimal/`'s models contract, so `SDOAI_MODELS_DIR=$SCRAPE_AI_MODELS` serves them.
