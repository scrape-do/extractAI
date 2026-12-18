# Task queues: Celery, RQ, BullMQ

> **Tested here:** [examples/queues/celery_tasks.py](examples/queues/celery_tasks.py) with a real Celery worker
> (Celery 5.7, `--pool=solo`) on Kombu's filesystem transport, against a local service (article model, CPU): three
> pages parsed, a bad page type returned as an error record, and the retry path raised when the service was down. The
> job functions of [rq_jobs.py](examples/queues/rq_jobs.py) and [bullmq_worker.mjs](examples/queues/bullmq_worker.mjs)
> were run on their own. **Not run here:** Redis or RabbitMQ brokers, an RQ worker (RQ needs `fork`, so not on Windows),
> a BullMQ worker.

The scraper enqueues pages; workers send them to extractAI and store the records. The queue absorbs bursts, retries
the errors worth retrying, and keeps the number of calls per service process small.

## What this setup looks like

```
 crawlers ── enqueue {url, page_type, html or its storage key} ──► Redis / RabbitMQ
                                                                       │
                               workers (concurrency = 1-2 per service process) ── POST /v1/parse ──► extractAI
                                                                       │
                                                  records ──► result store or your database
```

## Prerequisites

| Need | Detail |
|---|---|
| A broker | Redis or RabbitMQ (Celery), Redis (RQ, BullMQ) |
| A running service per page type | [single-server.md](single-server.md), [docker.md](docker.md), [kubernetes.md](kubernetes.md) |
| The client | [scrape_ai_client.py](examples/scrape_ai_client.py) or [scrape-ai-client.mjs](examples/scrape-ai-client.mjs) next to the worker code |

## Steps

1. Copy the task module ([celery_tasks.py](examples/queues/celery_tasks.py), [rq_jobs.py](examples/queues/rq_jobs.py)
   or [bullmq_worker.mjs](examples/queues/bullmq_worker.mjs)) and the client into the worker's code.
2. Set the broker (`CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, or `REDIS_URL`) and `SCRAPE_AI_URL` / `SCRAPE_AI_ENDPOINTS`.
3. Start the workers with low concurrency: `celery -A celery_tasks worker --concurrency 2 --prefetch-multiplier 1`,
   `rq worker scrape-ai`, or `node bullmq_worker.mjs`.
4. Enqueue from the crawler: `parse_page.delay(url, html, "news_article")` (Celery),
   `q.enqueue(parse_page, url, html, "news_article", retry=Retry(...))` (RQ),
   `queue.add("page", {url, html, pageType}, {attempts: 5, backoff: {...}})` (BullMQ).
5. Large pages: store the HTML (object storage, a shared disk) and enqueue its key; load it in the task.

## Glue code

Celery ([examples/queues/celery_tasks.py](examples/queues/celery_tasks.py)): the client does not retry, Celery does:

```python
ai = Client(retries=0)          # Celery does the retrying, with the task's own backoff


class Retryable(Exception):
    pass


@app.task(bind=True, autoretry_for=(Retryable,), retry_backoff=5, retry_backoff_max=120, max_retries=5)
def parse_page(self, url, html, page_type):
    try:
        return record(ai.parse(html, url, page_type), url)
    except ScrapeAIError as e:
        if e.retryable:          # service loading, busy gateway, connection refused
            raise Retryable(str(e)) from e
        return {"url": url, "page_type": page_type, "error": str(e)}    # 400, 413, 500: retrying will not help
```

BullMQ ([examples/queues/bullmq_worker.mjs](examples/queues/bullmq_worker.mjs)):

```js
export async function processPage(job) {
  const { url, html, pageType } = job.data;
  try {
    return record(await ai.parse(html, url, pageType), url);
  } catch (e) {
    if (e.retryable) throw e;
    return { url, page_type: pageType, error: e.message };   // 400, 413, 500: retrying will not help
  }
}
```

RQ is the same as BullMQ: [rq_jobs.py](examples/queues/rq_jobs.py) raises only on errors worth retrying, and RQ's
`Retry(max=5, interval=[...])` does the rest.

## Configuration

| Setting | Default | What |
|---|---|---|
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | `redis://localhost:6379/0`, `/1` | Celery's broker and result store |
| `REDIS_URL` | `redis://localhost:6379` | BullMQ (RQ takes `--url`) |
| worker concurrency | 2 | about one or two per service process behind the URL |
| `worker_prefetch_multiplier` | 1 | a worker holds one page at a time (set in `celery_tasks.py`) |
| `task_acks_late` | true | a page whose worker died is handed out again (set in `celery_tasks.py`) |
| `SCRAPE_AI_URL`, `SCRAPE_AI_ENDPOINTS`, `SCRAPE_AI_TOKEN` | [client settings](README.md#three-ways-to-use-the-repo) | where the services are |

## Scaling and cost

| Point | Detail |
|---|---|
| Workers follow services | total worker concurrency of about 1-2 x the number of service processes; more workers only wait in the services' queues |
| Queue depth is the signal | a growing queue means more service processes (or a GPU) are needed, not more workers |
| One queue per page type | lets each page type's workers follow that model's services (product on a GPU, article on CPU) |
| Broker memory | HTML in messages fills Redis fast: enqueue storage keys for anything but small pages |

## Failure handling

| Case | What the examples do |
|---|---|
| The service is loading, refuses, or a gateway answers 429 / 502 / 504 | the task raises; the queue retries it with backoff (Celery 5 tries, RQ `Retry`, BullMQ `attempts`) |
| 400 / 413 / 500 | an error record as the result; no retry: the same page gives the same answer |
| A worker dies mid-task | `task_acks_late` (Celery) hands the page out again; BullMQ marks the job stalled and retries it |
| `review` not empty | low confidence or a page-type mismatch: route such results to a review queue |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

- `parse_page.delay(...).get()` returns a record with `data.title` filled, and the worker logs `succeeded`.
- A page sent with an unknown page type comes back as a record with `error`, without retries.
