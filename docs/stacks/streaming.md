# Event streams and message queues: Kafka, RabbitMQ, SQS

> **Tested here:** [examples/streaming/consumers.py](examples/streaming/consumers.py): its message handler, and the SQS
> consume loop against a local AWS stand-in (moto): one message with the HTML inline, one with the HTML in S3, one
> with a bad page type; all three deleted after their records were written. The retry flag when the service is down.
> **Not run here:** the Kafka and RabbitMQ loops (no brokers here; their code was compiled only).

Crawlers publish one message per page; consumers send each page to extractAI and acknowledge the message only after
its record was written.

## What this setup looks like

```
 crawlers ── {url, page_type, html | html_s3} ──► Kafka topic / RabbitMQ queue / SQS queue
                                                          │
                               consumers (one page in hand each) ── POST /v1/parse ──► extractAI
                                                          │
                        emit(record) ──► your store ──► then commit / ack / delete the message
```

## Prerequisites

| Need | Detail |
|---|---|
| The broker client | `confluent-kafka`, `pika` or `boto3` |
| A running service per page type | [single-server.md](single-server.md), [docker.md](docker.md), [kubernetes.md](kubernetes.md), [aws.md](aws.md) |
| Object storage for large pages | SQS takes messages up to 1 MiB, Kafka's default limit is about 1 MB: put the HTML in a bucket and send its key |
| The client | [scrape_ai_client.py](examples/scrape_ai_client.py) next to `consumers.py` |

## Steps

1. Publish one JSON message per page: `{"url", "page_type", "html"}`, or `"html_s3": "s3://bucket/key"` instead of `html`.
2. Copy `consumers.py` and the client; replace `emit()` with the write to your store.
3. Set the broker variables (below) and `SCRAPE_AI_URL` / `SCRAPE_AI_ENDPOINTS`.
4. Run one consumer per one or two service processes: `python consumers.py kafka` (or `rabbitmq`, `sqs`).
5. Watch the consumer lag (Kafka), the queue depth (RabbitMQ, SQS): it says when to add service processes.

## Glue code

The handler, the same for every broker ([examples/streaming/consumers.py](examples/streaming/consumers.py)):

```python
def handle(body):
    """One message -> (record, retry_later). retry_later is True only when the service stayed unreachable."""
    msg = json.loads(body)
    try:
        return record(ai.parse(load_html(msg), msg["url"], msg["page_type"]), msg["url"]), False
    except ScrapeAIError as e:
        return {"url": msg.get("url"), "page_type": msg.get("page_type"), "error": str(e)}, e.retryable
```

The SQS loop: a message that should be retried is not deleted, so SQS hands it out again:

```python
def run_sqs(max_messages=None):
    import boto3
    sqs, url, done = boto3.client("sqs"), os.environ["SQS_QUEUE_URL"], 0
    while max_messages is None or done < max_messages:
        got = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=1, WaitTimeSeconds=20,
                                  VisibilityTimeout=600).get("Messages", [])   # longer than a queued parse can take
        for m in got:
            rec, retry = handle(m["Body"])
            if retry:
                continue                   # not deleted: SQS hands it out again after the visibility timeout
            emit(rec)
            sqs.delete_message(QueueUrl=url, ReceiptHandle=m["ReceiptHandle"])
            done += 1
```

RabbitMQ: `basic_qos(prefetch_count=1)`, then `basic_ack` after `emit()`, or `basic_nack(requeue=True)` to retry.
Kafka: `enable.auto.commit` off and `commit()` after `emit()`; a page that still fails after the client's retries is
written as an error record (your dead letter), so one bad page never blocks a partition.

## Configuration

| Variable | Default | What |
|---|---|---|
| `KAFKA_BOOTSTRAP`, `KAFKA_TOPIC`, `KAFKA_GROUP` | -, `pages`, `scrape-ai` | Kafka consumer; `max.poll.interval.ms` is raised to 15 minutes in the example, since a parse can wait in a queue |
| `RABBITMQ_URL`, `RABBITMQ_QUEUE` | `amqp://guest:guest@localhost/`, `pages` | RabbitMQ consumer |
| `SQS_QUEUE_URL` | - | SQS consumer (AWS credentials from the usual places) |
| `SCRAPE_AI_URL`, `SCRAPE_AI_ENDPOINTS`, `SCRAPE_AI_TOKEN`, `SCRAPE_AI_RETRIES` | [client settings](README.md#three-ways-to-use-the-repo) | where the services are; the client retries before a message is given up |

## Scaling and cost

| Point | Detail |
|---|---|
| Consumers follow services | one consumer per one or two service processes; Kafka partitions cap the consumers of a group |
| One topic or queue per page type | each page type's consumers follow its model's services (product on a GPU, article on CPU) |
| Visibility and poll timeouts | longer than the worst queued parse: a CPU product page takes 4.9 s, and a call can wait behind others |
| Lag is the scaling signal | growing lag means more service processes, not more consumers |

## Failure handling

| Case | What the consumers do |
|---|---|
| The service is unreachable after the client's retries | SQS: not deleted, comes back after the visibility timeout; RabbitMQ: `nack` with requeue; Kafka: an error record, then commit |
| 400 / 413 / 500 | an error record is emitted and the message acknowledged: the same page gives the same answer |
| The HTML key is missing in storage | `load_html` raises: the consumer stops on that message; fix the producer, or catch it into an error record |
| `review` not empty | low confidence or a page-type mismatch: emit to a review topic or table |
| Pages and answers | as in [the failure table](README.md#failure-handling-every-stack) |

## You know it works when

With three messages on the queue, `python consumers.py sqs` writes three JSON lines (two with `data.title`, one with
`error` for the bad page type) and the queue's message count goes to 0.
