# Using the models: install, parse a page, parse many, read the output

From a clean checkout to JSON in under an hour: the downloads (about 7 GB of packs, 1-4 GB of Python packages) and the
pack install (one to two minutes a pack: a sha256 check and the extraction of 650 MB) take most of it. Everything below runs from the repo root on
Windows, macOS or Linux. `python` means the venv's Python (`.venv\Scripts\python.exe` on Windows, `.venv/bin/python`
elsewhere). Nothing here needs an API key; fetching URLs through Scrape.do needs its token (section 6).

## 1. What you need

| | Minimum | Notes |
|---|---|---|
| Python | 3.13 | the versions in `requirements.txt` were installed and tested on 3.13.5 |
| Disk | about 8 GB for the twelve model packs (650 MB each zipped, 680 MB unpacked), plus the venv (1 GB with CPU torch, 4 GB with CUDA torch) | the zips can be deleted after install |
| Memory | about 2.3 GB per model process on a CPU | one model per process (section 8) |
| GPU | optional: any NVIDIA card with CUDA 13 drivers; 1.3 GB of GPU memory per model | on a CPU a page takes 0.04 to 5 s, on an RTX 3060 0.01 to 0.3 s |

## 2. Install the code

```
python3.13 -m venv .venv                     # Windows: py -3.13 -m venv .venv
python -m pip install --upgrade pip
python -m pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cpu       # CPU
#   or, on an NVIDIA GPU:  python -m pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cu130
python -m pip install -r requirements.txt
python -c "import torch, laya; print(torch.__version__, torch.cuda.is_available())"
```

The last line prints `2.14.1+cpu False` (or `2.14.1+cu130 True` with CUDA torch on a GPU; `+cu130 False` when the GPU
is hidden). `minimal/` has hash-pinned requirement
files for production installs (`minimal/README.md`, Setup).

## 3. Get the model packs

Each model is one zip, `extractai-model-<model id>.zip`, about 650 MB, listed with its sha256 in
`addons/manifest.json`. They are the assets of the release `models-2026-12`:

```
gh release download models-2026-12 --repo scrape-do/extractAI --pattern "extractai-model-*.zip" --dir packs
```

If you were given the zips another way, put them in one folder; nothing else changes. Which pack holds which model:
[MODELS.md](MODELS.md).

## 4. Install the packs

Choose a folder with about 8 GB free and name it in `SCRAPE_AI_MODELS` (in the environment, or in a `.env` file at
the repo root: copy `.env.example` and add the line `SCRAPE_AI_MODELS=<folder>`). There is no default.

```
export SCRAPE_AI_MODELS=$HOME/extractai-models         # PowerShell: $env:SCRAPE_AI_MODELS = "$HOME\extractai-models"
python scripts/addons.py install packs                  # every pack zip in the folder; or name zips one by one
python scripts/addons.py check
python scripts/serve.py check --hash
```

