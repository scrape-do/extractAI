# Jobs and queues

## cron

Every morning at six, read a list of links into a new CSV file:

```
0 6 * * * $HOME/.local/bin/extractai parse $HOME/links.txt --out $HOME/prices-$(date +\%F).csv
```

Add it with `crontab -e`. The backslash belongs there: in a crontab a bare `%` ends the command.

## Celery

```python
from celery import Celery
from extractai import ExtractAI, ExtractAIError

app = Celery("pages", broker="redis://localhost:6379/0", backend="redis://localhost:6379/0")
ai = ExtractAI()


@app.task(bind=True, max_retries=3)
def read_page(self, url):
    try:
        return ai.parse(url).to_dict()
    except ExtractAIError as e:
        if e.code in ("busy", "timeout", "unreachable", "fetch_failed"):    # worth another try
            raise self.retry(countdown=30)
        return {"url": url, "error": e.code}
```

Start `extractai serve` and the workers, then queue pages from your code with `read_page.delay(url)`:

```bash
celery -A pages worker --concurrency 4
```

All workers share the one service, so the models are in memory once and not once per worker.

## Airflow

```python
import pendulum
from airflow.sdk import dag, task


@dag(schedule="@daily", start_date=pendulum.datetime(2026, 1, 1), catchup=False)
def read_prices():
    @task
    def links() -> list[str]:
        return ["https://aiwebscraping.com/samples/product/"]      # from your database, for example

    @task(retries=2)
    def read(url: str) -> dict:
        from extractai import ExtractAI
        return ExtractAI("http://127.0.0.1:8080").parse(url, type="product").to_dict()

    @task
    def save(pages: list[dict]) -> None:
        for page in pages:
            print(page["data"]["title"], page["data"]["price"])

    save(read.expand(url=links()))


read_prices()
```

Airflow needs only the client: `pip install extractai`. Run the service next to it, for example with
[Docker](../docker.md), and use its address.
