# One server: CPU or GPU, on-prem or a rented VM (systemd, cron)

> **Tested here:** the service started the way the unit starts it (the model's environment from
> `python scripts/serve.py env`, then `python server.py`) on a CPU, and the batch command the timer runs
> ([examples/batch.py](examples/batch.py)). **Not run here:** systemd itself (the unit files were checked for their
> sections and keys only), a GPU on Linux, cron.

The simplest production setup: the repo and the model packs on one Linux machine, one systemd service per model, a
timer (or cron) for nightly batches. Scrapers on the same box or the network call the services by port.

## What this setup looks like

```
 one Linux server  (/opt/scrape-ai: the repo + .venv; /srv/scrape-ai/models: the packs)
 ├── scrape-ai@news_article.service ── 127.0.0.1:8081 ┐
 ├── scrape-ai@event.service        ── 127.0.0.1:8082 ├─◄── your scrapers (SCRAPE_AI_ENDPOINTS)
 ├── scrape-ai@product.service      ── 127.0.0.1:8083 ┘     (a GPU, if the server has one)
 └── scrape-ai-batch.timer ─► batch.py over yesterday's stored pages ─► JSON lines next to them
```

## Prerequisites

| Need | Detail |
|---|---|
| Linux with systemd, Python 3.13 | the repo's venv: [USE.md section 2](../USE.md#2-install-the-code) |
| The model packs | installed into `/srv/scrape-ai/models` (`SCRAPE_AI_MODELS`): [USE.md sections 3-4](../USE.md#3-get-the-model-packs) |
| RAM | under 2.3 GB per model process on a CPU, plus one more model's memory during a hot reload ([sizing](README.md#sizing)) |
| A GPU (optional) | an NVIDIA card with a driver for CUDA 13 and the CUDA build of torch; 1.31 GB of GPU memory per model |

## Steps

1. Install the repo in `/opt/scrape-ai`, its venv in `/opt/scrape-ai/.venv`, the packs in `/srv/scrape-ai/models`;
   create a `scrape-ai` system user that can read both.
2. Write the models manifest: `SCRAPE_AI_MODELS=/srv/scrape-ai/models .venv/bin/python scripts/serve.py manifest`.
3. One environment file per model, with its serving line, page type and port:
   ```
   export SCRAPE_AI_MODELS=/srv/scrape-ai/models
   .venv/bin/python scripts/serve.py env news_article --format dotenv | sudo tee /etc/scrape-ai/news_article.env
   printf 'SDOAI_MODELS_DIR=/srv/scrape-ai/models\nSDOAI_PAGE_TYPES=news_article\nSDOAI_PORT=8081\nSDOAI_DEVICE=cpu\n' | sudo tee -a /etc/scrape-ai/news_article.env
   ```
4. Tokens in `/etc/scrape-ai/common.env` (mode 600): `SDOAI_API_TOKEN=...` and `SDOAI_ADMIN_TOKEN=...`
   (`python -c "import secrets; print(secrets.token_urlsafe(32))"`).
5. Copy [examples/deploy/systemd/scrape-ai@.service](examples/deploy/systemd/scrape-ai@.service) to
   `/etc/systemd/system/`, then `sudo systemctl daemon-reload && sudo systemctl enable --now scrape-ai@news_article`.
6. Check it: `python docs/stacks/examples/check_service.py --url http://127.0.0.1:8081 --page-type news_article`.
7. Nightly batches: [scrape-ai-batch.service](examples/deploy/systemd/scrape-ai-batch.service) and
   [scrape-ai-batch.timer](examples/deploy/systemd/scrape-ai-batch.timer), or one cron line (below).

## Glue code

The unit ([examples/deploy/systemd/scrape-ai@.service](examples/deploy/systemd/scrape-ai@.service)), one instance per model:

```ini
[Service]
Type=simple
User=scrape-ai
Group=scrape-ai
WorkingDirectory=/opt/scrape-ai/minimal
EnvironmentFile=/etc/scrape-ai/common.env
EnvironmentFile=/etc/scrape-ai/%i.env
Environment=PYTHONHASHSEED=0 AP_DATA_DIR=/var/lib/scrape-ai/%i
ExecStart=/opt/scrape-ai/.venv/bin/python server.py
Restart=on-failure
RestartSec=5
# a CPU process with one model stays under 2.3 GB; a hot reload loads a second copy next to it (+1.3 GB)
MemoryMax=4G
```

The same nightly batch as a cron line (`crontab -u scrape-ai -e`), for pages your crawl stored under
`/data/pages/<day>/` with a `pages.tsv` list (`url<TAB>file`):

```
30 2 * * *  cd /data/pages/$(date -d yesterday +\%F) && SCRAPE_AI_URL=http://127.0.0.1:8081 /opt/scrape-ai/.venv/bin/python /opt/scrape-ai/docs/stacks/examples/batch.py pages.tsv news_article news_article.jsonl
```

Without a running service, the batch CLI loads the model itself: `serve.py parse news_article --list pages.tsv
--out news_article.jsonl --device cpu` (5-23 s of model load per run, then the same speed).

## Configuration

| Variable | Where | Default | What |
|---|---|---|---|
| the serving line (`FORCE_TYPE`, `CAND_K`, ...) | `<model>.env` | from `serve.py env` | the model's card settings; never edit them by hand |
| `SDOAI_PAGE_TYPES` | `<model>.env` | every page type | the one page type this process loads |
| `SDOAI_PORT`, `SDOAI_HOST` | `<model>.env` | 8080, 127.0.0.1 | one port per model; keep loopback unless a gateway with TLS is in front |
| `SDOAI_DEVICE` | `<model>.env` | `auto` | `cpu`, `cuda`, `cuda:1` |
| `SDOAI_TORCH_THREADS` | `<model>.env` | every core | split the cores when several CPU models share a box |
| `SDOAI_API_TOKEN`, `SDOAI_ADMIN_TOKEN` | `common.env` | empty | without the API token anyone who reaches the port can parse |
| `SDOAI_AUTOPARSER` | `<model>.env` | 1 | 0 = `/v1/parse` only, no per-site parser builds |

## Scaling and cost

| Point | Detail |
|---|---|
| Cores | each model process uses every core it is given for one page; with several CPU models on one box, give each a share (`SDOAI_TORCH_THREADS`) |
| GPU | each model process takes 1.31 GB of GPU memory; one RTX 3060 class card (12 GB) holds several, each parsing its own page |
| What fits a CPU | article, event, business, hotel, vehicle, discussion and job pages (0.04-0.6 s a page on average); product (4.9 s) and list pages want the GPU ([sizing](README.md#sizing)) |
| `SPEED=1` | add it to a CPU model's `.env`: product 1.24x and real estate 1.31x faster, the same values |
| A second box | the same setup again, and `SCRAPE_AI_ENDPOINTS` or your load balancer in front of both |

## Failure handling

| Case | What to do |
|---|---|
| A process dies | `Restart=on-failure` starts it again; `/healthz` answers 503 until its model is loaded |
| Out of memory | `MemoryMax` stops the one process, not the box; raise it if hot reloads are used, or reload at quiet times |
| `journalctl -u scrape-ai@news_article` shows "no SDOAI_ADMIN_TOKEN" | admin routes are refused (403) until it is set; parsing is not affected |
| The batch hits a stopped service | `batch.py` writes an error record per page (after the client's retries) and the run goes on; re-run the day |
| Page types and confidence | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

`systemctl status scrape-ai@news_article` is active, `curl http://127.0.0.1:8081/healthz` answers
`{"ok":true,"load":"ready",...}`, and `check_service.py` ends with `OK`.
