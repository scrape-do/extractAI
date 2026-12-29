# Page types

extractAI reads eleven kinds of pages. You don't have to say which one a page is: the detector finds out. If you do know,
name the type, which saves time. But name the right one: a model reads every page as its own type, and gives wrong or missing
values for another.

With only one type installed there is no detector, and every page is read as that type.

## What you get

| Type | Pages | Fields |
|---|---|---|
| `product` | one product in a shop | title, price, original_price, currency, in_stock, rating, review_count, brand, sku, description, image, breadcrumbs |
| `list` | search results, categories, front pages: anything with many items | [items](#lists) |
| `article` | a news story or blog post | title, author, published, section, description, image |
| `job` | one job ad | title, company, location, salary, currency, remote, date_posted, description |
| `real-estate` | one home for sale or rent | title, price, currency, bedrooms, bathrooms, area, address, description, image |
| `vehicle` | one car or other vehicle for sale | title, price, currency, mileage, year, dealer, description, image |
| `hotel` | one hotel or place to stay | title, price, currency, rating, review_count, address, description, image |
| `business` | a restaurant, shop or service | title, rating, review_count, address, phone, price_range, description |
| `event` | one event | title, start_date, venue, price, currency, organizer, description |
| `discussion` | a forum thread or a question with answers | title, author, published, reply_count, description |
| `reviews` | a page of reviews | [reviews](#reviews) |

## How values look

| Field | Example |
|---|---|
| prices | `89.95`, a number. The currency is in its own field: `"USD"` |
| ratings and counts | `4.7`, `212`, numbers |
| `in_stock`, `remote` | `true` or `false` |
| `mileage`, `area` | `{"value": 44591, "unit": "mi"}`, or only the number when it comes from the page's own data |
| dates | as the page gives them: `"2026-12-28T12:00:00+00:00"` or `"December 14, 2026"` |
| `breadcrumbs` | `["Home", "Desk lamps"]` |
| not on the page | `null` |

### Lists

`items` holds the entries of the page's main list, in its order. Each has a `title`, and whatever else the page shows for it: `url`,
`image`, `price`, `original_price`, `rating`, `review_count`, `date`, `snippet`, `badge` and so on.

```json
{"position": 2, "title": "Men's Dasher NZ", "url": "https://...", "image": "https://...", "price": "$112", "original_price": "$140"}
```

Values in a list are the texts on the page, so a price is `"$112"` and not a number. Ads are marked with
`"sponsored": true`.

A list holds only what is on that page. For more, read the next page too.

### Reviews

Each entry of `reviews` has an `author`, a `rating`, a `date` and the `text`. Use this type only on pages that show reviews.
On other pages it may take ordinary text for a review.

## How often it is right

Each model was tested on websites it had never seen. A paid service for AI web scraping read the same pages. The numbers are the
share of values that were right.

| Type | extractAI | Paid service 1 | Tested on | extractAI with the page's own data hidden |
|---|---|---|---|---|
| `product` | 93.9% | 94.9% | 60 shops | 82.9% |
| `real-estate` | 91.8% | 95.9% | 10 portals | not measured |
| `article` | 98.3% | 98.3% | 40 sites | 77.3% |
| `job` | 96.2% | 93.5% | 40 sites | 57.6% |
| `vehicle` | 93.3% | 87.7% | 40 sites | 77.9% |
| `hotel` | 95.7% | 89.9% | 40 sites | 58.7% |
| `business` | 93.7% | 92.9% | 40 sites | 74.0% |
| `event` | 92.7% | 98.4% | 40 sites | 79.0% |
| `discussion` | 96.2%, of the fields it returns | 82.9%, of the fields it returns | 40 sites | 70.5% |
| `list` | 27 of 36 pages completely right | 27 of 36 | 36 pages | not measured |
| `reviews` | 1,713 of 1,836 found | 497 found | 60 pages | the same: its data was hidden |

**What the last column means.** Most pages carry data about themselves in their code, for search engines, and extractAI uses
it first. Expect numbers like those in the last column on sites without such data.

The detector names the right type for 93.9% of pages.

The models are built on a multilingual language model, so they also read pages that are not in English. All measurements are in
[docs/dev/models.md](dev/models.md).

## Confidence

On a page about one thing, every value has a confidence between 0 and 1. Look at values under 0.5 before you use them: there the
model hesitated. A list has one number for all its items, and reviews
have none.

`meta.type_confidence` says the same about the page type. When the detector is not sure, the answer has a `meta.warning`.

> The detector also looks at the page's address. When you send HTML, send the real address with it.
