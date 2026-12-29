# extractAI

Small AI models that read web pages. extractAI turns a page into JSON: the price and rating of a product, every item in a
category, the author and date of an article. You write no parser for the site, and no big AI model has to read the page. The
models run on your own computer, and you can add fields and train them on your own pages.

```bash
pip install extractai
extractai setup      # asks which kinds of pages you want to read, and downloads the models for them
extractai serve      # starts the service
```

```python
from extractai import ExtractAI

page = ExtractAI().parse("https://aiwebscraping.com/samples/product/")
print(page["title"], page["price"])
```

`setup` and `serve` need Python 3.13. The Python client works from Python 3.9 on and has no dependencies, so it can run on one
computer and the service on another.

Don't want to manage Python yourself? The [installer](https://github.com/scrape-do/extractAI#install) brings its own, and there
is a Docker image.

[Docs](https://github.com/scrape-do/extractAI/blob/main/docs/README.md) ·
[Website](https://aiwebscraping.com/extractai/) ·
[Report a problem](https://github.com/scrape-do/extractAI/issues)
