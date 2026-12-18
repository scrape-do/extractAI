# Docker and Docker Compose

> **Not built here** (no Docker on the machine these were written on): [examples/deploy/docker/compose.yaml](examples/deploy/docker/compose.yaml)
> was checked against the Compose specification's JSON schema, and the start command of
> [Dockerfile.model](examples/deploy/docker/Dockerfile.model) (load the serving line, then start the server) was run
> in a POSIX shell on the output of `serve.py env`. **Tested here:** the same service started outside a container
> with the same environment, and the clients against it.

Two ways, both from `minimal/`'s Dockerfiles (`Dockerfile.cpu`, `Dockerfile.cuda`): mount the installed packs
read-only into one container per model (Compose, below), or bake one model into its own image (Dockerfile.model,
for Kubernetes and the clouds).

## What this setup looks like

```
 docker compose (one host)
 ├── article  (scrape-ai-minimal:cpu, SDOAI_PAGE_TYPES=news_article) ── :8080 ─┐
 ├── event    (scrape-ai-minimal:cpu, SDOAI_PAGE_TYPES=event)        ── :8080 ─┼─◄── your scrapers in the same
 ├── product-gpu (scrape-ai-minimal:cuda, --profile gpu)             ── :8080 ─┘     network: http://article:8080
 │     each: env/<model>.env (the serving line) + secrets.env (tokens)
 └── $SCRAPE_AI_MODELS ──► /models (read-only, all containers)   named volumes ──► /data (per container)
```

## Prerequisites

| Need | Detail |
|---|---|
| Docker with Compose v2 | for the GPU service: an NVIDIA driver for CUDA 13 and the NVIDIA Container Toolkit |
| The model packs on the host | installed with `scripts/addons.py` into `SCRAPE_AI_MODELS` ([USE.md](../USE.md#4-install-the-packs)) |
| The repo on the host | to build the image and to write the env files with `scripts/serve.py` |
| Memory | under 2.3 GB per CPU model container, plus one more model's memory for a hot reload |

## Steps

1. Build the image once: `docker build -f minimal/Dockerfile.cpu -t scrape-ai-minimal:cpu minimal` (GPU:
   `Dockerfile.cuda`, tag `:cuda`). The Compose file can build it too.
2. Write the manifest and one env file per model, from the repo root:
   ```
   export SCRAPE_AI_MODELS=/srv/scrape-ai/models
   python scripts/serve.py manifest
   cd docs/stacks/examples/deploy/docker && mkdir -p env
   python ../../../../../scripts/serve.py env news_article --format dotenv > env/news_article.env
   python ../../../../../scripts/serve.py env event --format dotenv > env/event.env
   ```
3. Tokens in `secrets.env`: `SDOAI_API_TOKEN=...` and `SDOAI_ADMIN_TOKEN=...` (never commit it).
4. `docker compose up -d`, then `docker compose ps` until the services are `healthy` (the image's health check
   calls `/healthz`; the models load in 10-50 s, longer on a CPU).
5. Check one: `python docs/stacks/examples/check_service.py --url http://127.0.0.1:8081 --page-type news_article`.
6. Point your scrapers at the services: `SCRAPE_AI_ENDPOINTS=news_article=http://article:8080,event=http://event:8080`
   from containers in the same Compose project, or the `127.0.0.1:808x` ports from the host.

## Glue code

The model service in [compose.yaml](examples/deploy/docker/compose.yaml):

```yaml
  article:
    <<: *model
    env_file: [env/news_article.env, secrets.env]
    environment:
      SDOAI_PAGE_TYPES: news_article
    volumes:
      - ${SCRAPE_AI_MODELS:?set SCRAPE_AI_MODELS to the folder the packs were installed into}:/models:ro
      - article-data:/data
    ports:
      - "127.0.0.1:8081:8080"
```

One model per image ([Dockerfile.model](examples/deploy/docker/Dockerfile.model)): the model folder, the manifest
and the serving line are copied in, and the start command loads the serving line before the server starts:

```dockerfile
COPY --chown=app manifest.json /models/manifest.json
COPY --chown=app ${MODEL_FOLDER} /models/${MODEL_FOLDER}
COPY --chown=app ${ENV_FILE} /models/serving.env
ENV SDOAI_PAGE_TYPES=${PAGE_TYPE}
# the serving line's switches are read by the engine at import: load them into the environment, then start
CMD ["sh", "-c", "set -a && . /models/serving.env && set +a && exec python server.py"]
```

Build it from the models root: `docker build -f docs/stacks/examples/deploy/docker/Dockerfile.model --build-arg
PAGE_TYPE=news_article --build-arg MODEL_FOLDER=news_article/art-drq-s1 --build-arg ENV_FILE=news_article.env -t
scrape-ai-news-article:cpu "$SCRAPE_AI_MODELS"` (`MODEL_FOLDER` is the model's `folder` in `models/serving.json`).

## Configuration

| Variable | Set in | What |
|---|---|---|
| the serving line | `env/<model>.env` from `serve.py env` | the model's switches; regenerate them when `models/serving.json` changes |
| `SDOAI_PAGE_TYPES` | `environment:` | the one page type the container loads |
| `SDOAI_HOST=0.0.0.0`, `SDOAI_PORT=8080`, `SDOAI_MODELS_DIR=/models`, `AP_DATA_DIR=/data`, `PYTHONHASHSEED=0` | the Dockerfile | already set |
| `SDOAI_DEVICE` | the Dockerfile | `cpu` in `Dockerfile.cpu`, `cuda` in `Dockerfile.cuda` |
| `SDOAI_API_TOKEN`, `SDOAI_ADMIN_TOKEN` | `secrets.env` | the image listens on 0.0.0.0: without the API token anyone who reaches the port can parse |
| `mem_limit` | compose.yaml | 4g: room for a hot reload |

## Scaling and cost

| Point | Detail |
|---|---|
| More throughput | more containers of the same model (`docker compose up -d --scale event=3` without fixed host ports) behind a balancer; one container parses one page at a time |
| CPU or GPU | CPU containers for article to job pages; the `product-gpu` service for product pages (4.9 s on a CPU, 0.28 s on an RTX 3060) |
| Several models on one GPU | each container reserves the GPU with `count: 1` and uses about 1.3 GB of its memory |
| Image size | the CPU image carries torch for CPU; the CUDA image adds about 3 GB of CUDA wheels; a baked model adds 0.68 GB |
| Tier 2 (per-site parsers) | its state is SQLite in `/data`, per container: keep one container per model for tier 2, or `SDOAI_AUTOPARSER=0` when you scale out |

## Failure handling

| Case | What to do |
|---|---|
| `unhealthy` for the first minutes | the model is still loading; the health check's start period is 180 s (CPU) |
| `no manifest at /models/manifest.json` | run `serve.py manifest` on the host, into the folder you mount |
| `SHA-256 mismatch` at load | the mounted files differ from the manifest: re-run `serve.py manifest`, or reinstall the pack |
| Out of memory during a reload | raise `mem_limit`, or reload at quiet times |
| A switch is missing | the env file is stale: regenerate it with `serve.py env` after `models/serving.json` changes |
| Requests and pages | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

`docker compose ps` shows each service `healthy`, `curl http://127.0.0.1:8081/healthz` answers
`{"ok":true,"load":"ready",...}`, and `check_service.py` ends with `OK`.
