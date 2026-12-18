# AWS: ECS on Fargate, ECS or EC2 with a GPU, Lambda

> **Not run here:** no AWS account was used. [ecs-task-fargate.json](examples/deploy/aws/ecs-task-fargate.json) and
> [ecs-task-gpu.json](examples/deploy/aws/ecs-task-gpu.json) were validated against the ECS API's own request model
> (botocore, `RegisterTaskDefinition`) and written from the platform's docs:
> [Fargate task sizes](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/fargate-tasks-services.html),
> [GPUs on ECS](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ecs-gpu.html),
> [health checks](https://docs.aws.amazon.com/AmazonECS/latest/APIReference/API_HealthCheck.html),
> [EC2 GPU instances](https://docs.aws.amazon.com/ec2/latest/instancetypes/ac.html),
> [Lambda quotas](https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html). **Tested here:** the
> service with the same environment outside AWS; S3 and SQS glue against a local AWS stand-in (moto), see
> [object-storage.md](object-storage.md) and [streaming.md](streaming.md).

| Part | AWS service | Why |
|---|---|---|
| CPU models (article, event, business, hotel, vehicle, discussion, job) | ECS on Fargate | no servers; a task of 4 vCPU / 8 GB holds one model process |
| GPU models (product, list pages) | ECS on EC2 GPU instances (G4dn T4, G5 A10G, G6 L4) | Fargate has no GPUs |
| Kubernetes | EKS | the manifests of [kubernetes.md](kubernetes.md) |
| Raw HTML and results | S3 | [object-storage.md](object-storage.md) |
| Queues | SQS | [streaming.md](streaming.md) |
| Tokens | Secrets Manager | injected as `SDOAI_API_TOKEN` / `SDOAI_ADMIN_TOKEN` |

## What this setup looks like

```
 crawlers (ECS tasks, EC2, Lambda) ──► internal ALB or Service Connect
                                          ├── /news_article ─► ECS service on Fargate (image: one model, CPU)
                                          └── /product      ─► ECS service on EC2 g6/g5/g4dn (image: one model, CUDA)
 S3: raw HTML ──► batch tasks ──► S3: JSON lines / Parquet      SQS: page messages ──► consumer tasks
```

## Prerequisites

| Need | Detail |
|---|---|
| One image per model in ECR | built with [Dockerfile.model](examples/deploy/docker/Dockerfile.model) on the CPU or CUDA base ([docker.md](docker.md)) |
| An ECS cluster | Fargate for CPU; for GPU, a capacity provider of GPU instances on the ECS-optimized Amazon Linux 2023 GPU AMI |
| Two secrets | the API and admin tokens in Secrets Manager; the task execution role may read them |
| Networking | private subnets; the services reached through an internal load balancer or ECS Service Connect |

## Steps

1. Build and push the images: `docker build -f docs/stacks/examples/deploy/docker/Dockerfile.model ... -t <account>.dkr.ecr.<region>.amazonaws.com/scrape-ai-news-article:cpu "$SCRAPE_AI_MODELS"`, then `docker push`.
2. Put the tokens in Secrets Manager.
3. Register the task definition: `aws ecs register-task-definition --cli-input-json file://ecs-task-fargate.json`
   (replace the account, region, role and secret ARNs).
4. Create the service: `aws ecs create-service --cluster scrape-ai --service-name news-article --task-definition scrape-ai-news-article --desired-count 2 --launch-type FARGATE --network-configuration ...`, behind an internal target group whose health check path is `/healthz`.
5. GPU models: the same with [ecs-task-gpu.json](examples/deploy/aws/ecs-task-gpu.json) on the GPU capacity provider.
6. Check one from inside the VPC: `python docs/stacks/examples/check_service.py --url http://<internal address> --page-type news_article`.

## Glue code

The container of [ecs-task-fargate.json](examples/deploy/aws/ecs-task-fargate.json):

```json
      "environment": [
        {"name": "SDOAI_PAGE_TYPES", "value": "news_article"},
        {"name": "SDOAI_AUTOPARSER", "value": "0"},
        {"name": "SDOAI_TORCH_THREADS", "value": "4"}
      ],
      "secrets": [
        {"name": "SDOAI_API_TOKEN", "valueFrom": "arn:aws:secretsmanager:us-east-1:111122223333:secret:scrape-ai/api-token"},
        {"name": "SDOAI_ADMIN_TOKEN", "valueFrom": "arn:aws:secretsmanager:us-east-1:111122223333:secret:scrape-ai/admin-token"}
      ],
      "healthCheck": {
        "command": ["CMD-SHELL", "python -c \"import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4).status == 200 else 1)\""],
        "interval": 30,
        "timeout": 5,
        "retries": 3,
        "startPeriod": 180
      },
```

The GPU task adds `"resourceRequirements": [{"type": "GPU", "value": "1"}]` and `SDOAI_DEVICE=cuda`.

## Configuration

| Setting | Value | Why |
|---|---|---|
| Fargate task size | 4 vCPU, 8 GB | one model process stays under 2.3 GB; 4 vCPU for the parse; room for a reload |
| `SDOAI_TORCH_THREADS` | the task's vCPUs | torch would otherwise size its threads by the host |
| `SDOAI_AUTOPARSER` | 0 when the service has 2 or more tasks | per-site parser state is per process |
| `startPeriod` | 180 s (the maximum is 300) | the model loads before `/healthz` turns 200 |
| GPU instance | G6 (L4) or G4dn (T4) for one or a few models; fractional L4 sizes exist for a single 1.3 GB model | one model uses 1.31 GB of GPU memory |

## Scaling and cost

| Point | Detail |
|---|---|
| Scale by tasks | one task parses one page at a time: ECS service auto scaling on CPU, or on the queue depth when the work comes from SQS |
| CPU vs GPU | product pages: 4.9 s on a CPU, 0.28 s on an RTX 3060 class GPU; article pages: 40 ms on a CPU ([sizing](README.md#sizing)) |
| Lambda | fine for the glue (a function that fetches pages and calls the services). For the models it suits low, bursty volume of the fast CPU types only: memory up to 10,240 MB and images up to 10 GB fit one model, but standard Lambda has no GPU and each cold start pays the 5-23 s model load. GPU Lambdas need [Lambda Managed Instances](https://docs.aws.amazon.com/lambda/latest/dg/lambda-managed-instances-gpu.html) |
| Idle cost | Fargate bills per running task: keep the minimum at 1 for waiting clients, or scale batch services to 0 between runs |

## Failure handling

| Case | What to do |
|---|---|
| Tasks restart while starting | the health check's `startPeriod` is too short for the image pull plus the model load |
| GPU task stays `PROVISIONING` | no GPU instance in the capacity provider, or `ECS_ENABLE_GPU_SUPPORT` is not set on the instances |
| `OutOfMemoryError` | raise the task memory (a hot reload needs one more model's memory), or replace tasks instead of reloading |
| Timeouts at the load balancer | more requests in flight than tasks can parse: scale out, or lower the callers' concurrency |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

The ECS service shows its tasks `HEALTHY`, the target group shows them healthy on `/healthz`, and
`check_service.py` run inside the VPC ends with `OK`.
