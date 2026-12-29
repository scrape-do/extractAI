# What made the models good

A few decisions did most of the work on the twelve models. If you train one for your own pages, start with these. The steps and
the commands are in the [training guide](training.md).

A model here answers one kind of question: "which of these pieces of the page is the price?". So a good model comes from three
things: what it is offered, what it is taught, and how you test it.

## What moved the score

Share of the fields that were right on pages of the most visited sites. Each step was measured on its own, against the model
before it.

| Step | Points |
|---|---:|
| the first fine-tuning, on pages that carry their own data | +12.4 |
| training pages from the most visited sites, too | +9.1 |
| reading the page better: prices, ratings, counts and codes in every language | +7.0 |
| naming the page type before asking | +5.3 |

## 1. One model per kind of page

With the wrong page type, one model for everything got 33.5% of the fields right; with the right type, 77.4%. So every page type
has a small model of its own, and a router names the type when the caller does not. It also makes the work easier: you train
and test one model, and the other eleven stay as they are.

## 2. Offer the right options

The model can only pick what it is offered. Measure this before you train anything: how often is the right value among the
options?

| How the options are found | Right value among the options |
|---|---:|
| the lines of the page as Markdown | 53.4% |
| finders written by hand for each field | 83.4% |
| **every short element of the page, ranked by what the field looks like** | **90.3%** |

- **It does not depend on a site's code.** With all class names scrambled, the model that chooses among all elements lost 2.8
  points, the one with hand-written finders 4.2.
- **Ten options per field are enough.** Twenty gave the same result on products. Job ads and home listings, with their many
  numbers, use twenty.
- **Say what a person sees.** Each option carries short marks: on sale, struck through, near the title, among related products,
  next to a label such as "SKU". For the availability question, the buy button and the stock words come first.
- **Read numbers the way people write them.** Raised cents (215<sup>00</sup> is 215.00), instalments ("4 x $38.75" is not the
  price), a bare "$" that means pesos on an Argentine shop, a cart counter that is not a review count.

## 3. Teach the right values

- **The page's own data is the first teacher.** Many pages carry their values in JSON-LD or microdata. That costs nothing and is
  rarely wrong. Hide it from the model's input, and teach only values that the page also shows: a value the model cannot see
  teaches it to guess.
- **Teach "none", too.** Ask for optional fields on every page, and keep the pages without a rating, a discount or a product code as
  frequent as they are in real life. That is how a model learns to leave a field empty.
- **Fill the gaps with a second teacher.** Where the page's own data is thin, a vision model reads the screenshot. Its value
  becomes a label only when one of the options holds it. For list pages, AI-written parsers gave exact labels: a page counts when
  two parsers, written independently, agree on it.
- **Correct the labels before you add pages.** Better labels and new questions brought more than additional pages of the same
  kind. Written rules fix a whole class of mistakes at once, for example: a shop's review badge is not the rating of the product.
- **Many sites, few pages each.** New sites teach more than more pages of the old ones.

## 4. Train on what the service sees

A training row is the question exactly as the service asks it, built by the same code with the same settings. When you change
how options look, train again: the model has to see in training what it will see later.

## 5. Settings that worked

mmBERT-base with a new Laya decision head, 8 passes over the rows, 16 rows per update, 1,024 tokens per row with 512 for the
options, learning rates of 2.5e-5 for the encoder and 1e-4 for the head, soft cross-entropy. To continue a model you already
have: one pass at a sixth of these rates. The full command is in the [training guide](training.md#6-train-the-settings-we-used).

Train two or three seeds. Two runs that differ only in the seed can be half a point apart, so a smaller gap says nothing about a
change.

## 6. Let two readers agree

The page's own data and the model read the same page independently. Where they agree, the value is right in 97 to 98.6% of the
cases. That is where the confidence of 0.97 comes from, and a cheap way to find the pages worth looking at: the ones where they
differ.

## 7. Test on sites it has never seen

Split by site, never by page, and keep shops with the same platform theme in one split. Judge a new model on fresh sites that
were drawn before it existed, and read them once. The rules are in [Measure](retraining.md#4-measure).

## 8. On a rented machine

- **Count the processors you were given.** A rented container can show 96 cores and give you 8. Set the number of workers by
  `cat /sys/fs/cgroup/cpu.max`, not by `nproc`.
- **Bring the weights home first.** Compare the checksums on both sides, then delete the machine.
- **One training per card.** Three seeds on three machines finish in the time of one.

## 9. The same rules for parsers

When a language model writes [a parser for a single site](site-parsers.md), give it pages from different categories and
templates, not the first ten that come in, and accept the parser only when it also reads a category it was not written from.
