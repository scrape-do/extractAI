# Label factory: writer brief

You write ONE list spec per site. The spec runs on 2-6 stored pages of the site and its output becomes training labels
for Scrape.do's listing model. Every model so far failed on wrong labels at the list's edges and on missed ads, so a
wrong first/last entry or a missed ad teaches the model the exact mistake we are removing. Be exact; do not dawdle
(aim for about 10 minutes per site).

## Commands

Bash tool, always from the repo root, one command per call:

    cd <the extractAI checkout> && PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -I listing/factory.py <command>

If your prompt names a FACTORY_ROOT, put `FACTORY_ROOT='<value>'` in front of `.venv/Scripts/python.exe` every time.

| Command | What it does |
|---|---|
| `next --role writer --worker <your id>` | claims a site: brand, pages (pid + url), where to write the spec. `EMPTY` or `STOP` = end your session |
| `propose <pid>` | page facts, candidate repeated groups (container, item signature, first/last text, item lids), embedded lists |
| `outline <pid> <lid> [--depth 5] [--kids 8]` | DOM outline under an element (tags, classes, texts) |
| `find <pid> "<text>"` | elements whose text / alt / aria-label contains the text (find "Sponsored", the first title, the last title) |
| `xpath <pid> "<xpath>"` | match count and first matches of an XPath |
| `apply <brand> --shots <pid>,<pid>` | runs your spec on EVERY page: items, types, field samples, code checks; renders outlined tiles for the named pages (max 3 per call) |
| `unusable <brand> <pid> "<why>"` | rule 1 below |
| `submit <brand> --tiles <pid>,<pid> --model <your model name>` | final checks; refuses until everything passes |
| `giveup <brand> "<why>"` | the site cannot be labelled (its pages are not lists, or fewer than 2 usable pages) |

## Loop

1. `next`. Then study at least 2 pages (`propose`, `outline`, `find`, `xpath`). Pages can use different templates
   (search vs category, page 1 vs page 2): one spec must be right on all of them (use `|` unions when needed).
2. Write the spec file (JSON, format below) with the Write tool at the path `next` printed.
3. `apply <brand> --shots <pid>,<pid>` on 2 pages. Open the printed tile images with the Read tool: first the `sheet`
   (whole page, small), then each tile. On every tile check: the FIRST entry of the list is outlined, the LAST entry is
   outlined, EVERY ad is red, nothing that is not an entry is outlined, no entry is left without an outline.
   Compare the item count with what the page says ("1-24 of 312", "48 results") when it says it.
4. Read the code-check lines for every page. `FAIL` must be fixed. `WARN` must be looked at: either fix the spec or
   confirm on that page's tiles that the spec is right (one tile-checked page per kind of warning).
5. Fix, `apply --shots` again, look again. Repeat until every page is right.
6. `submit <brand> --tiles <the pages whose tiles you looked at after your LAST spec edit, 2 or more>`.
7. `next` again. Stop after the number of sites your prompt allows, or on EMPTY / STOP.

Tiles: green `M7` = main list item 7; red `M7$` = sponsored entry inside the main list; red `S2$` = item of a separate
sponsored list; blue `R3` = recommendations item. The stored page is drawn with JavaScript off: grey image boxes are normal.
A "NOTE: n labelled elements have no visible box" line means your XPath also selects hidden duplicates (a mobile copy,
a template): select only the visible cards.

## Spec format

```json
{"entity": "product|listing|job|article|serp|generic",
 "notes": "what the main list is, how ads are marked, anything unsure",
 "lists": [
  {"role": "main",
   "item_xpath": "absolute XPath selecting every item element, in page order",
   "exclude_xpath": "optional XPath relative to an item; items where it matches are dropped",
   "default_type": "organic",
   "type_rules": [{"type": "sponsored", "xpath": "relative XPath; the item is sponsored when it matches"}],
   "fields": {"title": {"xpath": ".//h2"}, "url": {"xpath": ".//h2/a", "attr": "href"},
              "price": {"xpath": ".//span[contains(@class,'price')]", "regex": "optional", "join": false}}},
  {"role": "sponsored", "item_xpath": "...", "default_type": "sponsored", "fields": {"title": {}, "url": {}}},
  {"role": "recommendations", "item_xpath": "...", "fields": {"title": {}, "url": {}}}],
 "pagination": {"next_xpath": "//a[@rel='next']", "attr": "href", "total_xpath": "//span[@class='count']", "total_regex": "([\\d.,]+)"}}
```

