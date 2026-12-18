# Google Cloud: Cloud Run (CPU or L4 GPU) and GKE

> **Not run here:** no Google Cloud project was used. [cloud-run.yaml](examples/deploy/gcp/cloud-run.yaml) and
> [cloud-run-gpu.yaml](examples/deploy/gcp/cloud-run-gpu.yaml) were checked as YAML and for the fields below, and
> written from the platform's docs: [Cloud Run GPUs](https://docs.cloud.google.com/run/docs/configuring/services/gpu),
> [concurrency](https://docs.cloud.google.com/run/docs/about-concurrency),
> [health checks](https://docs.cloud.google.com/run/docs/configuring/healthchecks),
> [GKE GPUs](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/gpus). **Tested here:** the service with the
> same environment outside Google Cloud.

| Part | Google Cloud service | Why |
|---|---|---|
| CPU models | Cloud Run, 4 vCPU / 4 GiB | no servers, scale by instances |
| GPU models | Cloud Run with an NVIDIA L4 (4 vCPU / 16 GiB at least) | GPUs without a cluster |
| Kubernetes | GKE with an L4 or T4 node pool | the manifests of [kubernetes.md](kubernetes.md); GKE installs the GPU drivers |
| Raw HTML and results | Cloud Storage, BigQuery | [object-storage.md](object-storage.md), [warehouses.md](warehouses.md) |
| Tokens | Secret Manager | mounted as `SDOAI_API_TOKEN` |

## What this setup looks like

```
 crawlers (Cloud Run jobs, GKE, VMs) ──► https://scrape-ai-news-article-...run.app   (CPU, 1-10 instances)
                                     └─► https://scrape-ai-product-...run.app        (L4 GPU, 1-3 instances)
      each instance: one model, at most containerConcurrency requests, the rest go to other instances
```

## Prerequisites

| Need | Detail |
|---|---|
| One image per model in Artifact Registry | [Dockerfile.model](examples/deploy/docker/Dockerfile.model) on the CPU or CUDA base ([docker.md](docker.md)) |
| A secret | `gcloud secrets create scrape-ai-api-token --data-file=-` |
| GPU quota | an L4 quota for Cloud Run in your region |

## Steps

1. Build and push the image: `docker build -f docs/stacks/examples/deploy/docker/Dockerfile.model ... -t europe-west1-docker.pkg.dev/<project>/scrape-ai/scrape-ai-news-article:cpu "$SCRAPE_AI_MODELS"`; `docker push ...`.
2. Create the token secret (above) and let the service's account read it.
3. Deploy: `gcloud run services replace cloud-run.yaml --region europe-west1` (set the image and project first).
4. GPU model: the same with [cloud-run-gpu.yaml](examples/deploy/gcp/cloud-run-gpu.yaml).
5. Keep the services private (no unauthenticated access) and call them with an identity token, or through your
   internal load balancer.
6. Check: `python docs/stacks/examples/check_service.py --url https://<service URL> --page-type news_article`
   (with `SCRAPE_AI_TOKEN` set when the API token is on).

## Glue code

The template of [cloud-run.yaml](examples/deploy/gcp/cloud-run.yaml):

```yaml
    spec:
      containerConcurrency: 2
      timeoutSeconds: 300
      containers:
        - image: europe-west1-docker.pkg.dev/my-project/scrape-ai/scrape-ai-news-article:cpu
          ports:
            - containerPort: 8080
          env:
            - {name: SDOAI_PAGE_TYPES, value: news_article}
            - {name: SDOAI_AUTOPARSER, value: "0"}
            - name: SDOAI_API_TOKEN
              valueFrom:
                secretKeyRef: {name: scrape-ai-api-token, key: latest}
          resources:
            limits: {cpu: "4", memory: 4Gi}
          startupProbe:
            httpGet: {path: /healthz, port: 8080}
            periodSeconds: 10
            failureThreshold: 30
```

The GPU service adds `nodeSelector: {run.googleapis.com/accelerator: nvidia-l4}`, `nvidia.com/gpu: "1"` with
`cpu: "4"` and `memory: 16Gi`, the annotation `run.googleapis.com/cpu-throttling: "false"` (a GPU instance keeps
its CPU allocated) and `SDOAI_DEVICE=cuda`.

## Configuration

| Setting | Value | Why |
|---|---|---|
| `containerConcurrency` | 2 (CPU), 4 (GPU) | one instance parses one page at a time; new services otherwise default to 80 per vCPU when deployed with gcloud, which would queue requests inside one instance |
| `timeoutSeconds` | 300 | room for a parse that waits behind others |
| `minScale` | 1 | 0 allows scale to zero; the first request then waits for the container start and the model load |
| `SDOAI_AUTOPARSER` | 0 | instances come and go; per-site parser state is per process |
| Container port | 8080 | the image's `SDOAI_PORT` |

## Scaling and cost

| Point | Detail |
|---|---|
| Scale by instances | Cloud Run adds instances when `containerConcurrency` is reached; `maxScale` caps the spend |
| CPU or L4 | product pages: 4.9 s on a CPU, 0.28 s on an RTX 3060 class GPU; article to job pages: 0.04-0.6 s on a CPU ([sizing](README.md#sizing)) |
| GPU billing | an L4 instance is billed while it runs (instance-based billing); keep `maxScale` low and use it for the slow page types |
| GKE | for steady volume, or many models on shared GPUs: [kubernetes.md](kubernetes.md) with nodeSelector `cloud.google.com/gke-accelerator: nvidia-l4` |

## Failure handling

| Case | What to do |
|---|---|
| The revision does not become ready | the startup probe allows 300 s (30 x 10 s); raise `failureThreshold` for a slow image pull |
| 429 from Cloud Run | `maxScale` reached and every instance full: the clients retry 429; raise `maxScale` or lower the callers' concurrency |
| Cold starts | the container start plus the 5-23 s model load: keep `minScale` at 1 or more |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

`gcloud run services describe scrape-ai-news-article --region europe-west1` shows the latest revision ready, and
`check_service.py` against its URL ends with `OK`.
