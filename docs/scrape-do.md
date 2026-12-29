# Opening pages with Scrape.do

extractAI reads HTML. Before it can read a page, somebody has to open it, and there are three ways:

| Who opens the page | Good for | What you need |
|---|---|---|
| **Scrape.do** | shops and other sites that block bots, pages built by JavaScript, prices that depend on the country | a free token |
| **Your computer** | sites that are open to everyone, such as blogs and news | nothing |
| **You** | pages you already have, from your own crawler, browser or files | nothing |

[Scrape.do](https://scrape.do) is a web scraping API from the team that makes extractAI. You give it an address and it
returns the page, using other addresses, browsers and new tries where a site needs them. extractAI has it built in, and it
works just as well without it.

## Connect it

1. [Sign up](https://dashboard.scrape.do/signup). The free plan has 1,000 credits a month and asks for no card.
2. Run this and paste your token:

   ```bash
   extractai token
   ```

That's all. From now on extractAI opens every address through Scrape.do. With Docker or on a server, set the environment
variable `SCRAPE_DO_TOKEN` instead.

The token stays in `~/.extractai/.env` on your computer, readable only by you, and is sent to Scrape.do and nobody else.

## What happens when you ask for a page

1. extractAI asks Scrape.do for the page in the cheapest way.
2. If the site refuses, it asks once more through a residential address: the internet connection of a home, which sites treat
   like any other visitor.
3. The page comes back, and the models on your computer read it.

Scrape.do sees the address and the page. The values stay on your computer, and extractAI itself collects nothing about what
you read.

The answer says how it went:

```json
"meta": {"fetched_with": "scrape.do", "credits": 1, "fetch_ms": 912}
```

## What a page costs

| How the page is opened | Credits |
|---|---|
| normally | 1 |
| in a browser (`render`) | 5 |
| through a residential address, when a site refused the first try | 10 |
| both | 25 |

A few very protected sites cost more. The answer always shows what a page cost.

A page that Scrape.do could not open is free. Two things cost credits although you get no data: a page that no longer exists,
and a robot check that a site sends as if it were the page.

`extractai doctor` shows how many credits you have left this month. For more than the free 1,000, see the
[prices](https://scrape.do/pricing/). The reading itself costs nothing, however many pages you read.

## Pages built by JavaScript

Some pages are empty until a browser runs their code. extractAI usually notices and tells you:

> This page has almost no text until its JavaScript runs. Try again with rendering on.

Then let Scrape.do open it in a real browser:

| Where | How |
|---|---|
| Command line | `extractai parse https://... --render` |
| HTTP API | `"render": true` |
| Python | `ai.parse(url, render=True)` |

## Pages from another country

Shops show other prices and languages to visitors from other countries. Choose where the visit comes from with
`--country de`, `"country": "de"` or `country="de"`. To use the same country every time, set `EXTRACTAI_COUNTRY`.

## Open pages yourself

You can call Scrape.do yourself, or any other tool, and hand the HTML to extractAI:

```python
import requests
from extractai import ExtractAI

url = "https://shop.example.com/products/desk-lamp"
html = requests.get("https://api.scrape.do/", params={"token": token, "url": url}).text

page = ExtractAI().parse(url, html=html)
```

This is the way to go when you already have a crawler. extractAI then never touches the network.

## Switch it off

`--direct` opens one page from your own computer. `extractai token --remove` forgets the token.
