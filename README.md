<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo/B-sdo-lockup-dark.svg">
    <img src="docs/assets/logo/B-sdo-lockup-light.svg" alt="extractAI" width="420">
  </picture>
</p>

<h3 align="center">Small AI models that read web pages into clean JSON.<br>One model per page type. No selectors, no per-call AI cost.</h3>

<p align="center">
  <a href="https://webscrapingai.com/extractai">Website</a> ·
  <a href="#see-it-run">Demo</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/guides/implementation.md">Use it</a> ·
  <a href="docs/guides/training.md">Train it</a> ·
  <a href="docs/MODELS.md">Models</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/demo-3d-dark.gif">
    <img src="docs/assets/demo-3d-light.gif" alt="The playground's 3D view plays its demo: pages are fetched, the router names each page's type, the page model picks each field, and after a site's first pages a parser is written for it" width="900">
  </picture>
  <br>
  <sub>The playground's 3D view, playing its built-in demo (three made-up shops, 4x speed). Each shape is one step.</sub>
</p>

## The problem

Every website puts its data somewhere else. So a scraper needs a parser for each site, and the parser breaks
when the site changes its layout. Large language models can read any page, but each page becomes a paid model call,
and the answer can hold a value the page never showed.

| | Per-site parsers | LLM extraction | extractAI |
|---|---|---|---|
| A site you have never seen | write a parser first | works | works |
| Cost per page | none | a paid model call | none: runs on your CPU or GPU |
| A value the page does not hold | never | can happen | no: the model picks among the page's own pieces, or none |
| Time per page | milliseconds | a model call | about 80 ms on a consumer GPU |

## What changed

