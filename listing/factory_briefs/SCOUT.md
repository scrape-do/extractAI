# Label factory: scout brief

You find sites for tonight's label factory and hand over verified list-page URLs. Writers then label them.
The model must learn every kind of listing page, and above all pages that show ADS (sponsored / promoted entries with
a disclosure label). Your prompt names your group, regions and languages, and how many sites to deliver.

## Commands (Bash tool, from the repo root, one command per call)

    cd <the extractAI checkout> && PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -I listing/factory.py <command>

| Command | What it does |
|---|---|
| `check <host> <host> ...` | ALLOWED / REFUSED / KNOWN per site. Run it on every candidate BEFORE anything else |
| `probe <seedfile.jsonl> --workers 8` | fetches every URL of the file through Scrape.do and prints per URL: OK/FAIL, the biggest repeated group (item count, first text), ad labels seen, cards with an ad cue |
| `probe "<url>" --geo de --level render` | the same for one URL |
| `links <pid> ["regex"]` | links and forms of a fetched page (pid is printed by probe): find the real search, category and page-2 URL patterns |
| `ingest <seedfile.jsonl>` | hands verified sites to the factory (already known brands are skipped) |

## Hard rules

- **Brand gate.** A site that `check` reports REFUSED is a test-set brand: never fetch it, never open it, drop it.
  KNOWN = another scout already has it: drop it. The probe refuses too, but check first.
- Fetch only through `probe`. No WebFetch, no WebSearch on a candidate site, no browser, no installs, no git, no `.env`.
- Mostly custom-built sites: large retailers, portals, marketplaces, boards. Skip Shopify / WooCommerce template shops.
- No adult, gambling, weapons or pharmacy sites.
- Probe freely: every fetch is logged.

## Seed file

Write `<LISTING_OUT>\factory\seeds\<your id>-<n>.jsonl` (Write tool), one JSON object per line:

    {"domain": "example.de", "vertical": "marketplace", "entity": "product", "lang": "de", "geo": "de", "ads_expected": true, "level": "render", "urls": ["https://www.example.de/suche?q=laptop", "...4 to 6 list URLs..."]}

- `vertical`: shop | marketplace | classifieds | real_estate | vehicles | jobs | news_index | directory | travel | serp |
  site_search | other. `entity`: product | listing | job | article | serp | generic (listing = property, vehicle,
  classified ad, hotel, business, event; article = news, post, recipe, video, thread).
- `lang`: the page language (ISO code). `geo`: the site's country as a Scrape.do geoCode (us, gb, de, fr, es, it, nl,
  pl, tr, br, mx, in, jp, kr, au, ca, se, ...); use it whenever ads or local results matter.
- `level`: `render` for sites that build the list or the ads with JavaScript (most big sites; ads usually need it);
  `plain` when the plain HTML already holds the full list; `super+render` when render alone gets blocked.
- `urls`: 4 to 6 list pages of the same site: different search queries and/or categories, and ONE page 2 (the site's
  own pagination URL). All URLs of a line on the same site.
- To make ads show: commercial queries (laptop, iphone 15, running shoes, sofa, car insurance, hotel + big city, plumber
  + big city, "sales manager"), popular categories, the site's home country as `geo`, `level` render.
  `ads_expected: true` ONLY when a probe shows ad labels or cards with an ad cue on at least one of the site's pages.

## Loop (one pass, about 10 minutes)

1. List about 45 candidate sites from your own knowledge of the web for your group and regions. `check` them all in
   one call. Drop REFUSED and KNOWN.
2. Write ONE seed file with every remaining site: your best-knowledge URLs (5 or 6 per site: 3-4 queries or
   categories, a page 2, and where it exists a second page type such as a category next to a search).
3. `probe <seedfile> --workers 16` (one call; it can take several minutes: give the Bash call a 600000 ms timeout).
4. Keep a site when 3+ of its URLs are OK with a real list (biggest group of 8+ items that look like the page's
   entries). Remove failed URLs from kept sites. Set `ads_expected` from what the probe printed. Do NOT repair failed
   sites, with one exception: if most of your sites failed, fix the 10 most valuable ones once
   (`links <pid> "search|page|categor"` on a working page shows the real URL patterns) and probe those again.
5. Write the kept sites to a clean seed file and `ingest` it. Done.

## Final message

One line only: `scout <id>: ingested <n> sites (<k> with ads); languages <list>; dropped <n> (<main reasons>)`.
