# Model packs: the models that git does not carry

The weights are too big for git, so they ship as zip packs, listed with their sha256 in `addons/manifest.json`.
`scripts/addons.py` installs them (sha256 first, then extract), checks them and builds them.

| Release | Packs | What for |
|---|---|---|
| `models-2026-12` (this repository's release) | twelve model packs, one per model | **serving the models of 17-18 Dec 2026**: all you need with this repo |

## The model packs (release `models-2026-12`)

Each holds one model's served version only, under `models/<page type>/<arm>/`: the six checkpoint files (the
reviews model: two JSON weight files; list pages: the 14 files of a listing model folder), a fresh `SHA256SUMS` of
the folder, `CARD.md` (the model's card: weights, serving line, recipe, numbers, gaps) and `SERVING.md` (its serving
line and how to run it).

| Zip | Model | Arm | Installs to (under `SCRAPE_AI_MODELS`) | Zip | Unpacked | Files | sha256 (first 16) |
|---|---|---|---|---:|---:|---:|---|
| `extractai-model-product.zip` | `product` | pr-v21b1 | `ecommerce_product/pr-v21b1/` | 649.3 MB | 678.2 MB | 11 | `0fc9000898066d93` |
| `extractai-model-real-estate.zip` | `real-estate` | l2b-mk3-s1 | `real_estate_listing/l2b-mk3-s1/` | 649.3 MB | 678.3 MB | 11 | `8e576e9c9e92daf8` |
| `extractai-model-list-pages.zip` | `list-pages` | listing-r1 | `listing_page/listing-r1/` | 649.4 MB | 678.4 MB | 19 | `6fc309554b420481` |
| `extractai-model-news_article.zip` | `news_article` | art-drq-s1 | `news_article/art-drq-s1/` | 649.3 MB | 678.2 MB | 11 | `dea5ead084685f3a` |
| `extractai-model-job_posting.zip` | `job_posting` | job-k20-s2 | `job_posting/job-k20-s2/` | 649.3 MB | 678.2 MB | 11 | `eb9fb139b9622830` |
| `extractai-model-vehicle_listing.zip` | `vehicle_listing` | veh-p6-s1 | `vehicle_listing/veh-p6-s1/` | 649.3 MB | 678.2 MB | 11 | `215c91aa041a4e4c` |
| `extractai-model-hotel_or_travel.zip` | `hotel_or_travel` | hot-qwna-s2 | `hotel_or_travel/hot-qwna-s2/` | 649.3 MB | 678.2 MB | 11 | `d8125d68d0ba80a6` |
| `extractai-model-business.zip` | `business` | r6-b7vr-f2-s3 | `local_business/r6-b7vr-f2-s3/` | 649.3 MB | 678.2 MB | 11 | `2a192edc212758cd` |
| `extractai-model-reviews.zip` | `reviews` | p7-reviews-v3 | `reviews/p7-reviews-v3/` | 16.6 KB | 37.6 KB | 7 | `9ff57bba9af35cb4` |
| `extractai-model-event.zip` | `event` | evt-mq7-s1r | `event/evt-mq7-s1r/` | 649.3 MB | 678.2 MB | 11 | `89dc25e363bf2fb8` |
| `extractai-model-discussion.zip` | `discussion` | f-d-s1 | `discussion/f-d-s1/` | 649.3 MB | 678.2 MB | 11 | `3e1bb7ea19486df3` |
| `extractai-model-router.zip` | `router` | q-mixC-2p-s4 | `router/q-mixC-2p-s4/` | 649.3 MB | 678.2 MB | 11 | `d2ab3ca28c39e825` |

About 7.1 GB of zips, 7.5 GB installed. Full sha256 values: `addons/manifest.json`. The product pack holds pr-v21b1
since 18 Dec (it replaced pr-v19w-c). The list-pages model's weights are unchanged since 12 Nov. The models and
their scores: [docs/MODELS.md](docs/MODELS.md).

### Install

```
gh release download models-2026-12 --repo scrape-do/extractAI --pattern "extractai-model-*.zip" --dir packs
export SCRAPE_AI_MODELS=<folder with about 8 GB free>      # or a line SCRAPE_AI_MODELS=... in .env; no default
python scripts/addons.py install packs                     # every pack zip in the folder (or: packs/extractai-model-*.zip, or single zips)
python scripts/addons.py check                             # the twelve model packs: installed
python scripts/serve.py check --hash                       # every model file against its SHA256SUMS
```

`install` refuses a zip that is not in the manifest or whose sha256 differs, refuses to extract when the disk is too
small, and never writes outside the folder it was given. `--models <folder>` overrides `SCRAPE_AI_MODELS` for one
call. Then: [docs/USE.md](docs/USE.md).

## Older models and data

The October 2026 models (the generalist, prod-v5, re-elements) and the training and evaluation data are not part of
this release: the twelve model packs replace the models, and the data stays with the team that collected it
([docs/RETRAIN.md](docs/RETRAIN.md#0-what-you-can-do-with-this-repo-alone)).

## Agent instructions (copy into a task brief)

```text
Model packs (extractAI). The models are not in git; each is a zip listed in addons/manifest.json.
1. Set SCRAPE_AI_MODELS (environment or .env) to a folder with about 8 GB free. There is no default.
2. Put the extractai-model-*.zip files you need in one folder (release models-2026-12), then run
   `python scripts/addons.py install <that folder>`. It checks every sha256 against the manifest and refuses a
   mismatch. Never extract a pack by hand.
3. `python scripts/addons.py check` lists every pack; `python scripts/serve.py check --hash` re-hashes the models.
4. Smoke test: `python scripts/serve.py parse product minimal/smoke/ecommerce_product.html --url
   https://shop.example.com/products/trailrunner-2` prints a JSON line with the title "Trailrunner 2 Running Shoe".
5. Never commit pack contents: they ship as release assets.
```

## Building the packs (on the machine that holds the final weights)

```
python scripts/addons.py build --out <folder> --only extractai-model-event --final <final weights folder> --cards <cards folder> --dry-run
python scripts/addons.py build --out <folder> --only extractai-model-event --final <final weights folder> --cards <cards folder>
```

A model pack is built from `models/serving.json`: the model's `source` folder under `--final` (or
`SCRAPE_AI_FINAL`) and its card under `--cards` (or `SCRAPE_AI_CARDS`). Every file is checked against the source's
`SHA256SUMS`, `model.safetensors` against `model_sha256`; every file is scanned for the secret values of every `.env`
next to the repo and for token patterns (the build stops on any hit and never prints a value); a zip of 2 GB or more
is refused (a release asset's limit); the pack's sha256 goes into `addons/manifest.json` after each pack. A build
that stopped before it wrote the manifest: `python scripts/addons.py index --out <folder> [--only <pack> ...]` adds
the entries of the zips already in that folder.
