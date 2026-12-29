# Python

```bash
pip install extractai
```

This is a small client without dependencies. It talks to the extractAI service, so start that first, with
[`extractai serve`](http-api.md) or with [Docker](docker.md).

## Read a page

```python
from extractai import ExtractAI

ai = ExtractAI()
page = ai.parse("https://aiwebscraping.com/samples/product/")

page.url                   # the page's address, after redirects
page.type                  # "product"
page["price"]              # 89.95
page.get("brand", "?")     # "Lumavik", or "?" when the page doesn't say
page.data                  # all fields, as a dict
page.confidence["price"]   # 0.99
```

A list page has `page["items"]`, a list of dicts, and one confidence for all of them. A page of reviews has `page["reviews"]`.

## Use HTML you already have

```python
page = ai.parse("https://shop.example.com/products/desk-lamp", html=html)
```

Nothing is downloaded then. Give the page's real address: it completes links and pictures, and it helps to recognize the page
type.

## Read many pages

```python
urls = ["https://shop.example.com/products/desk-lamp", "https://shop.example.com/products/oak-chair"]

for page in ai.parse_many(urls, type="product"):
    if page.error:
        print(page.url, "failed:", page.error.message)
    else:
        print(page.url, page["title"], page["price"])
```

`parse_many` keeps four requests going at once (`workers=4`) and returns the pages in your order. One bad page does not
stop the rest.

Straight into pandas:

```python
import pandas as pd

table = pd.DataFrame({"url": page.url, **page.data} for page in ai.parse_many(urls))
```

## Options

`parse` and `parse_many` take the settings of the [HTTP API](http-api.md#what-you-can-send):

```python
page = ai.parse(url, type="product", render=True, country="us")
```

## Errors

```python
from extractai import ExtractAI, ExtractAIError

try:
    page = ai.parse(url)
except ExtractAIError as e:
    print(e.code)       # "blocked"
    print(e.message)    # "the site refused a plain request (HTTP 403)"
    print(e.hint)       # what to do about it
```

All codes are listed under [Errors](http-api.md#errors). Three come from the client itself: `unreachable` when no service
answers, `timeout` when an answer takes longer than five minutes (`ExtractAI(timeout=60)` changes that), and `http_502` or
another number when a proxy in between answered instead of extractAI.

## The service runs somewhere else

```python
ai = ExtractAI("http://10.0.0.5:8080", api_key="...")
```

Or set `EXTRACTAI_URL` and `EXTRACTAI_API_KEY` in the environment and leave the code alone.

## With asyncio

The client is synchronous. In async code, run it in a thread:

```python
page = await asyncio.to_thread(ai.parse, url)
```