`install` checks each zip's sha256 against `addons/manifest.json` before it extracts anything, refuses a zip it does
not know or one that does not fit on the disk, and prints two lines per pack: `[3/12] extractai-model-event:
checking sha256 of 649.3 MB ...`, then `extractai-model-event: sha256 ok, 11 files: models/ -> <your folder>` (11 files:
the model's 10, `LICENSE` and `NOTICE` among them, and its `SHA256SUMS`; list pages 19, reviews 7). `check` lists every pack in `addons/manifest.json`:
the twelve model packs show `installed`. `serve.py check --hash` re-hashes every model file against its folder's
`SHA256SUMS` and prints `ok` per model.

Each model lands in `<SCRAPE_AI_MODELS>/<page type>/<arm>/` (folders are named by page type, so the `business` model
is in `local_business/`; [MODELS.md](MODELS.md) maps ids to page types): the model files, `SHA256SUMS`, `CARD.md` (how it was
trained and measured) and `SERVING.md` (its serving line). `python scripts/serve.py list` shows the twelve models and
which are installed.

## 5. Parse one page

A made-up product page ships with the repo:

```
python scripts/serve.py parse product minimal/smoke/ecommerce_product.html --url https://shop.example.com/products/trailrunner-2
```

It prints one JSON line (wrapped here):

```json
{"model": "product", "url": "https://shop.example.com/products/trailrunner-2", "file": "minimal/smoke/ecommerce_product.html",
 "page_type": "ecommerce_product",
 "data": {"description": "A light trail running shoe with a grippy outsole.",
          "image": "https://shop.example.com/images/trailrunner-2-blue.jpg", "breadcrumbs": ["Home", "Shoes"],
          "title": "Trailrunner 2 Running Shoe", "price": 129, "original_price": null, "rating": 4.6, "review_count": 128,
          "brand": "Northpeak", "sku": "TR2-BLU-42", "in_stock": true, "currency": "USD"},
 "source": {"description": "structured", "image": "structured", "breadcrumbs": "page", "title": "laya:0.99",
            "price": "laya:1.00", "original_price": "laya:none", "rating": "laya:0.97", "review_count": "laya:0.97",
            "brand": "laya:0.98", "sku": "laya:1.00", "in_stock": "laya:1.00", "currency": "agree:0.97"},
 "confidence": {"description": 1.0, "image": 1.0, "breadcrumbs": 1.0, "title": 0.99, "price": 1.0, "original_price": null,
                "rating": 0.97, "review_count": 0.97, "brand": 0.98, "sku": 1.0, "in_stock": 1.0, "currency": 0.97},
 "ms": 4651}
```

and, on standard error, `product: 1 pages, model load 6.1 s` (a CPU; 14 s in all with Python's start; the first read
of a model from a slow or busy disk can take a minute). `--url`
matters: the address feeds the site's currency, the router's list cue and a few readers. Without it a placeholder
address is used.

| Output key | Meaning |
|---|---|
| `data` | the value of every field of the page type (`null` when the page has none or the model left it empty) |
| `source` | where each value came from: `structured` (the page's own data), `laya:<p>` (the model, p its probability), `agree:<c>` (the page's data and the model agree), `page`, `only-candidate`, a rule's name |
| `confidence` | per field, from its source: the model's probability, 0.97 when the page's data and the model agree, 1.0 for the page's own data (the HTTP service computes it the same way) |
| `ms` | parse time, HTML in memory to values |
| `error` | only when the page failed (the batch goes on) |

## 6. Parse many pages

```
python scripts/serve.py parse event event_pages/ --out events.jsonl                # every .html, .htm, .html.gz in a folder
python scripts/serve.py parse job_posting --list pages.tsv --out jobs.jsonl          # lines: <url><TAB><file>, or {"url", "file"}
python scripts/serve.py parse news_article https://example.com/ --fetch direct     # fetch the URL from this machine
python scripts/serve.py parse product <urls...> --fetch scrapedo [--render]         # fetch through the Scrape.do API
```

`--fetch scrapedo` reads `SCRAPE_DO_TOKEN` from the environment or `.env` and never prints it; `--render` asks
Scrape.do to render the page in a browser first (pages built by script). One line per page in `--out` (JSON lines),
written as each page finishes; a page that fails gets an `error` and the batch goes on.

Send each model pages of its own type: a model reads any page as its type and answers with what it finds (the product
model on a list page returns some list item's values). For mixed or unknown pages use `auto`.

**Page type unknown?** `auto` runs the router first (one process), then each page type's model in its own process:

```
python scripts/serve.py parse auto pages/ --out mixed.jsonl
```

Each page gets a router line (`router_class`, `confidence`, `model_for_page`) and, when a model with a pack serves
its class, a second line from that model. Pages the router calls `none` get only the router line.

**Reviews** are read by their own model: `python scripts/serve.py parse reviews page.html --url <address>` gives
`data.reviews` (author, rating, date, text per review) and `data.source` (`markup` when the page's own review data
answered, `model` when the reader did). Send pages that show reviews: on a page without any, the reader can return
other repeated blocks (navigation items) as reviews.

## 7. Options

| Flag | What it does |
|---|---|
| `--device cpu` / `cuda` / `auto` | where the model runs (default: torch's choice) |
| `--threads N` | torch threads on a CPU (8 on an 8-core machine; more does not help) |
| `--alone` | the model alone: the page's structured data hidden. For evaluation; served answers read the page's data first |
| `--weights <folder>` | serve another folder with the same line (a model you trained; `--candidate` adds a model's candidate line where `models/serving.json` has one: none does since 18 Dec) |
| `--models <folder>` | the models root, instead of `SCRAPE_AI_MODELS` |

`SPEED=1` in the environment makes CPU parses up to 1.31x faster with identical values (product and real estate gain
most); it does nothing on a GPU.

Every model run prints `triton not found; flop counting will not work for triton kernels` on standard error: a
harmless torch notice on machines without Triton.

## 8. One model per process

The engine reads its switches once per process, and the models set different values of the same switches (10 or 20
options per field, two option formats, the product model's thresholds). So `serve.py` runs one model per process;
`auto` starts one process per page type. Every number in [MODELS.md](MODELS.md) was measured that way. To serve
several models behind one address, run one `minimal/` process per model ([INTEGRATE.md](INTEGRATE.md)).

## 9. When something fails

| Message | Fix |
|---|---|
| `no models folder: set SCRAPE_AI_MODELS ...` | set it (section 4) or pass `--models` |
| `... does not match the manifest ...; not extracted` | the zip is damaged or another version: download it again |
| `a model pack needs a models folder` | `install` was run without `SCRAPE_AI_MODELS` |
| `... GB to extract, ... GB free` | free disk space, or choose another folder |
| a model `BROKEN` in `serve.py check` | a file is missing or changed: install its pack again |
| `unknown model ...` | the id is one of `python scripts/serve.py list` |
| `no listing model folder at ...` | install the pack `extractai-model-list-pages` (section 4), or pass `--weights <a listing model folder>` |
| a field always `null` on your pages | the page may not show it; compare with `--alone`, and see the model's known gaps in its `CARD.md` |
