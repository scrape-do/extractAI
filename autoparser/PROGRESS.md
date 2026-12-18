# Autoparser: progress log

Build of the demo system in `SPEC.md` (demo: Mon 26 Oct 2026). Newest entries at the bottom of each section.

## Milestones

| # | When (24 Oct) | What | Status |
|---|---|---|---|
| 0 | 16:30 | Read spec, engine, fields, eval, candidates; Laya probe on 3 corpus pages (180-570 ms/page warm, 36 s cold load) | done |
| 1 | 16:45 | Core modules: settings, .env reader, URL key, Scrape.do fetcher + replay cache, Laya wrapper, parser runtime, overlap, routing state machine, SQLite store, event bus, writer agent, service | done |
| 2 | 16:50 | Test URLs: allbirds, brooklinen, ikea (sitemaps through Scrape.do) + 20 zillow homedetails URLs from the local corpus listing | done |
| 3 | 16:55 | Server (FastAPI) + UI (static HTML/JS, SSE) + demo driver; unit tests pass | done |
| 4 | 17:00 | First writer job on allbirds rejected (agreement 0.76): the stand-in Laya is noisy on several fields | done |
| 5 | 17:20 | Agreement/overlap scoped to the parser's fields; currency kind fixed; offline tool `tools/writer_try.py`; all 4 keys accepted offline | done |
| 6 | 17:03 | Run 1: record (95 URLs live): 4 stacks, 4 writer jobs, 4 parsers live (agreement 0.90-1.00) | done |
| 7 | 17:06 | Run 1: replay 1,900 requests from the UI button: K 25 -> 100/200, Laya calls saved 94%; Break on brooklinen -> repair v2 (12 s) | done |
| 8 | 17:12 | Persistence: restart keeps keys, parsers and K; field confidence rebuilt from the spec + comparisons | done |
| 9 | 17:13 | Run 2: reset + replay from the UI (the demo flow) with shuffled rounds: 5 noise repairs on allbirds/IKEA | done |
| 10 | 17:15 | Re-scored the 62 stored checks under 6 overlap variants (`tools/check_variants.py`); defaults moved to min conf 0.8 + Laya-empty skipped | done |
| 11 | 17:18 | Run 3 (final rules): 4 creates + only the forced repair; screenshots learning / building / active / repairing | done |
| 12 | 17:21 | 50-card layout check (compact cards above 12 keys); repair after a restart waits for 10 fresh samples (run 4) | done |
| 13 | 17:24 | README, evidence files, clean state (reset, default settings), server stopped | done |

## Decisions

| Topic | Decision | Why |
|---|---|---|
| Writer API | a language-model API with structured output (`json_schema`); this copy calls an OpenAI-compatible server (`POST {WRITER_BASE_URL}/chat/completions`, model `WRITER_MODEL`, the schema as `response_format`) | one JSON object per call, checked against the schema |
| Prompt caching | 2 breakpoints: system prompt (shared by every job) and the samples block (shared by a job's 2 calls) | the retry re-reads ~40-50k tokens from the cache |
| Laya model sharing | both page types point at one stand-in dir; load it once and hand the same instance to both types (`engine._by_type`) before `preload_specialists()` | engine would load the 644 MB checkpoint twice |
| Agreement scope | `AGREEMENT_SCOPE=covered`: judged on the parser's fields, plus `COVERAGE_MIN=0.5`. `all` = spec literal | the stand-in Laya is confident but inconsistent on some fields (allbirds sku = random text, rating = a shoe size; IKEA "Total reviews: 4" vs "5 Customer reviews"); with `all`, allbirds never gets a parser |
| Overlap rules | `OVERLAP_SCOPE=parser`, `OVERLAP_MIN_CONF=0.8`, `OVERLAP_LAYA_EMPTY=skip`. Spec literal = `all`, `0`, `count` | on 62 stored checks: 5 degrades + 1 instant repair instead of 12 + 3; a broken parser still scores 0 |
| Variants offered (run 2 checks) | 0/count: 12 degrade, 3 break · 0.5/count: 12, 3 · 0.5/skip: 7, 3 · **0.8/skip: 5, 1** (default) | switchable in the UI Settings panel |
| Retry | one retry when the spec is rejected, or accepted with mean overlap on the samples < `OVERLAP_HIGH` | cheap thanks to the cache |
| Demo rounds | rounds after the first shuffle each domain's URLs (seeded) | in replay a fixed order made every K-th request of a key hit the same page |
| Degraded -> Active | a check >= `OVERLAP_HIGH` returns DEGRADED to ACTIVE; K stays at 10 and climbs by the usual 3-in-a-row rule | spec leaves the way back open |
| Failed job | key back to LEARNING (Laya serves), retried after `N_LEARN` fresh samples; `MAX_JOBS_PER_KEY=4`, then LAYA_ONLY | bounds writer spend per key |
| Repaired parser | live at `K_AFTER_REPAIR=10`; a repair with fewer than `N_LEARN` samples held waits (Laya refills the stack) | caution after a break; restarts empty the in-memory stack |
| Writer budget | `WRITER_BUDGET_USD=25`, counted since the last reset; all-time spend in `data/writer_ledger.jsonl` | an all-time cap would have blocked the 26 Oct demo with this build's test spend |
| Break demo control | `POST /v1/keys/{key}/break` (UI "Break") points every selector at nothing and makes the next request a check | a repair is visible within one request |
| Sample HTML | in memory (gzip, last 2 x N_LEARN per key) for the writer and validation; on disk only with `STORE_HTML` (tested: 161 files in run 2) | spec: HTML stored only when STORE_HTML is on |
| Many keys | above 12 keys the cards switch to a compact layout (5 columns at 1920 px) | 50 domains in the demo |

## Open issues

- The stand-in Laya (`laya-ml-r5b`) fills some fields with confident junk; parsers cover 2-7 fields. Re-run
  `tools/writer_try.py --host <domain>` per domain once the specialists are in (`LAYA_MODEL_DIRS`), and check the
  overlap rules with `tools/check_variants.py` after a run.
- The 50-domain demo lists: record them once before the demo (`MODE=record`, ~1 credit per page, 10 with super proxy).
- Writer jobs run 6 in parallel (`AP_WRITER_PARALLEL`); with 50 domains the first parsers arrive over ~4-6 minutes.

## Requests for the engine owner (extractAI/ai)

- `engine._SPECIALISTS` loads one model instance per page type even when two types share a directory; please load once
  per directory (autoparser does it through `engine._by_type` before `preload_specialists()`).
- `pick_many` knows Laya's confidence for "none of these", but `parse()` drops it (`source = "laya:none"`). Exposing it
  would let a check tell "Laya is sure there is no value" from "Laya had no candidate".
- Bool fields: `source` carries the yes-probability (`laya:0.23`), not a confidence; autoparser maps it to |2p-1|.
