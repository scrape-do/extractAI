# Retraining the listing model (Laya-listing)

**Answer:** every quarter, collect exact labels from **new** sites (spec expansion, the label factory, later the
service's own list parsers), rebuild the page records, train from the live checkpoint (about 40 minutes on an RTX 3060),
choose the decode settings and fit the confidence gate on dev, pre-register, score once on a **fresh** sealed set, and
promote only when the new model beats the live one there by more than the noise. Then package, shadow, promote, with
rollback ready. Labels take Scrape.do fetches and AI agent time.

**What the model is.** The rule system (hand-written code plus a 27-weight scorecard) proposes the page's main list, its
entries and which entries are ads. Laya-listing, Laya fine-tuned on exactly labelled pages, gets that proposal in its
input, reads each entry and corrects it where it is sure. A page confidence (sure / likely / flagged) comes from seven
label-free checks. The live model, `r1`, was trained on 2,200 exact pages from 85 sites in 39 minutes on an RTX 3060.

**Where it stands (sealed test, 120 fresh pages, 12 Nov 2026; in the repo: `listing/results/2026-11-12-r1-sealed-test.md`).**

| Sealed test, 120 pages | Rules alone | Rules + Laya (`r1`) |
|---|---|---|
| Pages fully right (entries and types) | 72 (60.0%) | 73 (60.8%) |
| First and last entry right | 75.0% | 75.0% |
| Entries F1 | 0.953 | 0.960 |
| Entries flagged as ads that are real / ads caught | 48% / 22% | 76% / 31% |
| Confidence: sure or likely | | 57% of pages, 84% of those fully right; flagged pages 29% fully right |

The gains seen on dev (54 against 50 of 93 pages, with the settings chosen on those same pages) **did not carry over** to
fresh pages: +0.8 points, 95% interval -3.3 to +5.0. Laya's corrections improved the ad labels and little else.

**The main lesson for the next round.** All 2,200 exact training pages come from 85 sites, so the model learned those
sites' templates. The next round needs exact labels from many **new** sites (the label factory: 79 sites are fetched and
waiting in `OUT\factory`), and a dev set large enough that settings chosen on it hold up: 93 pages was too few.

