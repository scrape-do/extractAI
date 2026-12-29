# The engine

This page is about working below the `extractai` command: run a single model, call the engine from Python, or watch it work.
To use extractAI, start at the [docs](../README.md).

## The parts

| Folder | What it is |
|---|---|
| `extractai/` | what users touch: the command, the HTTP API, the MCP server, the Python client and the setup |
| `ai/` | the engine. It finds the candidates on a page, asks the model and checks its answers |
| `listing/` | the same for list pages and reviews |
| `models/serving.json` | the folder and the settings of each of the twelve models |
| `scripts/serve.py` | runs one model directly |
| `playground/` | a web page that shows how a page is read, step by step |
| `minimal/` | a service with one model per process, and the [parsers for single sites](site-parsers.md) |
| `training/`, `corpus_tools/`, `labelers/`, `bench/` | how the models were [trained and measured](training.md) |
| `autoparser/`, `lib/`, `server.mjs` | the first service and tools, kept for reference |

## One model per process

Each model was tuned and measured with its own settings: how many candidates it sees per field, how they are written, which
readers look for them. The engine reads these settings once, when it is imported. That is why every model runs in a process of
its own. `extractai` starts and stops these processes for you ([pool.py](../../extractai/pool.py)). When you work with the
engine directly, take care of it yourself, and never run a model with another model's settings.

## Run one model

Set `SCRAPE_AI_MODELS` to the folder with the models. After `extractai setup` that is `~/.extractai/models`.

```bash
python scripts/serve.py list                                                    # the models, and which are installed
python scripts/serve.py parse product page.html --url https://shop.example.com/products/desk-lamp
python scripts/serve.py parse event pages/ --out events.jsonl                   # a folder of HTML files
python scripts/serve.py parse job_posting --list pages.tsv --out jobs.jsonl     # lines of <address><TAB><file>
python scripts/serve.py parse auto pages/ --out mixed.jsonl                     # the detector first
```

You get one JSON object per page:

| Key | What it is |
|---|---|
| `data` | the values, `null` when the page has none |
| `source` | where each value came from: `structured` (the page's own data), `laya:0.97` (the model and its probability), `agree:0.97` (both say the same), or the name of a rule |
| `confidence` | 0 to 1 per value. 0.97 when page data and model agree, 1.0 for page data alone |
| `ms` | reading time in milliseconds |

| Option | What it does |
|---|---|
| `--device cpu` | leaves the GPU alone |
| `--threads 8` | processor threads for the model |
| `--alone` | hides the page's own data, to see what the model can do by itself |
| `--weights <folder>` | runs a model you trained with the settings of this one |

## From Python

```python
import sys
sys.path.insert(0, "scripts")
import serve

page_type = serve.apply("event", device="cpu")   # settings and weights. Must come before the import
import engine
engine.preload_specialists()                     # load the weights now, not at the first page

html = open("page.html", encoding="utf-8").read()
out = engine.parse(html, "https://example.com/events/1", memory={"site_type": page_type})
print(out["data"], out["source"])
```

- **Confidence:** `serve.confidences(out["data"], out["source"])`.
- **The detector:** `serve.apply("router")`, then `engine.router_page_type(html, url)` returns the type and how sure it is.
- **Reviews:** `serve.apply("reviews")`, then `import reviews` and `reviews.read_reviews(html, url, mode="served")`.

## The playground

A web page that shows the whole way of a page through the detector and the models: every candidate, every score, every pick.

```bash
python playground/server.py --mock     # a recorded run. Needs no models
python playground/server.py            # your installed models
```

Then open `http://127.0.0.1:8765`, paste an address and press **Parse once**.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/live-parse-dark.gif">
    <img src="../assets/live-parse-light.gif" alt="The playground reads a product page: the detector names the type, the product model fills the fields, and a table shows each value with its confidence and source" width="820">
  </picture>
</p>

More: [playground/README.md](../../playground/README.md).
