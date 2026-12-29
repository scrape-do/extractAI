# Serving the models: speed on CPU and GPU, memory, and the setup

On an 8-thread desktop processor a page takes about 1 s on average over the nine field models (median 0.34 s); on an RTX 3060,
82 ms (median 44 ms). Pages whose own structured data carries the fields (38% of the pages tested) take 13.4 ms, with no model
call. Once a site has a parser of its own, the parser answers in about 12 ms on one processor core, and the model runs only on
every K-th request as a check.

Measured in December 2026 on stored pages (100 per type, one per site), one process at a time, from HTML in memory to values
(fetching, the file read and the model load are not timed): Ryzen 7 5700X with 8 threads, RTX 3060 12 GB, every model with its
own settings from `models/serving.json`.

## Time per page (ms)

| Model | CPU mean / p50 / p95 | RTX 3060 mean / p50 / p95 | Pages answered without a model call |
|---|---|---|---:|
| Product | 4,866 / 4,826 / 6,312 | 279 / 243 / 431 | 0 of 100 |
| Real-estate listing | 1,608 / 1,458 / 3,952 | 195 / 186 / 360 | 11 |
| Job posting | 597 / 330 / 2,125 | 55 / 43 / 119 | 5 |
| Discussion | 472 / 496 / 1,623 | 40 / 40 / 98 | 42 |
| Hotel or stay | 388 / 294 / 1,284 | 44 / 36 / 116 | 45 |
| Business or place | 362 / 135 / 1,637 | 37 / 32 / 100 | 50 |
| Vehicle ad | 334 / 376 / 800 | 45 / 49 / 99 | 31 |
| Event | 216 / 23 / 870 | 33 / 20 / 82 | 66 |
| Article | 40 / 6 / 166 | 14 / 5 / 42 | 95 |
| Page-type router | 976 / 1,054 / 1,125 | 45 / 43 / 70 | 0 (one class per page) |
| List pages (rules + Laya-listing) | 12,755 / 8,428 / 37,930 | 1,544 / 974 / 4,197 | 17 (no list found) |
| Reviews (no Laya model) | 114 / 80 / 331 | CPU only | 6 answered by the page's review data |

| The nine field models together (900 pages) | CPU, 8 threads | RTX 3060 |
|---|---:|---:|
| All pages: mean / p50 / p95 | 987 / 339 / 4,908 | 82 / 44 / 303 |
| Pages with no model call (345, 38%): mean / p50 / p95 | 13.4 / 9.0 / 30.3 | 11.2 / 7.5 / 27.8 |
| Pages with a model call (555, 62%): mean / p50 / p95 | 1,592 / 693 / 5,427 | 127 / 72 / 344 |

The averages weight each type equally; a real traffic mix moves them, product pages most of all.

- **The model is almost the whole CPU cost:** on product pages 4.7 of 4.9 s is the model; reading the page and
  building the options take about 0.15 s.
- **`SPEED=1`** (`ai/speed.py`): on a CPU, one encoder pass per question when a call would carry 10% or more
  padding. Product 1.24x, real estate 1.31x, business 1.20x faster, the rest 1.02-1.08x; every field value identical
  on 1,000 pages and 7,100 values. No effect on a GPU.
- **More threads do not help past the physical cores:** 16 threads were slower than 8.

## Per-site parsers

45 parsers for single sites on 1,336 pages, one processor thread: **12.0 ms mean**, 10.8 ms median, 21.1 ms p95 (product 13.9 ms,
real estate 10.5 ms); in the service itself 18.0 ms mean over 4,010 requests. That is 350 times (product) and 153 times (real
estate) faster than the model on a processor, and about 20 times faster than on the RTX 3060.

## Memory and load time

| | Measured |
|---|---|
| One field model in memory | 1.31 GB (fp32) in GPU memory, or in RAM on a CPU; a CPU process with one model stays under 2.3 GB |
| Model load | 5-6 s from the operating system's file cache; 17-23 s for a first read from a slow disk; router 5.6 s |
| A hot reload in `minimal/` | the new model loads next to the old one: one more model's memory until the old one is freed (minimal/README.md) |

## How much model work regular use creates

| Phase of a site | The model runs on | Share of that site's requests |
|---|---|---|
| Learning (a new site or URL pattern) | every request until the parser is live: about 10 pages plus the build time | 100% for 10-20 pages |
| Parser live | 1 in K requests as a check; K starts at 25, climbs to 200 on good checks | 4% down to 0.5% |
| Repair (a check fails twice) | every request until the repaired parser is live, then K = 10 | 100% briefly |

Example, 1,000 sites and 1M requests a day in steady state: about 15k model pages for the cold starts (once), then
5k to 40k checks a day (K = 200 to 25). One RTX 3060-class GPU handles that at a few percent busy; on 8-core CPUs at
about 1 s a page, 0.1 to 0.5 machines (estimate from the times above).

## Recommended setup

| Part | Runs on | Why |
|---|---|---|
| The models (one process per model) | 1 GPU of the L4 / T4 / RTX 3060 class or better, plus a standby | a new site's pages answered in 0.02-0.3 s instead of 0.04-5 s |
| Parsers, fetching, routing, check bookkeeping | CPU | about 12 ms a page, no model |
| Parser builds | a language-model API (by default a local open model on an OpenAI-compatible server; any provider through the parser-writer skill) | about 3 minutes a build, in parallel |
| Checks (1 in K) | off the request path where possible | the client gets the parser's answer at once |
| CPU-only | fine for article, event, business, hotel, vehicle, discussion and job pages (0.04-0.6 s on average); product (4.9 s) and list pages want a GPU for waiting clients | |