Readers: engineers and agents. Paths: `OUT` = `LISTING_OUT` (default: `scrape-ai-listing` in the system temp folder), `RUN` = `LISTING_RUN`
(set your own; the default is the building PC's run folder), both read by `listing/common.py`. Commands run from the extractAI repo root with
its `.venv` (`python` below); in the hand-over copy the same files sit under `training/listing/src/listing/`.

## Files

| Path | What |
|---|---|
| `README.md` | this chapter |
| `gates.json` | the promotion rules, proposed from the sealed test above |
| `listing_gate.py` | candidate against live on a sealed set by `gates.json`; writes the gate report `package_model.py promote` needs |
| `src/` | verbatim copy of the code (60 files: the `ll_*` model code, the rule system, the label factory and its briefs, spec expansion, the sealed-set tools, `score.py`, `brand_split.py`, `guard.py`, `ai/candidates.py`, `autoparser/core/secrets_env.py`). Origins in `SOURCES.md` |
| `copy_src.py` | refreshes `src/` from the repo; `--check` says whether the copy is current |
| `smoke.py` | the copy alone runs: imports, records, one CPU training step, inference, decode, gate, score (see Tests) |

## Inputs a round needs (data, not in git)

| Need | Where | Made by |
|---|---|---|
| Live checkpoint | `RUN\models\ll-r1` (Laya layout, `model.safetensors` 647 MB) | `ll_run.py train` |
| Its measurements nets, decode settings, gate | `OUT\ll\models\r1.fnet.pt`, `r1.sel.json`, `r1.gate.json` | `train`, `ll_sel.py`, `ll_gate.py fit` |
| The rule system | `OUT\models\ranker2.json` (the ship pipeline's ranker), `OUT\models\fam_scorecard.json` (the 27 weights) | earlier phases (`rank.py`, `fam.py`) |
| Brand rule | `OUT\seeds\seen_brands_frozen.json` | `brand_split.py freeze` |
| Exact labels | `RUN\gold` + `RUN\pages` (eval1, 90), `OUT\materialised` + `OUT\learn_pages` (89), `OUT\factory_expand` (2,021), `OUT\factory` (when labelled) | see Labels |
| Weak pages | `OUT\labels2` (1,464; main-list question only) | `labels2.py` |
| Dev | `RUN\gold2` + `OUT\eval2_pages` (93 pages) | earlier phase |
| Sealed set | `OUT\gold3` + `OUT\eval3_pages` (120): **used for r1; never again for a candidate** | `EVAL4.md` process |

## Labels: four sources

| # | Source | Command | Cost (measured) | Trust | Status |
|---|---|---|---|---|---|
| 1 | **Spec expansion**: sites that already have two independently written specs; new pages of the same sites, kept when the specs agree (gold spec in the agreeing group), `code_checks` pass | `python listing/expand_specs.py survey`, `trust`, `run`, `stats` | 2,021 pages / 75 sites, about an hour | new pages: where gold and E specs agree, a third spec agrees 484 of 484 times; eval1: two specs written elsewhere that agree match the checked gold 36 of 40 times, hence the gold-spec rule | done; adds no new sites |
| 2 | **Label factory, coding agents**: one spec per new site, code checks, outlined tiles, blind judge on pages where the pipeline disagrees | `listing/FACTORY.md` route 1 (`factory.py ingest`, `fetchd`, workers with `factory_briefs/WORKER.md`) | agent quota, no money. Size runs to the quota: an overnight 20-agent swarm used up the weekly limit in 75 minutes | calibration: an AI model's specs (calib_a) = gold on 18 of 20 eval1 pages | 79 sites fetched and ready, none labelled yet |
| 3 | **Label factory through the API**: the same process as one API conversation per site | `python listing/factory_api.py calibrate --model qwen3.5-27b --usd-cap 25 --approved`, then `run --usd-cap <cap> --sites 4 --approved` | **not measured**: `calibrate` measures pages fully right against the eval1 gold and $ per site | as route 2 | built and tested with a fake client (15 tests); no API call yet: needs the owner's approval |
| 4 | **Production**: every list parser the service builds for a site is a spec, so the pages it parsed in the last three months are label candidates, kept when two sources agree | see below | credits 0 (pages already fetched) | as source 1, once a second source exists | to build |

**Production labels (source 4): what exists and what must be built.** The owner's question was how to retrain on the data
the service worked on in the past three months.

| Piece | Exists | Must be built |
|---|---|---|
| Run a list spec on any stored page | `spec.py` (`run_spec`), `gold_tool.materialise` | |
| Label a page by agreement | `expand_specs.label_page`: every spec runs, wrapper-equivalent comparison, `code_checks`, field cleaning, `scrub_pii` | a mode where the site's production spec takes the gold spec's place |
| A second source per page | spec expansion (a second spec), the factory (a written spec) | for parser-only sites: Laya-listing's own reading with the rule views hidden, or the page's own data (JSON-LD) as the second source |
| Pages and specs from the service | `training/export_store.py` exports requests, outputs, HTML pointers and verified parser specs for the detail page types | the service must keep list-page HTML (`STORE_HTML` is off; `minimal/` drops HTML) and each site's list spec with its version; `export_store.py` must learn `listing_page` |
| Into training | `ll_data.factory_like` reads any folder with `manifest.jsonl` + `labels/` + `pages/` | a set name in `ll_data.sources` (one entry, like `expand`) |
| Privacy and policy | `policy.json`, PII cleaning | pages fetched for customers stay out of training (`../README.md`, "Privacy") |

## The brand rule (`brand_split.py`)

A brand (`common.brand_of`: amazon.de and amazon.com are one) is on one side only. `training_allowed(url)` refuses the
dev and sealed brands; `eval4_allowed(url)` admits only never-seen brands of hash bucket 0 for a new sealed set. Every
fetch of the label factory and spec expansion goes through it (`factory.gate`), and `ll_data` marks every record
`allowed`; training reads only allowed records. Each quarter, after the fresh sealed set is built: add its folders to
`brand_split._held_now` (it reads only eval2/eval3 folders today), move the old `seen_brands_frozen.json` aside and run
`python listing/brand_split.py freeze` (it refuses to overwrite).

## The quarterly round

`N` = the round's name (`r2-2027q1`), `L` = the live model's name (`r1`). Every training and GPU inference step goes
through the GPU lock: `python listing/guard.py gpu-run <label> -- <command>`.

| # | Step | Command | Done when |
|---|---|---|---|
| 0 | Check | `python training/listing/copy_src.py --check` (hand-over copy current); `python listing/guard.py` | `COPY-OK`; guard shows no blockers |
| 1 | Labels | sources 1-3 above; `python listing/factory.py status`; `python listing/expand_specs.py stats` | new exact pages from **new** sites; `stats.json` written. Aim: several hundred new sites, not more pages of the 85 |
| 2 | Fresh sealed set | `listing/EVAL4.md`: `eval4_plan.py select`, `eval4_fetch.py`, blind gold writers (`gold_tool.py`), a seal file; then step "brand rule" | 120+ pages from never-seen brands, sealed before any model reads them |
| 3 | Bigger dev | the factory's dev brands (`sha1(brand) % 10 == 9`, `ll_data.brand_dev`) plus eval2 | 300+ dev pages from 100+ sites (proposal: 93 was too few) |
| 4 | Records | `python listing/ll_data.py build --sets eval1,learn,expand,factory,eval2,weak --workers 8` | each set prints its counts; errors under 5% (the build exits 1 otherwise) |
| 5 | Train | `python listing/guard.py gpu-run ll-N -- python -I listing/ll_run.py train --name N --sets eval1,learn,expand,factory,eval2,weak --init RUN\models\ll-L --epochs 4 --hide-views 0.3` | `OUT\ll\models\N.json` and `N.txt`; checkpoint `RUN\models\ll-N`; `python listing/ll_report.py L N` |
| 6 | Decode settings | `python listing/ll_sel.py N` | `OUT\ll\models\N.sel.json` |
| 7 | Confidence gate | `python listing/ll_gate.py fit N` | `OUT\ll\models\N.gate.json` with `target_reached: true` |
| 8 | Dev check | `python listing/ll_run.py pick --a L --b N` | N at least as good as L on dev. Dev never decides a promotion |
| 9 | Pre-register | `python listing/ll_final.py prereg --name N` | `OUT\final_preds\PREREG.md` + `prereg.json` (settings, gate, checkpoint hash) written **before** a sealed page is read |
| 10 | Sealed run, once | `python listing/guard.py gpu-run final -- python -I listing/ll_final.py run --sets <sealed set>`, then `score.py` on the written folders (`RESULT.md` shows the r1 run) | `READY.json`; score rows for N and for L on the same pages |
| 11 | Gate | `python training/listing/listing_gate.py --live-scores <L rows> --cand-scores <N rows> --gated <N's laya-listing-gated folder> --live-id L --cand-id N --out <round>/gate_N.json` | `DECISION: PROMOTE` (exit 0) |
| 12 | Package | `python minimal/tools/package_listing.py --ckpt <ll-N> --fnet <N.fnet.pt> --sel <N.sel.json> --gate <N.gate.json> --ranker OUT\models\ranker2.json --name N --out <folder>` (the hand-over's tool; `--help`) | the model folder for `models/listing_page/N/` |
| 13 | Shadow, promote, roll back | `python training/package_model.py shadow|promote|rollback --models-root <api>/models --page-type listing_page --model-id N [--gate-report <round>/gate_N.json] --url ...` | as in `../README.md`, "Switching with the live API" (same manifest, same `/v1/admin/reload`) |

**Which base.** Warm start from the live checkpoint (`--init`), as r1 started from r0b. Start again from Laya's base
(`--base laya`) after a change to the records format (`ll_data.VER`), to the sequence layout, or every 4th round.

**Today's sealed set is spent.** eval3 was scored for r1; a candidate scored on it again is tuned to it. The `sets`
names in `ll_data.sources` and `ll_final` know `eval3` only: a new sealed set needs its name added there (or its files
placed under the eval3 names in a fresh `OUT`).

## Gates before a new model goes live (`gates.json`)

Every rule is checked on a fresh sealed set, candidate and live model scored on the same pages (`listing_gate.py`).

| Rule | Proposed | r1 on the sealed test |
|---|---|---|
| Pages fully right | candidate beats live by more than the noise: paired bootstrap over the pages (10,000 resamples), the low end of the 95% interval of candidate minus live above 0. On 120 pages that is about 4 points or more | 60.8% (rules alone 60.0%; +0.8, interval -3.3 to +5.0: not a win) |
| First and last entry right | not below live | 75.0% |
| Entries F1 | not below live by more than 0.005 | 0.960 |
| Ad precision (entries flagged as ads that are real) | 0.70 or more, and not below live by more than 0.05 (checked with 10+ flagged entries) | 0.76 |
| Ad recall | not below live by more than 0.05 | 0.31 |
| Sure or likely pages fully right | 0.80 or more, not below live by more than 0.03 | 0.84 |
| Sure or likely share of pages | 0.45 or more | 0.575 |

A dev result never gates: it is where settings are chosen, so it flatters (dev said 93% for "sure or likely"; the sealed
set says 84%).

## Investment

M = measured, E = estimate, n/m = not measured yet.

| Item | Amount | Basis |
|---|---|---|
| Labels, spec expansion | 2,021 pages / 75 sites, about an hour | M, 12 Nov |
| Labels, factory with coding agents | agent time; minutes per site n/m | M |
| Labels, factory through the API | per site **n/m**: `factory_api.py calibrate` measures it on the 20 calibration sites; runs are capped (`--usd-cap`) | built, not run |
| One training round | 39 minutes on an RTX 3060 12 GB: 4 epochs of about 9 minutes over 2,200 exact + 1,464 weak pages, plus dev passes | M (`OUT\ll\models\r1.json`) |
| Records | CPU, about 2 s a page (3 small pages in 6.6 s) | M (smoke) |
| Sets today | train 2,200 exact pages / 85 sites (eval1 90, learning 89, expansion 2,021) + 1,464 weak; dev 93; sealed 120 pages / 120 domains (265 ads on 26 pages) | M |
| Fresh sealed set per quarter | 120+ pages, blind gold writers (eval3 used 7) | agent time n/m |
| Engineer or agent time | 2-4 days a round once labels exist | E |

## Rules

- **Dev against sealed.** Settings and the gate are chosen on dev; the sealed set is read once per candidate, after
  `prereg`. Build a fresh sealed set each quarter. Never open a sealed set's gold or pages while building or tuning.
- **Personal data.** Labels keep only the contract's field names (`norm.KIND`); real-estate, classifieds, vehicle and
  directory cards carry no company or author field; `factory.scrub_pii` removes phone numbers; every model sequence
  masks phones and e-mails (`ll_feat.mask_pii`). No agent, recruiter or seller name and no phone number in any label,
  export or report.
- **Licence.** If you train on labels from AI-written parsers, use a model whose licence allows training on its outputs.
- **One GPU job at a time.** Every GPU step goes through `python listing/guard.py gpu-run <label> -- <command>` (the
  PC's driver reset itself under two concurrent jobs). `guard.wait_ok()` also holds work while memory or disk is short.
- **No test brand in training.** `brand_split.training_allowed` is checked at fetch time and again when records are built.

## Tests

| Test | Command | Result (12 Nov 2026) |
|---|---|---|
| The folder's tests, including the listing ones | `python -m unittest discover -s training/tests` | see `../README.md`; the listing smoke test runs when its data variables are set |
| Smoke: the copy alone retrains | set `LL_SMOKE_RUN`, `LL_SMOKE_MODELS`, `LL_SMOKE_FROZEN`, `LL_SMOKE_CKPT` (optional `LL_SMOKE_FNET`, `LL_SMOKE_SEL`, `LL_SMOKE_GATE`), then `python -I training/listing/smoke.py` | `SMOKE-OK`, about 1.5 minutes on CPU (below) |
| The API route | `python -m unittest discover -s listing/tests` | 15 tests OK |

**Smoke run, 12 Nov 2026** (CPU, the live model r1, from a folder outside the repo so nothing loads from `listing/`):
49 modules import from `src/`; records of 3 eval1 pages (adzuna, aljazeera, amazon.de) in 6.6 s; one training step on 3
rows with 35 labelled choices in 26.5 s, loss 7.1e-5 to 5.3e-6; inference with the rule views shown and hidden, decode
with r1's settings, the gate and the score in 58 s. adzuna and amazon.de (13 of 13 ads) come out fully right, aljazeera
misses 2 of 19 entries; the gate says flagged, flagged, likely. The smoke test turns CPU autocast off: the model code
asks for float16 autocast (written for the GPU), which on this CPU made one training step run past 14 minutes. The
copied code itself is unchanged.

## Not covered here

- The production label source (source 4): the pieces to build are in its table.
- A run of `factory_api.py calibrate` (needs the API approval), so the API route's cost per site.
- Adding a new sealed set's name to `ll_data` / `ll_final` / `brand_split._held_now` (small code changes, listed above).
- `package_listing.py` and the engine code that serves the listing model in `minimal/` (the hand-over agent's part).