Small **decision models** do not write text. They answer typed questions ("which of these options?") in one pass,
with a probability for each option. [Laya](https://github.com/NandhaKishorM/laya) is such a model, open source
(Apache-2.0).

extractAI turns a page into one question per field. The question for the price gets the price-like pieces of the page
as its options, and the model picks one of them, or none. That makes the model fast and keeps it honest: it picks
among pieces of the page, so it cannot make a value up.

There are 12 models: one for each of 11 page types, and a router that names the type. Eleven are Laya fine-tuned on
real pages, labelled by the pages' own data, written rules and an open vision model; the reviews model is a small
ranker of its own. The Laya models are about 650 MB each and run on a CPU or a consumer GPU.

| One page, from HTML to JSON (mean) | Consumer GPU (RTX 3060) | CPU (8 threads) |
|---|---:|---:|
| A page of the nine field types (900 pages; list pages take longer) | 82 ms | 987 ms |
| A page whose own markup holds the data (38% of them) | 11 ms | 13 ms |
| A site's own parser, once it is written (product and real-estate sites) | | 12 ms on one core |

## How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/how-it-works-dark.svg">
    <img src="docs/assets/how-it-works-light.svg" alt="The pipeline: URL in, fetch, router, eleven page models, options and pick, result; below it the learning loop: sample stack, parser writer, checks and the parser that takes over the site" width="900">
  </picture>
</p>

1. **Fetch.** Your scraper, or Scrape.do, gets the page's HTML.
2. **Router.** One decision names the page type: one of 11, or none.
3. **The page's own data.** Fields the page's markup carries (JSON-LD, microdata, meta tags) are read from it.
4. **The page model.** For every other field, the page's visible text gives the options and the model picks one.
5. **Result.** JSON: each field with its value, a confidence and where it came from.
6. **The parser it earns** (optional). After about 10 pages of one site, a language model writes a parser for that
   site: a JSON spec, no code, checked against the model's answers and on screenshots. The parser then serves the
   site, and the model re-checks it every K-th request (K grows from 25 to 200 while the checks pass).

## See it run

**A live run.** A real product page, fetched and read on one consumer GPU: the router says "product", the product
model fills the fields the page has, and the result table shows each value's confidence and where it came from.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/live-parse-dark.gif">
    <img src="docs/assets/live-parse-light.gif" alt="A live run in the playground: a product page URL is typed in, the 3D map lights up step by step, then the result table lists each field with its value, confidence and source" width="900">
  </picture>
</p>

**The 2D view.** The same pipeline as a flat drawing, playing the demo. Hover any part of the map to see what it is.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/demo-2d-dark.gif">
    <img src="docs/assets/demo-2d-light.gif" alt="The playground's 2D view plays the demo: requests flow from the router through the page models; sample pages stack up, a parser is written, checked and then serves the site" width="900">
  </picture>
</p>

The playground runs on your machine: `python playground/server.py --mock` plays the demo with no models and no keys.
[Run it live](docs/guides/implementation.md#the-playground).

## The 12 models

Scores are from sets of new sites, drawn before the model they judge existed and read once. They are as served: the
page's own structured data first, the model for every field the page's data lacks. Where our answer and a
commercial AI scraping API's answer differ, two or more blind AI judges decide which is right.

| Model | Reads | Right on new sites | A commercial API, same pages |
|---|---|---|---|
| `product` | a product page of any shop, any language | 93.9% (60 shops) | 94.9% |
| `real-estate` | one home for sale or rent | 91.8% (10 portals) | 95.9% |
| `list-pages` | search, category and results pages, entry by entry | 27 of 36 pages fully right; titles 85.8%, prices 92.5% | 27 of 36; titles 87.9%, prices 83.5% |
| `news_article` | a news story or blog post | 117 of 119 values (40 sites) | 117 of 119 |
| `job_posting` | one job ad | 96.2% (40 sites) | 93.5% |
| `vehicle_listing` | one car or vehicle for sale | 93.3% (40 sites)¹ | 87.7% |
| `hotel_or_travel` | a hotel or place to stay | 95.7% (40 sites) | 89.9% |
| `business` | a restaurant, shop or service | 93.7% (40 sites) | 92.9% |
| `reviews` | every review on a page | 1,836 reviews found on 60 pages; author 100%, date 98.5%² | 962 found; 87.5%, 88.6% |
| `event` | one event | 92.7% (40 sites) | 98.4% |
| `discussion` | a forum thread or question | 96.2% (40 sites) | 82.9% |
| `router` | any page: which of the 11 types it is, or none | 93.9% (787 judged pages of 793 sites) | no page type |

Ahead on 6 models, level on 2, behind on 3. ¹ 2.1 behind if the 12 values the judges split on count as wrong.
² With the pages' review markup hidden: 1,713 found against 962, dates 50.0% against 61.5%. The fields of each model,
every denominator and the known gaps: [docs/MODELS.md](docs/MODELS.md).

## Quick start

Python 3.13. Disk: 7.5 GB for the twelve installed models, plus 7.1 GB for their zips while you install (delete the
zips after). Tested on Windows 10; not yet on Linux or macOS.

```bash
git clone https://github.com/scrape-do/extractAI && cd extractAI
python3.13 -m venv .venv && source .venv/bin/activate     # Windows: py -3.13 -m venv .venv; .venv\Scripts\activate
pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cpu   # NVIDIA GPU: .../whl/cu130
pip install -r requirements.txt

# the models ship as release packs (zip + sha256), not in git: GitHub CLI, or the Releases page
gh release download models-2026-12 --repo scrape-do/extractAI --pattern "extractai-model-*.zip" --dir packs
export SCRAPE_AI_MODELS=$HOME/extractai-models               # PowerShell: $env:SCRAPE_AI_MODELS = "$HOME\extractai-models"
python scripts/addons.py install packs/extractai-model-*.zip

# parse a page (a made-up shop page that ships with the repo)
python scripts/serve.py parse product minimal/smoke/ecommerce_product.html --url https://shop.example.com/products/trailrunner-2
```

You get one JSON line: `"title": "Trailrunner 2 Running Shoe"`, `"price": 129`, `"currency": "USD"` and the other
fields, each with its source and confidence. Next: a folder of pages, the router (`auto`), the HTTP service, your
own stack. All in the [implementation guide](docs/guides/implementation.md).

## Guides

| I want to | Read |
|---|---|
| Use the models: one page, a folder, the HTTP service, the playground | [Implementation guide](docs/guides/implementation.md) |
| Fit it into my stack: Scrapy, browsers, Node, queues, Docker, Kubernetes, the clouds, databases, MCP | [Setup guides for your stack](docs/stacks/README.md) |
| Train a model further, or a new page type | [Training guide](docs/guides/training.md) |
| Find a file, a script or a switch | [Reference](docs/guides/reference.md) |
| See each model's fields, scores and serving settings | [The 12 models](docs/MODELS.md) |
| Let an AI agent work in this repo | [AGENTS.md](AGENTS.md) |
| Read the whole story: how the models were built and measured | [webscrapingai.com/extractai](https://webscrapingai.com/extractai) |

## Built on

[Laya](https://github.com/NandhaKishorM/laya) (decision models and their trainer, Apache-2.0) and
[mmBERT](https://huggingface.co/jhu-clsp/mmBERT-base) (the multilingual encoder under every Laya model). Built by
[Scrape.do](https://scrape.do), the web scraping API, to read the pages it fetches.

## License

Apache-2.0: [LICENSE](LICENSE). The model weights in the release packs are fine-tuned from mmBERT-base (MIT); [NOTICE](NOTICE) has the credits.
