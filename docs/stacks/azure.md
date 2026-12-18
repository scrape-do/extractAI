# Azure: Container Apps (CPU or serverless GPU) and AKS

> **Not run here:** no Azure subscription was used. [containerapp.yaml](examples/deploy/azure/containerapp.yaml) was
> checked as YAML and for the fields below, and written from the platform's docs:
> [containers and limits](https://learn.microsoft.com/en-us/azure/container-apps/containers),
> [serverless GPUs](https://learn.microsoft.com/en-us/azure/container-apps/gpu-serverless-overview),
> [health probes](https://learn.microsoft.com/en-us/azure/container-apps/health-probes),
> [scaling](https://learn.microsoft.com/en-us/azure/container-apps/scale-app),
> [AKS GPUs](https://learn.microsoft.com/en-us/azure/aks/use-nvidia-gpu). **Tested here:** the service with the same
> environment outside Azure.

| Part | Azure service | Why |
|---|---|---|
| CPU models | Container Apps, 4 vCPU / 8 GiB (a workload-profiles environment) | no servers; scale by replicas |
| GPU models | Container Apps on a serverless GPU profile (`Consumption-GPU-NC8as-T4`) | a T4 without a cluster |
| Kubernetes | AKS with a GPU node pool (`Standard_NC4as_T4_v3`) | the manifests of [kubernetes.md](kubernetes.md) |
| Raw HTML and results | Blob Storage | [object-storage.md](object-storage.md) |
| Tokens | Container Apps secrets or Key Vault references | `SDOAI_API_TOKEN` |

## What this setup looks like

```
 Container Apps environment (internal ingress)
 ├── scrape-ai-news-article  (CPU, 1-10 replicas)       ┐
 ├── scrape-ai-event         (CPU)                      ├─◄── crawler apps and jobs in the same environment
 └── scrape-ai-product       (serverless GPU, T4)       ┘     https://<app>.internal.<environment domain>
```

## Prerequisites

| Need | Detail |
|---|---|
| One image per model in Azure Container Registry | [Dockerfile.model](examples/deploy/docker/Dockerfile.model) on the CPU or CUDA base ([docker.md](docker.md)) |
| A Container Apps environment | with workload profiles: a Consumption-only environment allows 2 vCPU / 4 GiB per app, which still fits one model |
| GPU quota | for serverless GPUs in your region |

## Steps

1. Build and push: `docker build -f docs/stacks/examples/deploy/docker/Dockerfile.model ... -t myregistry.azurecr.io/scrape-ai-news-article:cpu "$SCRAPE_AI_MODELS"`; `docker push ...`.
2. Create the app: `az containerapp create -n scrape-ai-news-article -g my-rg --environment my-env --yaml containerapp.yaml`.
3. GPU model: add a serverless GPU workload profile to the environment, then create the app on it with the `:cuda`
   image and `SDOAI_DEVICE=cuda`.
4. Check from an app in the same environment:
   `python docs/stacks/examples/check_service.py --url https://scrape-ai-news-article.internal.<env domain> --page-type news_article`.

## Glue code

The template of [containerapp.yaml](examples/deploy/azure/containerapp.yaml):

```yaml
  template:
    containers:
      - name: model
        image: myregistry.azurecr.io/scrape-ai-news-article:cpu
        resources:
          cpu: 4
          memory: 8Gi
        env:
          - {name: SDOAI_PAGE_TYPES, value: news_article}
          - {name: SDOAI_AUTOPARSER, value: "0"}
          - {name: SDOAI_API_TOKEN, secretRef: api-token}
        probes:
          - type: Startup
            httpGet: {path: /healthz, port: 8080}
            periodSeconds: 10
            failureThreshold: 30
          - type: Readiness
            httpGet: {path: /healthz, port: 8080}
            periodSeconds: 10
    scale:
      minReplicas: 1
      maxReplicas: 10
      rules:
        - name: http-load
          http:
            metadata:
              concurrentRequests: "2"
```

## Configuration

| Setting | Value | Why |
|---|---|---|
| `cpu` / `memory` | 4 / 8Gi (2 / 4Gi in a Consumption-only environment) | one model process stays under 2.3 GB |
| `concurrentRequests` | 2 | the HTTP scale rule adds replicas early; one replica parses one page at a time |
| `minReplicas` | 1 | 0 allows scale to zero; the first request then waits for the start and the model load |
| `SDOAI_AUTOPARSER` | 0 | replicas come and go; per-site parser state is per process |
| Ingress | internal, target port 8080 | the image's `SDOAI_PORT` |

## Scaling and cost

| Point | Detail |
|---|---|
| Scale by replicas | the HTTP rule scales on concurrent requests; `maxReplicas` caps the spend |
| CPU or T4 | product and list pages on the GPU profile; article to job pages on CPU ([sizing](README.md#sizing)) |
| AKS | for steady volume: a GPU node pool (`--enable-managed-gpu` installs the device plugin) and [kubernetes.md](kubernetes.md) |

## Failure handling

| Case | What to do |
|---|---|
| The revision stays `Activating` | the startup probe allows 300 s; a GPU profile adds no default probes, so keep these |
| Requests wait or time out | more concurrent requests than replicas can parse: raise `maxReplicas`, lower the callers' concurrency |
| Image too large for the Consumption profile | the CUDA image with a baked model is several GB: use a dedicated or GPU workload profile |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

`az containerapp revision list -n scrape-ai-news-article -g my-rg` shows the revision running and healthy, and
`check_service.py` from inside the environment ends with `OK`.
