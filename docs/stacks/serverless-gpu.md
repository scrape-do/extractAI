# Serverless GPU platforms (any platform that runs a GPU container on demand)

> **Not run here:** no GPU platform was used; this page is the container contract the other guides build on
> (Cloud Run with an L4 in [google-cloud.md](google-cloud.md), Container Apps serverless GPUs in [azure.md](azure.md)).
> **Tested here:** the same image contract outside a container: environment in, `python server.py`, `/healthz` 503
> while loading then 200, `/v1/parse` answers.

Platforms that start GPU containers when requests arrive and stop them when idle all need the same four things from
a container. The minimal image gives them; this page says how to fill in each platform's form.

## What this setup looks like

```
 caller ──► platform endpoint ──► (no warm container?) start one: pull image ─► python server.py ─► load model ─► /healthz 200
                               └─► warm container: POST /v1/parse ─► one page at a time ─► fields
```

## Prerequisites

| Need | Detail |
|---|---|
| A GPU image per model | [Dockerfile.model](examples/deploy/docker/Dockerfile.model) on `scrape-ai-minimal:cuda`: the model, its manifest and its serving line inside |
| The platform's GPU | any NVIDIA GPU with a driver for CUDA 13; one model needs about 1.3 GB of GPU memory, so the smallest GPU offered is enough |
| A token | `SDOAI_API_TOKEN` as a platform secret, unless the platform puts its own auth in front |

## Steps

1. Build and push the CUDA image for the model ([docker.md](docker.md#glue-code)).
2. Fill in the platform's form with the contract below.
3. Set the per-container concurrency to a small number and the minimum instances to 1 for waiting clients.
4. Call it with `check_service.py --url <endpoint> --page-type <type>` (set `SCRAPE_AI_TOKEN` if the token is on).

## Glue code

The contract, the same on every platform:

| The platform asks for | Value |
|---|---|
| Port | 8080 (`SDOAI_PORT`); the image binds 0.0.0.0. If the platform dictates a port through `PORT`, set `SDOAI_PORT` to the same value |
| Start command | the image's own (`Dockerfile.model` loads the serving line, then `exec python server.py`) |
| Health / readiness check | `GET /healthz`: 503 while the model loads, 200 when ready |
| Startup grace | 300 s or more: image pull plus 5-23 s of model load |
| Concurrency per container | 1-4: the process parses one page at a time; more requests only queue inside it |
| GPU | 1 (`SDOAI_DEVICE=cuda`) |
| Memory | 5 GB or more of RAM (a GPU process sits at 1.9-2.3 GB, 3.8-3.9 GB during a reload) |
| Environment | `SDOAI_PAGE_TYPES` (set by `Dockerfile.model`), `SDOAI_API_TOKEN`, `SDOAI_AUTOPARSER=0` |

The client side does not change: [scrape_ai_client.py](examples/scrape_ai_client.py) with `SCRAPE_AI_URL` set to the
endpoint, and `SCRAPE_AI_TIMEOUT` long enough to cover a cold start.

## Configuration

| Variable | Value | Why |
|---|---|---|
| `SDOAI_AUTOPARSER` | 0 | containers come and go: per-site parser state would be lost with each one |
| `SCRAPE_AI_TIMEOUT` (caller) | 300 s | a request that triggers a cold start waits for the image and the model |
| `SCRAPE_AI_RETRIES` (caller) | 3 | covers 503 while loading and the platform's 429 / 502 / 504 |

## Scaling and cost

| Point | Detail |
|---|---|
| Speed on a GPU | 14-279 ms a page by type on an RTX 3060 class card; list pages 1.5 s ([sizing](README.md#sizing)) |
| Cold starts | every scale-up pays the image pull and the model load; keep one instance warm for waiting clients, scale to zero for batches |
| One model per container | several models want several endpoints (one per page type) and `SCRAPE_AI_ENDPOINTS` on the caller |
| When it pays | bursty or low volume of the slow page types (product, list pages); steady volume is cheaper on a reserved GPU ([single-server.md](single-server.md), [kubernetes.md](kubernetes.md)) |

## Failure handling

| Case | What to do |
|---|---|
| The first request times out | a cold start: raise the caller's timeout, or keep one instance warm |
| The container is restarted in a loop | the startup grace is shorter than pull plus load |
| 503 "models are still loading" | the platform routed traffic before `/healthz` was 200: point its readiness check at `/healthz` |
| CUDA not available in the container | the platform's driver is older than CUDA 13, or the CPU image was deployed |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

`check_service.py --url <endpoint> --page-type ecommerce_product` ends with `OK` twice in a row: the first run
includes the cold start, the second shows the warm time.
