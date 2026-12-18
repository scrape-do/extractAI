# Kubernetes: CPU and GPU nodes

> **Not run here:** no cluster. [scrape-ai-cpu.yaml](examples/deploy/kubernetes/scrape-ai-cpu.yaml) and
> [scrape-ai-gpu.yaml](examples/deploy/kubernetes/scrape-ai-gpu.yaml) were validated against the Kubernetes API
> schemas (kubeconform) and written from the platform's docs: [probes](https://kubernetes.io/docs/concepts/configuration/liveness-readiness-startup-probes/),
> [GPU scheduling](https://kubernetes.io/docs/tasks/manage-gpus/scheduling-gpus/),
> [device plugins](https://kubernetes.io/docs/concepts/extend-kubernetes/compute-storage-net/device-plugins/),
> [GPU sharing](https://docs.nvidia.com/datacenter/cloud-native/gpu-operator/latest/gpu-sharing.html).
> **Tested here:** the service with the same environment outside a cluster.

One Deployment and one Service per model. The image carries its model and serving line
([Dockerfile.model](examples/deploy/docker/Dockerfile.model)), so no shared volume is needed.

## What this setup looks like

```
 namespace scrape-ai
 ├── Deployment scrape-ai-news-article (CPU nodes, 2-10 pods, HPA on CPU) ─► Service :8080 ┐
 ├── Deployment scrape-ai-event        (CPU nodes)                         ─► Service :8080 ├─◄ crawler pods,
 └── Deployment scrape-ai-product      (GPU node, nvidia.com/gpu: 1)       ─► Service :8080 ┘   queue workers
      each pod: one model, startupProbe on /healthz (10-50 s load), /data on an emptyDir
```

## Prerequisites

| Need | Detail |
|---|---|
| One image per model | built with [Dockerfile.model](examples/deploy/docker/Dockerfile.model) on `scrape-ai-minimal:cpu` or `:cuda`, pushed to your registry ([docker.md](docker.md)) |
| GPU nodes (optional) | the NVIDIA device plugin or GPU Operator, so nodes offer `nvidia.com/gpu` (GKE installs drivers for you; AKS with `--enable-managed-gpu`) |
| A secret with the tokens | `kubectl create secret generic scrape-ai-tokens --from-literal=SDOAI_API_TOKEN=... --from-literal=SDOAI_ADMIN_TOKEN=...` |
| Node memory | 3 GiB requested per CPU model pod (it stays under 2.3 GB), limit 4 GiB |

## Steps

1. Build and push one image per model (`Dockerfile.model`, [docker.md](docker.md#glue-code)).
2. Create the tokens secret (above).
3. Copy [scrape-ai-cpu.yaml](examples/deploy/kubernetes/scrape-ai-cpu.yaml) per CPU model; change the name, labels,
   image and `SDOAI_PAGE_TYPES`. Same for [scrape-ai-gpu.yaml](examples/deploy/kubernetes/scrape-ai-gpu.yaml).
4. `kubectl apply -f scrape-ai-cpu.yaml`; `kubectl rollout status deploy/scrape-ai-news-article`.
5. Check one: `kubectl port-forward svc/scrape-ai-news-article 8081:8080`, then
   `python docs/stacks/examples/check_service.py --url http://127.0.0.1:8081 --page-type news_article`.
6. Give the crawlers `SCRAPE_AI_ENDPOINTS=news_article=http://scrape-ai-news-article:8080,ecommerce_product=http://scrape-ai-product:8080`.

## Glue code

The container of [scrape-ai-cpu.yaml](examples/deploy/kubernetes/scrape-ai-cpu.yaml):

```yaml
      containers:
        - name: model
          image: registry.example.com/scrape-ai-news-article:cpu
          ports:
            - {name: http, containerPort: 8080}
          env:
            - {name: SDOAI_PAGE_TYPES, value: news_article}
            - {name: SDOAI_AUTOPARSER, value: "0"}      # replicas: tier 1 only (tier 2 keeps its state per process)
            - {name: SDOAI_TORCH_THREADS, value: "4"}   # match the CPU request
          envFrom:
            - secretRef: {name: scrape-ai-tokens}
          resources:
            requests: {cpu: "4", memory: 3Gi}
            limits: {memory: 4Gi}
          startupProbe:                                  # the model loads in 10-50 s, longer on a CPU or a slow disk
            httpGet: {path: /healthz, port: http}
            periodSeconds: 10
            failureThreshold: 30
```

On a GPU node ([scrape-ai-gpu.yaml](examples/deploy/kubernetes/scrape-ai-gpu.yaml)) the differences are
`SDOAI_DEVICE=cuda`, `limits: {memory: 5Gi, nvidia.com/gpu: 1}`, and a nodeSelector and toleration for GPU nodes
(on GKE: `cloud.google.com/gke-accelerator: nvidia-l4`).

The serving line is inside the image. To keep it outside instead, make a ConfigMap from the env file and use
`envFrom: [{configMapRef: {name: ...}}]`; `kubectl create configmap --from-env-file` keeps quotes as part of the
value, so write the file on Linux, where `serve.py env` adds no quotes.

## Configuration

| Variable | Default | What |
|---|---|---|
| `SDOAI_PAGE_TYPES` | every page type | the one page type the pod loads |
| `SDOAI_AUTOPARSER` | 1 | 0 for replicated Deployments: tier 2 keeps per-site parsers in a per-process SQLite (one shared store is not built yet) |
| `SDOAI_TORCH_THREADS` | every core the container sees | match the CPU request |
| `SDOAI_DEVICE` | `cpu` / `cuda` from the image | |
| `SDOAI_API_TOKEN`, `SDOAI_ADMIN_TOKEN` | from the secret | the pods listen on 0.0.0.0 |

## Scaling and cost

| Point | Detail |
|---|---|
| Scale by pods | one pod parses one page at a time; the HPA in the CPU example scales 2-10 pods at 70% CPU |
| GPU pods | a whole GPU per pod unless the cluster shares GPUs (NVIDIA time-slicing: several pods on one GPU, no memory isolation). One model uses about 1.3 GB of GPU memory, so sharing pays off |
| Cold start | image pull plus 5-23 s of model load; keep `minReplicas` at 1 or more for waiting clients |
| Which pages on which nodes | CPU pods for article to job pages; GPU pods for product and list pages ([sizing](README.md#sizing)) |
| Tier 2 per-site parsers | run them as one replica with a persistent volume on `/data`, apart from the replicated tier-1 Deployments |

## Failure handling

| Case | What to do |
|---|---|
| The pod restarts during load | the startupProbe allows 300 s (30 x 10 s); raise `failureThreshold` for slow image pulls or disks |
| `OOMKilled` | raise the memory limit (a hot reload needs one more model's memory), or roll pods instead of reloading |
| GPU pod `Pending` | no node offers `nvidia.com/gpu`: install the device plugin, check the nodeSelector and taint |
| Requests time out at the Service | more calls in flight than pods: scale out, or lower the callers' concurrency |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

`kubectl get pods -l app=scrape-ai` shows every pod `Running` and `1/1` ready, and `check_service.py` through a
port-forward ends with `OK`.
