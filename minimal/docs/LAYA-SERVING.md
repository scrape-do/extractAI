> Copied unchanged from extractAI `docs/LAYA-SERVING.md` at commit 0699557 (blob 20be4ae31157), so this folder is self-contained. Paths it names (reports/, runpod/, bench/, ai/, autoparser/, PRODUCT-RESULTS.md, docs/TRAINING.md) are in the extractAI repo, not here.

# Laya in regular use: speed on CPU and GPU, and the setup

**Answer:** Laya needs a GPU for the first pages of new sites; everything else is CPU. On CPU Laya takes about
**4 s per page** (8 threads, best case) against **0.24 s** on a desktop GPU, with identical answers. But in regular
use Laya runs on only 0.5-4% of requests (parsers serve the rest in ~25 ms on CPU), so one small GPU covers millions of
requests a day.

Measured 28 Oct 2026 with `ai/bench_cpu.py` (raw rows: `bench/cpu/results.jsonl`): the same 30 held-out pages (15
product, 15 real-estate), both specialists loaded, the engine exactly as the autoparser runs it.

## Speed per page

| Setup | p50 | p95 | Pages/s (one process) | Products p50 | Real estate p50 | RAM |
|---|---|---|---|---|---|---|
| **GPU, RTX 3060 12 GB** | **0.24 s** | 0.42 s | **4.3** | 0.27 s | 0.19 s | 2.9 GB (VRAM not measured apart from the demo server) |
| CPU, 8 threads (Ryzen 7 5700X, 8 cores) | 4.0 s | 6.1 s | 0.25 | 5.2 s | 3.1 s | 4.1 GB |
| CPU, 4 threads | 6.2 s | 10.9 s | 0.16 | 8.3 s | 5.1 s | 4.1 GB |
| CPU, 16 threads (hyper-threads) | 6.8 s | 14.3 s | 0.13 | 8.7 s | 5.5 s | 4.1 GB |
| CPU, int8 quantized encoder (4-page smoke test, not in results.jsonl) | 6.7 s | - | - | - | - | 4.1 GB |
| GPU, RTX 4090 (spec 5.5, Oct) | 0.12 s | 0.23 s | 2.3; 8.3 with 4 workers | | | 8.5 GB VRAM at 4 workers |

- **CPU and GPU give the same answers:** 315 of 315 fields identical on the 30 pages.
- **The model is the whole CPU cost:** 5.1 of 5.2 s per product page; page model and candidates take ~0.14 s.
- **More threads don't help past the physical cores;** int8 dynamic quantization didn't speed it up either.
- Caveat: other jobs used ~40% of this CPU during the runs, so a dedicated 8-core server is somewhat faster
  (estimate 1.3-1.6x). Laya's own benchmark on a 4-core server CPU: 1.8-11 s per page on the multilingual base.
- Not tried yet: ONNX Runtime (laya ships an `ONNXAgent` but no export script), batching several pages per forward
  pass on GPU (estimated 5x on a 4090, roadmap report).

## How much Laya work regular use creates

| Phase of a site | Laya runs on | Share of that site's requests |
|---|---|---|
| Learning (new site or new URL pattern) | every request until the parser is live: ~10 pages + build time | 100% for ~10-20 pages |
| Parser live | 1 in K requests as a check; K starts at 25, climbs to 200 on good checks | 4% down to 0.5% |
| Repair (a check fails twice) | every request until the repaired parser is live, then K = 10 | 100% briefly |

Example: **1,000 domains, 1M requests/day** in steady state.

| | Laya pages/day | One RTX 3060-class GPU (4.3 pages/s = 370k/day) | 8-core CPU box (0.25 pages/s = 21.6k/day) |
|---|---|---|---|
| Cold start, once | ~15k (1,000 sites x ~15 pages, estimate) | 1 hour | 0.7 day |
| Checks at K = 25 (worst) | 40k | 11% busy | 2 boxes |
| Checks at K = 200 (settled) | 5k | 1.4% busy | 0.25 box |

## Recommended setup

| Part | Runs on | Why |
|---|---|---|
| Laya service (both specialists, more later) | **1 GPU, L4 / T4 / RTX 3060 class or better**, 1 standby | cold pages answered in 0.2-0.3 s instead of 4-9 s; ~10 specialists fit on 24 GB |
| Parsers, fetch, routing, checks bookkeeping | CPU | ~25 ms per page; no model |
| Parser builds | the writer model's API, OpenAI-compatible (`PARSER_BRAIN=api`) | parallel builds, ~3 min per build (median 186 s wall clock; ~2 min of it model time) |
| Checks (1 in K) | GPU, **off the request path** (proposed change) | the client gets the parser's answer at once; the check runs after |
| CPU-only fallback | allowed for checks only | 4-5 s per page is fine in the background, too slow for a client waiting on a cold page |

Changes this needs in the code (spec gap G17): one queue in front of Laya instead of the in-process GPU lock, a shared
store instead of SQLite, and checks moved to a background worker.
