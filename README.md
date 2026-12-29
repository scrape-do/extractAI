<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo/B-sdo-lockup-dark.svg">
    <img src="docs/assets/logo/B-sdo-lockup-light.svg" alt="extractAI" width="420">
  </picture>
</p>

<h3 align="center">Small AI models that read web pages. Run them, train them, keep them.</h3>

<p align="center">
  <a href="#where-to-use-it">Where to use it</a> ·
  <a href="#install">Install</a> ·
  <a href="#use-it">Use it</a> ·
  <a href="#make-it-yours">Make it yours</a> ·
  <a href="docs/README.md">Docs</a> ·
  <a href="https://aiwebscraping.com/extractai/">Website</a>
</p>

extractAI turns a web page into JSON: the price and rating of a product, every item in a category, the author and date of an
article. You write no parser for the site, and no big AI model has to read the page.

A small model does it, one for each kind of page. It takes about 2 GB of memory, on a graphics card or without one. It picks
values that are on the page instead of writing its own. And it costs nothing per page, so you can go on using it forever: you
never have to build a parser.

The twelve models are a start. [Train them further](#make-it-yours) on your own pages, add your own fields, and keep the
result for as long as you like.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/terminal-dark.gif">
    <img src="docs/assets/terminal-light.gif" alt="In a terminal: the installer asks for the page types, downloads the models and reads a product page. Then one command turns a page into a table, and another turns a list of links into a CSV file." width="820">
  </picture>
  <br><sub>A real installation on Ubuntu. Waiting times are cut short.</sub>
</p>

## Where to use it

| You want | The usual way | With extractAI |
|---|---|---|
| **Two pages of a site, once** | a parser that you throw away after two pages | one command per page, no code |
| **One search, twenty sites.** An assistant or a search tool opens the results: shops, hotels, car dealers, job boards | nobody has twenty parsers, so the HTML goes to a big AI model | the small model reads every page the moment it is open |
| **The same facts from thousands of sites,** every day | parsers to repair, or a bill for every page | one model for all sites, [trained further](#make-it-yours) on yours if you need it |
| **Millions of pages of one site** | a parser | the model for as long as you like, or [a parser it helps to build](docs/dev/site-parsers.md) |

When you need the full text of a page, or a new question answered each time, a language model is the better tool.
[Where to use it](docs/where-to-use-it.md) has the numbers, and more cases where something else is better.

## Install

**macOS and Linux**

```bash
curl -fsSL https://aiwebscraping.com/install.sh | bash
```

**Windows**, in PowerShell

```powershell
irm https://aiwebscraping.com/install.ps1 | iex
```

**Docker**

```bash
docker run -d --name extractai --restart unless-stopped \
  -p 127.0.0.1:8080:8080 -v extractai:/data \
  -e EXTRACTAI_TYPES=product,article ghcr.io/scrape-do/extractai:1
```

The installer asks which kinds of pages you want to read, downloads a model of about 650 MB for each, and reads a sample page
to show you that it works. You need 8 GB of memory and 3 GB of disk space, but no GPU and no Python.

Or let your coding agent do it. Give it this line:

> Set up extractAI on this computer. Follow https://raw.githubusercontent.com/scrape-do/extractAI/main/SETUP.md

More about [installing](docs/install.md), [Docker](docs/docker.md) and [agents](docs/ai-agents.md).

## Use it

**In the terminal.** Read one page, or turn a list of links into a spreadsheet:

```bash
extractai parse https://aiwebscraping.com/samples/product/
extractai parse links.txt --out products.csv
```

**From any language.** `extractai serve` starts an HTTP API on your computer:

```bash
curl http://127.0.0.1:8080/v1/parse \
  -H "Content-Type: application/json" \
  -d '{"url": "https://aiwebscraping.com/samples/product/"}'
```

```json
{
  "url": "https://aiwebscraping.com/samples/product/",
  "type": "product",
  "data": {"title": "Halden Desk Lamp", "price": 89.95, "currency": "USD", "rating": 4.7, "in_stock": true},
  "confidence": {"title": 0.99, "price": 0.99, "currency": 0.99, "rating": 0.91, "in_stock": 0.98}
}
```

<sub>Shortened. The full answer is in the [API docs](docs/http-api.md).</sub>

**In Python.** With the service running and `pip install extractai`:

```python
from extractai import ExtractAI

page = ExtractAI().parse("https://aiwebscraping.com/samples/product/")
print(page["title"], page["price"])
```

**In an AI agent.** `extractai mcp` is an MCP server. Your agent asks for a page and gets a few lines of JSON instead of the
whole HTML.

Read on: [command line](docs/command-line.md), [HTTP API](docs/http-api.md), [Python](docs/python.md),
[AI agents](docs/ai-agents.md), and short examples for [Scrapy](docs/recipes/scrapy.md),
[Playwright](docs/recipes/browsers.md), [Node.js](docs/recipes/node.md), [Celery and Airflow](docs/recipes/jobs.md),
[databases](docs/recipes/databases.md) and [n8n](docs/recipes/no-code.md).

## Where the pages come from

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/overview-dark.svg">
    <img src="docs/assets/overview-light.svg" alt="You ask from the command line, your code or an AI agent. The page is opened by Scrape.do, by your computer, or by you. extractAI reads it on your computer and returns JSON." width="900">
  </picture>
</p>

extractAI reads pages. Opening them is a separate job, and you choose who does it:

| Who opens the page | Good for | What you need |
|---|---|---|
| **Scrape.do** | shops and other sites that block bots, pages built by JavaScript, prices per country | a free token |
| **Your computer** | sites that are open to everyone | nothing |
| **You** | HTML you already have from a crawler, a browser or files | nothing |

[Scrape.do](https://scrape.do) is a web scraping API from the team behind extractAI. Run `extractai token` once, paste your
[free token](https://dashboard.scrape.do/signup), and every page is opened through it. A page costs 1 credit, or 10 when the
site refuses the first try. The free plan has 1,000 credits a month. [How the two work together](docs/scrape-do.md)

## What it can read

| Page | You get | Right on sites it had never seen |
|---|---|---|
| Product | name, price, stock, rating, brand, SKU, picture | 93% |
| List: search results, categories | every item with title, link, price, rating, picture | 3 of 4 pages completely right |
| Article | headline, author, date, description | 98% |
| Job ad | title, company, location, salary, remote | 96% |
| Home or property | price, bedrooms, bathrooms, area, address | 91% |
| Vehicle ad | price, mileage, year | 93% |
| Hotel or stay | price, rating, address | 95% |
| Business or place | address, phone, rating | 93% |
| Event | date, venue, ticket price, organizer | 92% |
| Discussion | question, author, date, replies | 96% |
| Reviews | author, rating, date and text of each review | 93% of the reviews found |

You don't have to say what a page is: another model detects the type. All fields: [page types](docs/page-types.md).

## Make it yours

The models are a start, and a better small model will come along, maybe in a few months. What stays is the way they are made:
real pages, the right values, a short training. All of it is in this repository.

| You want | What it takes | Cost |
|---|---|---|
| **a new field** with a clear format, such as a barcode | a text file of a few lines, no training | nothing |
| **a model trained on your own sites** | 300 to 3,000 of your pages with the right values, and one command | under $1 for a rented graphics card |
| **a model built for your work**, such as a shop model with all the fields you need | thousands of your pages, several rounds of training and testing | $200 to $500 of rented graphics cards |

The model you get is a folder on your disk. It reads as many pages as you like, and nobody can change it, raise its price or
switch it off. [Make it yours](docs/make-it-yours.md) shows how, and what to expect.

## Watch it work

The playground is a web page on your own computer. It shows the way of a page through the models: what they could have
picked, what they picked and how sure they were.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/live-parse-dark.gif">
    <img src="docs/assets/live-parse-light.gif" alt="The playground reads a product page: the page goes through a 3D drawing of the detector and the models, and a table shows each value, how sure the model is and where the value came from." width="820">
  </picture>
</p>

It is part of the source code, not of the installation: [start the playground](docs/dev/engine.md#the-playground).

## Good to know

- **Every value has a confidence.** On a page about one thing, look at the values under 0.5 before you use them. A high
  confidence can still be wrong, so check a sample of your own pages first.
- **It is not a crawler.** You give it addresses; it does not follow links.
- **It returns fields.** You can [add your own](#make-it-yours), but it does not answer a new question about each page, and it
  does not return the full text of an article.
- **Speed:** about 0.1 seconds for a page on a desktop graphics card, one to a few seconds on a processor. Pages with many
  items take longer.

More in [how it works](docs/how-it-works.md).

## Help

[Troubleshooting](docs/troubleshooting.md) covers the common problems. For anything else, or for a page it reads badly,
[open an issue](https://github.com/scrape-do/extractAI/issues). To work on extractAI itself, start at [docs/dev](docs/dev/README.md).

## Built on

[Laya](https://github.com/NandhaKishorM/laya), an open source decision model, and
[mmBERT](https://huggingface.co/jhu-clsp/mmBERT-base), a multilingual language model. Made by [Scrape.do](https://scrape.do).
[Read how it was built](https://aiwebscraping.com/laya-web-scraping-extractai/).

## License

[Apache-2.0](LICENSE). The models are fine-tuned from mmBERT-base (MIT). Credits: [NOTICE](NOTICE).
