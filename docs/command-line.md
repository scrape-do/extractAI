# Command line

## Read a page

```console
$ extractai parse https://aiwebscraping.com/samples/product/
Product  detected, 91% sure
https://aiwebscraping.com/samples/product/

  breadcrumbs     Home > Desk lamps                                            100%
  title           Halden Desk Lamp                                              99%
  price           89.95                                                         99%
  original_price  119                                                           96%
  rating          4.7                                                           91%
  review_count    212                                                           17%
  brand           Lumavik                                                       97%
  sku             HLD-204-BR                                                    96%
  description     A brass desk lamp with a heavy base and an arm that stay...   42%
  image           https://aiwebscraping.com/samples/product/lamp.jpg            75%
  in_stock        yes                                                           98%
  currency        USD                                                           99%

2.6 seconds, plus 10 to load the models, opened from this computer
```

The percentage is how sure the model is of that value. Below 50% it is worth a look: here the description and the number
of reviews are right, but the model hesitated.

Add `--json` to get the same answer as JSON. You also get JSON whenever the output goes to a file or another program:

```bash
extractai parse https://aiwebscraping.com/samples/product/ | jq .data.price
```

## Read many pages

Put the addresses in a `.txt` file, one per line, and name the file you want back:

```bash
extractai parse links.txt --out products.csv
```

The ending decides the format: `.csv` opens in Excel and Google Sheets, `.json` and `.jsonl` are for programs.

In a CSV every page is one row, with a column for each field:

| url | type | title | price | ... | unsure | note | error |
|---|---|---|---|---|---|---|---|
| https://aiwebscraping.com/samples/product/ | product | Halden Desk Lamp | 89.95 | ... | review_count, description | | |
| https://aiwebscraping.com/samples/gone/ | | | | | | | the page does not exist (HTTP 404) |

- `unsure` names the values with a confidence under 50%. Look at those before you use them.
- `note` says when something looks off, for example that the page is none of the eleven types.
- `error` says why a page could not be read. The other pages go on.

`note` and `error` are only there when a row needs them.

A list page becomes one row per item, and a page of reviews one row per review. The page's own address is then in `page_url`.
The confidence of every single value is only in `.json` and `.jsonl`.

### When some pages fail, or you stop

The answers so far are always saved, also when you press Ctrl+C. Addresses that are worth another try go into a second file:

```console
$ extractai parse links.txt --out products.csv
17 pages read, 3 failed: products.csv
Worth another try: 2 addresses, saved in products.left.txt

$ extractai parse products.left.txt --out products-2.csv
2 pages read, 0 failed: products-2.csv
```

For scripts: the exit code is 0 when every page was read, 1 when one failed, and 130 when you stopped it.

## Read saved pages

```bash
extractai parse page.html --url https://shop.example.com/products/desk-lamp     # one file
extractai parse saved-pages/ --out products.csv                   # every .html file in a folder
curl -sL https://shop.example.com/products/desk-lamp | extractai parse -        # from another program
```

`--url` says where the page came from. It completes links and pictures, and it helps to recognize the page type.

## Options of `parse`

| Option | What it does |
|---|---|
| `--type product` | skips the detection, when you know what the pages are |
| `--out FILE` | saves the answers as `.csv`, `.json` or `.jsonl` |
| `--json` | prints JSON on the screen |
| `--details` | also says [where each value came from](http-api.md#what-comes-back): the page's own data, the model, or both |
| `--workers 8` | opens this many pages at the same time (4 by default) |
| `--direct` | opens the page from this computer, not through Scrape.do |

With [Scrape.do](scrape-do.md):

| Option | What it does |
|---|---|
| `--render` | opens the page in a real browser first, for pages built by JavaScript |
| `--country us` | opens the page from this country |
| `--residential` | always uses a residential address, not only when a site refuses |
| `--no-residential` | never uses one |

## All commands

| Command | What it does |
|---|---|
| `extractai setup` | choose page types, download them, connect Scrape.do |
| `extractai parse` | read one page or many |
| `extractai serve` | start the [HTTP API](http-api.md) |
| `extractai models` | list, add or remove page types |
| `extractai token` | add, replace or remove the Scrape.do token |
| `extractai mcp` | run as an [MCP server for AI agents](ai-agents.md) |
| `extractai doctor` | check the installation |
| `extractai update` | says how to get the newest version |
| `extractai uninstall` | remove extractAI from this computer |

`extractai <command> --help` shows the options of each.

## Tip: keep it running

`parse` loads the models each time, which takes a few seconds. While `extractai serve` runs in another terminal, `parse`
uses it and starts right away.

If the service runs on another port or computer, set `EXTRACTAI_URL`, for example to `http://127.0.0.1:8090`. If it asks for a
key, set `EXTRACTAI_API_KEY` too.
