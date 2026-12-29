# Make it yours

The twelve models know the fields most people ask for, on the sites most people read. They are a start. If you live from one
kind of page, you can add your own fields and train the model on your own sites. The result is a folder on your disk. It has
no price per page, nobody can switch it off, and it stays as good as it is today.

| You want | What it takes | Cost |
|---|---|---|
| a field with a clear format: a barcode, an energy class, a tax number | [a small text file](#add-a-field), no training | nothing |
| better answers on your own sites, or a field that needs judgement | [300 to 3,000 of your pages](#train-it-on-your-pages) with the right values, and minutes on a graphics card | under $1 for the card, plus the time to collect the right values |
| a model built for your work, such as a shop model with all the fields you need | thousands of your pages, several rounds of training and testing | $200 to $500 for the cards |

## Add a field

Make the file `own_fields.json` in the folder `.extractai/own/product` of your home folder, and restart extractAI:

```json
{
  "fields": [
    {
      "name": "barcode",
      "question": "Which is the product's barcode number (EAN, UPC, GTIN or ISBN)?",
      "pattern": "\\d{8}|\\d{12,14}",
      "words": ["ean", "gtin", "upc", "isbn", "barcode"],
      "markup": ["gtin13", "gtin", "gtin14", "gtin12", "gtin8", "isbn"],
      "check": "gtin"
    }
  ]
}
```

```bash
extractai doctor                                               # says whether the file is understood
extractai parse https://aiwebscraping.com/samples/product/     # the new field is in the answer
```

| Part | What it is |
|---|---|
| `name` | the name of the field in the answer |
| `question` | what the model is asked. Write it like the question you would ask a person |
| `pattern` | what a value looks like, as a [regular expression](https://docs.python.org/3/library/re.html). Every piece of the page that fits is offered to the model, and it picks one or none |
| `words` | words that often stand next to the value. They bring the right pieces to the front. Optional |
| `markup` | names under which shops keep the value in their JSON-LD. Optional |
| `check` | `"gtin"` lets only numbers with a right check digit through. Optional |

The model was never trained on this question, and it does not have to be. It learned to pick the piece of a page that answers a
question. With this very file it got the barcode right on 95 of 100 pages, in shops it had never seen.

This works for all pages about one thing: `product`, `article`, `job`, `real-estate`, `vehicle`, `hotel`, `business`, `event`
and `discussion`. It does not work for lists and reviews.

## Train it on your pages

Train when a field needs judgement, or when the model reads your sites badly. A part number is such a field: it looks like
the shop's own order number, and only the page as a whole tells which is which.

This part is for product pages today. For other pages, follow the [training guide](dev/training.md). You need an NVIDIA graphics
card with at least 8 GB, your own or a rented one for less than a dollar an hour, and your pages in a table:

```text
file,url,mpn
pages/0001.html,https://shop-one.example/p/1,DCD796N
pages/0002.html,https://shop-one.example/p/2,-
pages/0003.html,https://shop-two.example/lamp,LM-4410
```

A `-` means that the page has no such value. An empty cell means that you don't know. Then, on Ubuntu:

```bash
extractai setup --yes --types product              # the model you start from
git clone https://github.com/scrape-do/extractAI && cd extractAI
bash training/setup.sh                             # PyTorch and the trainer, in the folder .venv
.venv/bin/python training/train_own.py --table ~/shops/pages.csv --fields ~/shops/own_fields.json --out my-model
```

The script keeps a fifth of your shops aside and tells you what you gained on them: your field before and after, and whether
the old fields still give the same answers. If you like the result, put it to work and restart extractAI:

```bash
mkdir -p ~/.extractai/own/product && cp -r my-model/. ~/.extractai/own/product/
```

From then on your model reads product pages. Delete the folder, and the old one is back. In [Docker](docker.md) the place is
`/data/own/product`.

### What to expect

We did it for two fields, one easy and one hard. Pages with the right answer:

| Field | Only the question added | Trained on 1,000 pages | Trained on 3,000 pages |
|---|---|---|---|
| Barcode, in other shops | 95% | 96% | 96% |
| Part number, in other shops | 65% | 65% | 68% |
| Part number, in the shops it was trained on | 62% | | 77% |

With 1,000 pages it takes about ten minutes, from an empty rented machine to the finished model. The old fields keep almost all
of their answers.

- **Right values are the work.** The training is over in minutes. Collecting the values takes longer, and every wrong one teaches
  the model a mistake.
- **You train for the shops you train on.** What the model learns about part numbers in your shops helps little in others. Take
  pages of every site that matters to you.
- **An easy field needs no training.** The barcode has a check digit, and that does most of the work.
- **The model picks from what the pattern offers.** When the pattern misses a value, no training finds it.

## Go further

With a few hundred dollars for rented cards you can go far beyond the table above: more shops, more fields, several rounds. The
[training guide](dev/training.md) leads from your pages to a finished model, [step by step](dev/retraining.md), and
[the story](https://aiwebscraping.com/laya-web-scraping-extractai/) tells how the twelve models were made.

Better small models will appear, and the way stays the same: real pages, right values, a test on sites the model has not seen.
Keep your table of pages. It is worth more than any model, because it trains the next one, too.