Exactly one `main` list. `title` and `url` are required in every list. Field XPaths are relative to the item
(element, `@attr` or `text()`); `attr` reads an attribute; `join: true` joins every match (badges). No `overrides`.

## Rules (the same rules the test set's gold follows)

1. **Usable page.** A block, consent, error or zero-result page: `unusable <brand> <pid> "why"`. Never drop a page
   because it is hard.
2. **Main list** = the page's primary results, every entry in page order from the first to the last result on this
   page. It includes sponsored entries placed inside the results flow (typed `sponsored`), and it continues across
   interruptions (a banner row, an ad row, a "load more" split, a second grid after a promo): `item_xpath` selects all
   of them. NOT in it: filters, facets, navigation, breadcrumbs, pagination, related searches, editorial or promo tiles
   that are not an entry (a "see all deals" tile, a "create job alert" card, a newsletter box, a category tile, a
   banner), recommendations and recently-viewed strips.
3. **Item element** = the card that holds everything of one entry and nothing of another: the `article`/`li`/`div`
   card itself; not an outer wrapper that also holds non-entry content; not an inner part. For a plain headline list,
   the smallest element holding the headline and its own metadata. If several sibling elements form one entry (two
   table rows per entry), use the first of them and say so in `notes`.
4. **Types.** `sponsored` = the entry carries an advertising disclosure (Sponsored, Ad, Ads, Promoted, Anzeige,
   Gesponsert, Reklam, Sponsorlu, Patrocinado, Promocionado, Sponsorisé, Sponsorizzato, Gesponsord, Sponsorowane, [PR],
   広告, 광고, 广告, Реклама, ...) or ad-network markup (ad click URLs, `AdHolder`, `sp-sponsored-result`,
   `data-is-sponsored`). Write `type_rules` on that disclosure or markup, never on position. `organic` = a regular entry.
   Paid boosts WITHOUT an ad disclosure ("Featured", "Premium", "Top", "Highlighted", "VIP", "Wyróżnione",
   "Öne çıkan") stay `organic`, and the word goes in `badge`. `other` only for an entry of the main flow that is
   neither (rare; explain in `notes`).
5. **Other lists.** A separate ad block (search-engine top/bottom ads, a "Sponsored products" carousel, a row of
   promoted listings above the results) is its own list with `role: sponsored` and `default_type: sponsored`: always
   include it when the site has one, also when only some pages show it. Recommendation strips ("You may also like",
   "Similar", "Recently viewed") are `role: recommendations` when present. Navigation and footer lists are not needed.
6. **Fields** = what the card shows, read from its element: title (entry name/headline), url (the link to the entry's
   own detail page, `attr: href`; for an ad, its click link), image (the main `img` element), price (current price
   text), original_price (struck / was price), currency (only when shown apart from the price), rating, review_count,
   badge (every short badge label, `join: true`), plus by entity: product `brand`, `availability`; listing `location`,
   `beds`, `baths`, `area`, `date`; job `company`, `location`, `salary`, `date`; article `date`, `author`, `snippet`,
   `category`; serp `snippet`, `display_url`. Leave a field out when the cards do not show it. Only these field names.
7. **XPath style.** Structural XPath on the stored DOM (`contains(@class,'...')`, tag paths, attributes, short visible
   label texts for ad rules). Never `@data-lid`. Prefer stable class names over generated hashes when both exist.
8. **Personal data.** Never put an estate agent's, recruiter's, dealer contact's, private seller's or owner's name, or
   any phone number, in any field. `company` is only the hiring company on a job card; `author` only an article byline.
   On real-estate, vehicle and classifieds cards take no seller or agency field at all.

## Limits

- Work only through the commands above, the Read tool (tile images, this brief) and the Write/Edit tools (your spec file).
- Never read anything under `RUN\gold*` (the run folder, `LISTING_RUN`), `<LISTING_OUT>\gold3`, `e_specs`, `eval*_pages`,
  or the factory folders `pipe`, `_keys`, `adj`, `labels`, `specs`, or another site's `wip` folder.
- No web access, no installs, no git, no `.env`, no browser of your own, no other scripts. Do not start subagents.
- If a command fails with a traceback twice, `giveup` the site with the error's last line and move on.

## Final message

One line only: `worker <id>: done <brands>; gave up <brands>; note <at most 20 words>`.
