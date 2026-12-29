# Where to use it

A page can be read in three ways. You write a parser for its site, you send the page to a big AI model, or you let a small
model read it. extractAI is the third way. It fits wherever many different sites hold the same kind of facts.

## Good places for it

### Two pages and done

You need the price of two products, or the salary in one job ad. A parser takes longer to write than the pages take to read,
and tomorrow you don't need it any more.

```bash
extractai parse https://aiwebscraping.com/samples/product/
```

### One search, twenty sites

An AI assistant, a price comparison or a search tool opens ten or twenty results for one question. Each result is another
site, so there is no parser for them. The usual answer is to send the HTML or the Markdown of all of them to a big model and
wait. Let the small model read them instead, and give the big one the facts:

```bash
extractai parse results.txt --out facts.jsonl
```

Some real searches, with the pages already open, all of them sent at once, and both models on the same graphics card:

| Search | Pages | Big model, 27B | extractAI | What extractAI returned |
|---|---|---|---|---|
| used 2022 Toyota RAV4 Hybrid | 13 | 20 s | 3 s | 10 cars with price, mileage and year, and 80 more from three lists |
| Sony WH-1000XM5 price | 14 | 17 s | 2 s | 8 shops with price and stock, 5 articles |
| data engineer jobs in Austin | 5 | 13 s | 2 s | 70 jobs from four lists, one job ad |
| city council votes on housing | 17 | 14 s | 1 s | headline, author and date of 16 articles |
| best running shoes for flat feet | 12 | 4 s | 2 s | titles and dates, and that is not what was asked |

The last row is the limit. A question like that is answered in the text of the articles, and extractAI returns no full texts.
Send those pages to a language model.

### The same kind of page on thousands of sites, every day

Shops, job boards, dealers, portals: one model reads them all, and a new site needs nothing new. It keeps working after a
redesign, because it never learned where on the page a value stands.

One ordinary graphics card reads about 300,000 product pages a day, and no page costs anything. With a language model you pay
for every page, and many times more when the HTML is sent as it is. When these pages are your business,
[train the model further](make-it-yours.md) on your own sites.

### Millions of pages of one site

The model can go on reading them for as long as you like. If speed is what counts, a parser is about 20 times faster, and
extractAI can help you to get one: a language model writes it from the model's own answers, and the model keeps checking it
([parsers for single sites](dev/site-parsers.md)). That is an extra. You never have to build one.

## When something else is better

| You need | Better |
|---|---|
| the full text of an article, or a summary | a text extractor or a language model |
| the answer to a new question every time | a language model |
| fields that no page type here has, on a handful of pages | a language model. For many pages, [train your own field](make-it-yours.md) |
| only what the page already says in its JSON-LD | a library such as [extruct](https://pypi.org/project/extruct/). extractAI reads that data first, too, and asks the model for the rest |
| a page behind a login, a form or a click | your own browser. [Send extractAI the HTML](recipes/browsers.md) |

## Small model or big model?

We gave the same product pages, from 60 shops that were not in our training, to extractAI and to three open models that take any
field you describe. The data that shops put into their code for search engines was taken out first, so every model had to read
what a visitor sees.

| Model | Size | Values right | One page, on the same card |
|---|---|---|---|
| extractAI, product model | 0.3 billion parameters | 82.9% | 0.1 seconds |
| Qwen3.8-27B | 27 billion | 82.6% | 1.3 seconds |
| NuExtract3 | 4 billion | 77.1% | 0.3 seconds |
| Schematron-3B | 3 billion | 75.1% | 1.3 seconds |

What this says:

- **A small model trained for one job reads like a big one that was only told about it.** That is the whole idea. It takes
  about 2 GB of memory, on a graphics card or without one. The big one, as we ran it, needs a card with more than 30 GB.
- **Use the confidence.** The big model says more often that a value is missing. extractAI says with every value how sure it is:
  look at those under 0.5.
- **For big jobs, count pages per card.** The times above are for one page after another. When many pages are sent at once, the
  big model comes closer, and NuExtract3 reads more pages in the same time than extractAI does.
- **On most shops the question does not come up.** Their pages carry the facts in the code, extractAI uses them, and 93.9% of
  the values are right ([how often it is right](page-types.md#how-often-it-is-right)).
