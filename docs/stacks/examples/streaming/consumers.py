"""Queue consumers: Kafka, RabbitMQ or SQS messages in, scrape-ai records out.

A message is JSON: {"url", "page_type", "html"}, or {"url", "page_type", "html_s3"} with the page in object storage
("s3://bucket/key"): pages are often larger than a queue message may be. handle() is the same for every broker;
each run_* function is that broker's usual consume loop, acknowledging a message only after its record was emitted.

    python consumers.py kafka       KAFKA_BOOTSTRAP, KAFKA_TOPIC, KAFKA_GROUP    needs confluent-kafka
    python consumers.py rabbitmq    RABBITMQ_URL, RABBITMQ_QUEUE                 needs pika
    python consumers.py sqs         SQS_QUEUE_URL                                needs boto3

Records go to standard output as JSON lines: replace emit() to write to your store. Needs scrape_ai_client.py.
"""
import json
import os
import sys

from scrape_ai_client import Client, ScrapeAIError, record

ai = Client()                    # retries inside the call: loading service, busy gateway, refused connection


def load_html(msg):
    if "html" in msg:
        return msg["html"]
    import boto3
    bucket, key = msg["html_s3"].removeprefix("s3://").split("/", 1)
    return boto3.client("s3").get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8", "replace")


def handle(body):
    """One message -> (record, retry_later). retry_later is True only when the service stayed unreachable."""
    msg = json.loads(body)
    try:
        return record(ai.parse(load_html(msg), msg["url"], msg["page_type"]), msg["url"]), False
    except ScrapeAIError as e:
        return {"url": msg.get("url"), "page_type": msg.get("page_type"), "error": str(e)}, e.retryable


def emit(rec):
    print(json.dumps(rec, ensure_ascii=False), flush=True)


def run_kafka():
    from confluent_kafka import Consumer
    c = Consumer({"bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"], "group.id": os.environ.get("KAFKA_GROUP", "scrape-ai"),
                  "enable.auto.commit": False, "auto.offset.reset": "earliest",
                  "max.poll.interval.ms": 900000})         # a parse can wait behind others: allow slow polls
    c.subscribe([os.environ.get("KAFKA_TOPIC", "pages")])
    try:
        while True:
            m = c.poll(1.0)
            if m is None or m.error():
                continue
            rec, _ = handle(m.value())     # after the client's own retries, an error record is the dead letter
            emit(rec)
            c.commit(message=m, asynchronous=False)
    finally:
        c.close()


def run_rabbitmq():
    import pika
    conn = pika.BlockingConnection(pika.URLParameters(os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost/")))
    ch = conn.channel()
    queue = os.environ.get("RABBITMQ_QUEUE", "pages")
    ch.queue_declare(queue=queue, durable=True)
    ch.basic_qos(prefetch_count=1)                         # one page in hand per consumer

    def on_message(channel, method, _props, body):
        rec, retry = handle(body)
        if retry:
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
            return
        emit(rec)
        channel.basic_ack(delivery_tag=method.delivery_tag)

    ch.basic_consume(queue=queue, on_message_callback=on_message)
    ch.start_consuming()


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


if __name__ == "__main__":
    {"kafka": run_kafka, "rabbitmq": run_rabbitmq, "sqs": run_sqs}[sys.argv[1]]()
