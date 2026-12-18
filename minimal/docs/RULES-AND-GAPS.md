# Rules and known gaps that travel with this service

Copied so this folder is self-contained. Sources, all at extractAI commit 0699557: the repo rules (blob 43f124029c0a; they are in `AGENTS.md` now),
`specs/failure-capture.md` (blob 9fda07aa2921; the section 5 status line from the working tree of 11 Nov 2026), `specs/ai-parsing-spec.md` section 12.1 (blob 336c3d4eede6).

## Rules

| Rule | Source text |
|---|---|
| Training on labels from AI-written parsers | If you train on labels from AI-written parsers, use a model whose licence allows training on its outputs. Labels from page markup are free to use |
| Personal data | "Real-estate pages carry agent names and phone numbers: keep them out of reports, releases, logs you share and training exports." (repo rules). failure-capture.md: "Keep product pages only until a PII review; never train on agent contacts." |
| Secrets | "Secrets live in `.env` only: never commit, print or log a value." (repo rules); `core/secrets_env.py` reads and redacts them |
| Verticals | "E-commerce and real estate stay apart in models, data, training and packs." (repo rules) |

## Known gaps that matter in production (spec section 12.1, rows copied verbatim)

| # | Gap | Evidence | Effect |
|---|---|---|---|
| G2 | original_price is the weakest field: 33% right / 62.5% wrong on the sealed set, filled on 32 of 152 pages without one | sealed score | wrong discounts |
| G3 | Brand 78.5%, SKU 76.9% (SKU filled on 54 of 111 pages that show none), review count 60% empty | sealed score | |
| G13 | Laya route responses carry no `sources` or `missing`; parser routes return only spec fields: response shape depends on the route | `service.scrape` | clients must handle both |
| G14 | Live checks use Laya as the referee although Laya is wrong ~10% of the time: noise repairs (5 on two sites in run 2) are damped by min conf 0.8, skip-empty and `skip_laya`, not removed | README run 2 | spend on false repairs |
| G15 | Client-rendered pages screenshot blank with scripts off; with no renderable page the visual check is skipped and acceptance needs no screenshot verdict | `reasons()` only checks `if v["pages"]` | SPA sites get weaker builds |
| G16 | Sample HTML is memory-only: a restart empties stacks; repairs wait for 10 fresh Laya samples | README, `defer_repair` | Laya load after restarts |
| G17 | One GPU lock, one SQLite connection, in-process state: no horizontal scaling as built | `laya.py`, `store.py` | port needs a queue and a shared store |
| G19 | Regex in specs runs on a backtracking engine with no time limit | `parser_runtime._apply_regex` | inferred ReDoS risk |
| G20 | No retention or TTL on requests, caches, screenshots or the failure store | 10.2 | storage growth, PII |

What this copy changes about them: nothing in the engine or the parser runtime (the answers are verified identical to
the full repo). G17 still holds: one process, one model lock, SQLite. Tier 1 scales by processes or machines;
tier 2 stays one process until it has a shared store and one job queue. G20: rotate `data/events.jsonl`, the SQLite
tables and `data/shadow/` yourself (README.md, Operating notes).
