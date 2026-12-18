# Answer key for the main product of each page

You build a ground-truth answer key for a web-scraping benchmark. You get a screenshot of a product page
(top of the page first, then the part below it) and the page's visible text. Write down exactly what the page SHOWS
for its MAIN product: the one the page is about, normally under the main heading next to the add-to-cart button.

Rules:
- Use only what is visible to a shopper (screenshot or visible text). Never guess a value that is not shown; use null.
- Ignore related/recommended products, recently viewed items, the cart, banners, shipping thresholds, coupons and
  instalment amounts ("4 x $25").
- price: the current price a shopper pays for the default selection, as a number (decimal point, no thousands
  separators). If a sale is shown, price is the sale price and original_price the struck-through / "was" price.
  price_text: the price exactly as displayed. If only a range or "from" price is shown, give its first number and say
  so in price_note. Prices per unit (per kg, per m2) only when nothing else is shown; say so in price_note.
- currency: ISO 4217 code of the displayed price (e.g. "€" on a German shop -> EUR, "₹" -> INR, "zł" -> PLN, "$" ->
  decide from the shop's country/language: USD, CAD, AUD, ARS, MXN...).
- in_stock: true if the main product can be bought now (add to cart enabled, "in stock"); false if shown as sold out /
  unavailable / out of stock; null if the page does not say either way.
- brand: the product's brand or manufacturer as shown on the page (a "Brand:" line, a brand link near the title, the
  brand in the title). brand_where: "label" (an explicit brand field or link), "title" (only inside the product name),
  "shop" (the page only shows the shop's own name/logo and the shop sells its own products), or "none".
- sku: a product code shown on the page (SKU, Art.-Nr., Item #, Model, Ref., Código, Артикул, EAN/UPC/GTIN, MPN),
  copied exactly; sku_label: the label printed next to it. null when no code is visible.
- rating: average star rating as shown (number); review_count: number of reviews/ratings shown; null when not shown
  (a row of empty stars with no number is null).
- title: the main product name as shown in its heading.
- page_ok: false when this is not a single-product page (category, search, error, captcha, empty render).

## What you get per page

`pages/NNNN_1.png` (top of the page), `pages/NNNN_2.png` (the part below it, when the page is longer) and `pages/NNNN.txt` (the URL and the page's visible text from around the main heading).

## What you write per page

`answers/NNNN.json`: one JSON object with exactly these keys (null where the page does not show the value):

- `page_ok`: {"type": "boolean"}
- `title`: {"anyOf": [{"type": "string"}, {"type": "null"}]}
- `price`: {"anyOf": [{"type": "number"}, {"type": "null"}]}
- `price_text`: {"anyOf": [{"type": "string"}, {"type": "null"}]}
- `price_note`: {"anyOf": [{"type": "string"}, {"type": "null"}]}
- `original_price`: {"anyOf": [{"type": "number"}, {"type": "null"}]}
- `currency`: {"anyOf": [{"type": "string"}, {"type": "null"}]}
- `in_stock`: {"anyOf": [{"type": "boolean"}, {"type": "null"}]}
- `brand`: {"anyOf": [{"type": "string"}, {"type": "null"}]}
- `brand_where`: {"type": "string", "enum": ["label", "title", "shop", "none"]}
- `sku`: {"anyOf": [{"type": "string"}, {"type": "null"}]}
- `sku_label`: {"anyOf": [{"type": "string"}, {"type": "null"}]}
- `rating`: {"anyOf": [{"type": "number"}, {"type": "null"}]}
- `review_count`: {"anyOf": [{"type": "integer"}, {"type": "null"}]}
- `notes`: {"type": "string"}

`notes`: one short sentence on anything doubtful, else an empty string.
Look at the screenshots first; use the text to copy values exactly. Judge each page on its own.
