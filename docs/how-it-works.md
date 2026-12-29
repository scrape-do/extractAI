# How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/overview-dark.svg">
    <img src="assets/overview-light.svg" alt="You ask from the command line, your code or an AI agent. Scrape.do, your computer or you supply the page. On your computer the detector names the page type and that type's model picks the values. JSON comes back." width="900">
  </picture>
</p>

## Step by step

1. **The page is opened,** by [Scrape.do, your computer or you](scrape-do.md).
2. **The detector names its type:** a product, a list, an article, or none of the eleven it knows. If you name the type
   yourself, this step is skipped.
3. **The page's own data is read.** Many pages carry notes for search engines in their code (JSON-LD, microdata, meta
   tags). A value that is there is usually taken from there. On product pages the model can overrule it.
4. **The model finds the rest.** For each missing field, extractAI collects every piece of the page that could be the
   answer. For the price, that is everything that looks like a price. The model reads the candidates with the text around
   them and picks one, or says that none fits.
5. **You get JSON,** with how sure the model is of each value.

Only step 1 uses the internet. The rest happens on your computer.

## Why it picks instead of writes

A chat model writes its answer word by word, so it can write a price the page never showed. The models here can't write at
all. They can only point at something on the page, or say it isn't there. The confidence that comes with each value says how sure
the model is of its pick.

Picking is also a much smaller job than writing, so the models are small enough for a normal computer.

## The models

There are twelve to start with: one for each of the eleven page types, and the detector. Eleven of them are built on
[Laya](https://github.com/NandhaKishorM/laya), an open source model that makes decisions instead of writing text. The one for
reviews is a small ranking model.

They were trained on real web pages and tested on sites they had never seen. How often they are right is in
[Page types](page-types.md#how-often-it-is-right), and how they were made is in
[the story](https://aiwebscraping.com/laya-web-scraping-extractai/).

Better models will come. What stays is the way they are made: real pages, the right values, and a small model that learns to
pick them. You can do the same [with your own pages](make-it-yours.md).

## How fast it is

| Where it runs | One page |
|---|---|
| NVIDIA RTX 3060 | 0.1 seconds on average, up to 0.3 for a product |
| Processor with 8 threads | 1 second on average, up to 5 for a product |

Pages with many items take longer, because every item is read. Opening the page comes on top, usually one to three seconds.

## How much memory it uses

About 2 GB for each model in use, on the GPU if there is one. extractAI keeps as many loaded as fit, and leaves a third of the
memory to your other programs. The detector counts as one, unless you name the page type.

| Memory of the computer | Models loaded at the same time |
|---|---|
| 8 GB | 2 |
| 16 GB | 4 or 5 |
| 32 GB | 9 or 10 |
| 40 GB | all 12 |

| Memory of the GPU | Models loaded at the same time |
|---|---|
| 6 GB | 2 |
| 8 GB | 3 |
| 12 GB | 5 |
| 24 GB | 11 |

When it needs another one, it unloads the one that was idle longest and loads the new one, which takes about five seconds. On
a small computer, install only the page types you need.

## What it does not do

- **It does not crawl.** You give it addresses; it does not follow links.
- **It does not return full texts.** From an article you get the title, author, date and description, not the whole story.
- **It does not answer free questions.** Each page type has [its fields](page-types.md). For a field of your own, you
  [train the model further](make-it-yours.md), which takes minutes. A new page type is [more work](dev/training.md).
- **It does not click, scroll or fill in forms.** If a page needs that, open it with your own browser and
  [send the HTML](recipes/browsers.md).
