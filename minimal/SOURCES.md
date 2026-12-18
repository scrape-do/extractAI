# Where each file came from

Every copied file comes from extractAI commit **`069955705fe4e8a23feeed0639e31eb930469eaf`** (10 Nov 2026);
all sources were committed and clean when copied. "Blob" is the source
file's git blob at that commit (`git rev-parse 0699557:<path>`), so `git log <path>` after that commit shows the fixes to
carry over. "Lines changed" counts `diff` lines (`<` + `>`) between the source and the copy.

To carry a later fix over: `git diff 0699557 HEAD -- <source>` in extractAI, apply it to the copy, rerun
`python -m unittest discover -s tests` and `tools/compare_engine.py` (README.md, "Checks after a change").

## The Laya engine (`engine/`, from `ai/`)

| Copy | Source | Blob | Lines changed | What changed |
|---|---|---|---|---|
| engine/engine.py | ai/engine.py | 28be43d7b578 | 0 | none |
| engine/candidates.py | ai/candidates.py | 0e95ac31ed5e | 0 | none |
| engine/cand_modes.py | ai/cand_modes.py | 75bd321746fe | 0 | none |
| engine/fields.py | ai/fields.py | 17e2ad1a1015 | 0 | none |
| engine/dates.py | ai/dates.py | 5ae9e93b62e0 | 0 | none |
| engine/product_finders.py | ai/product_finders.py | afefc4b707fb | 0 | none |
| engine/spans.py | ai/spans.py | 9f91b42b3f69 | 0 | none (off: SPANS=0; imported lazily, never loads its model) |
| engine/page_shot.py | ai/page_shot.py | a42ea7d082ab | 0 | none (screenshots for the parser builder) |
| engine/evalsame.py | ai/eval.py | 93094b1bb325 | cut | only `norm`, `as_instant`, `as_day`, `_day_close`, `same`, byte-identical (checked with `ast`); the corpus evaluation around them is left out so the import never loads a model |

## The service core (`core/`, from `autoparser/core/`)

| Copy | Source | Blob | Lines changed | What changed |
|---|---|---|---|---|
| core/routing.py | autoparser/core/routing.py | c4226418d80b | 0 | none |
| core/urlkey.py | autoparser/core/urlkey.py | 0a05ae827d5c | 24 | 18 Dec: template keys (`host\|type\|pattern\|tN`): `template_of`, `base_of`, `with_template`; `split_key` drops the suffix |
| core/checks.py | autoparser/core/checks.py | 8c393d4dacd0 | 0 | none |
| core/htmlreduce.py | autoparser/core/htmlreduce.py | ec494835470f | 0 | none |
| core/store.py | autoparser/core/store.py | 017f2a364a10 | 18 | 18 Dec: template and resolution columns on `keys` and `requests` (old databases gain them by `ALTER TABLE` on open), `set_key_sig` |
| core/backend.py | autoparser/core/backend.py | f260b605eb94 | 0 | none |
| core/parser_runtime.py | autoparser/core/parser_runtime.py | 96b465ff9789 | 2 | path comment |
| core/sources.py | autoparser/core/sources.py | f1ec11d006a9 | 2 | path comment |
| core/visual.py | autoparser/core/visual.py | eea2b200e161 | 10 | path comment; `save()` returns an absolute path when the job folder is on another Windows drive than `<data>/shots` (the source raises ValueError there: the same bug is in extractAI, not fixed there) |
| core/overlap.py | autoparser/core/overlap.py | 1f8e59705c19 | 4 | `from eval import same` -> `from evalsame import same` |
| core/writer.py | autoparser/core/writer.py | cda4174310be | 12 | the agent brain branches (PARSER_BRAIN=agent: coding agents answer the build turns) removed; docstring. This copy calls the writer model on an OpenAI-compatible server |
| core/events.py | autoparser/core/events.py | 55dde09d0d6f | 11 | `AP_EVENTS_LOG=0` turns the events file off; docstring |
| core/secrets_env.py | autoparser/core/secrets_env.py | 038a77c7a45c | 8 | .env lookup: `AP_ENV_FILE` or this folder's `.env` (no workspace fallback path) |
| core/fetcher.py | autoparser/core/fetcher.py | 0b5d629cf9a3 | 69 | replay/record page cache removed: a fetch is always live; endpoint cache kept |
| core/settings.py | autoparser/core/settings.py | 38284d7c3aeb | 90 | 18 Dec: TEMPLATES, TEMPLATE_*, TYPE_MARGIN, URL_MIN, ROUTER, ROUTER_MIN, ROUTER_CONFIRM, MAX_TEMPLATES, SPLIT_MIN; paths point at this folder; demo, agent brain, MODE, failure-capture and custom-site settings removed; budget wording ("all jobs in this database": there is no reset here) |
| core/service.py | autoparser/core/service.py | 159484aed60c | 726 | 18 Dec: a key per template, `page_type` "auto", the router only when needed, the guard, the split, resolution metadata (core/templates.py); `scrape(url, page_type, html=None)`: a request may bring its HTML; removed: demo runner, custom sites, Break, reset, failure capture and harvest, agent-brain budget exemption; budget message wording |
| core/laya.py | autoparser/core/laya.py | a2dde5c05645 | rewritten (177) | same engine settings, engine call and confidence rules (`field_conf`, currency rule, verbatim); models come from `core/models.py`; a page type without a model is refused; `PriorityLock`: a request takes its model once it holds the lock, a reload's smoke parse goes ahead of queued requests; a model's fields.json is installed with the model it belongs to (`fields_of`, `install_fields`) |

Written for minimal (18 Dec 2026, sites with several structures; no autoparser source, not mirrored there yet):

| File | What it does |
|---|---|
| core/signature.py | a page's template signature (class tokens, tags, data-* names, test ids, JSON-LD and og types; regex passes, no DOM parse) and the similarity of a page to a template |
| core/templates.py | which key a page belongs to: URL words, signature scores, the router when they cannot decide, page_type_mismatch |
| core/pagetype.py | the page-type router as the service asks it (the engine's `router_page_type`, or an installed hook) |

## The listing engine (`listing/`, from the research folder `listing/`)

The research folder `extractAI/listing/` was not in git on 12 Nov 2026 (untracked), so these rows carry no blob.
"sha256" is the first 12 hex digits of the sha256 of the source file's bytes on that day; the training folder's own
copy table (`training/listing/SOURCES.md`) shows the same values. `python tools/listing_sync.py --repo <extractAI>`
makes the copies and prints these rows; with `--check` it says which copy is out of date. Three kinds of copy:
verbatim (byte for byte), patched (the whole file with the listed text replacements), trimmed (only the named top-level
definitions, each character for character, under a new header). Training, scoring, gold and dev-set code is what the
trimmed copies leave out.

| Copy | Source | sha256 | Kind | What changed |
|---|---|---|---|---|
| listing/dom.py | listing/dom.py | `a49a6f3401d1` | verbatim | none |
| listing/groups.py | listing/groups.py | `ebe82a3fe8e3` | verbatim | none |
| listing/assemble.py | listing/assemble.py | `38c2e08e70db` | verbatim | none |
| listing/assemble2.py | listing/assemble2.py | `696bd18a1827` | verbatim | none |
| listing/embedded.py | listing/embedded.py | `9bd851c50125` | verbatim | none |
| listing/ads.py | listing/ads.py | `630fd1b5cf25` | verbatim | none |
| listing/lfields.py | listing/lfields.py | `986b824cad7b` | verbatim | none |
| listing/norm.py | listing/norm.py | `5ae0f186cbeb` | verbatim | none |
| listing/approach_d.py | listing/approach_d.py | `e1577460a1e4` | verbatim | none |
| listing/p2.py | listing/p2.py | `c0ecbd5f19c9` | verbatim | none (its optional validity and type models are never loaded: `p2.make(validity=False, ...)`) |
| listing/ll_feat.py | listing/ll_feat.py | `4853429efee1` | patched | 2 replacements: `import score` is optional (the scorer is not shipped); and in `build`, without gold, the page's lid map is built and held where the scorer's document object held it (the code keys sets by `id(element)`, and an element's id is only its own while something refers to the element) |
| listing/common.py | listing/common.py | `d7df22648a27` | trimmed | kept page_id, _XML_DECL, parse_doc, lid, by_lid, SKIP_TAGS, ws, text_of, norm_text, TRACKING, canon_url, reg_domain, brand_of, jdump, jload. New header: the page store is memory only (`MEM`, `load_page`); the disk store, the spend ledger and the secret reader are left out |
| listing/rank.py | listing/rank.py | `59b02a857eba` | trimmed | kept KEYS, vec, load (training left out) |
| listing/ll_model.py | listing/ll_model.py | `4e4bbb8a2d2b` | trimmed | kept encode_rows, collate, forward_sets, batches, predict, sha16 (load, train, save left out) |
| listing/ll_run.py | listing/ll_run.py | `62919142358b` | trimmed | kept the sequence builders and the decoder: MAX_LEN, GCAP, VCAP, CCAP, W, G_INS, C_INS, ROLE_TXT, NONE_TXT, MAXV, ADRULE_FRONT, UNK, HEAD_RE, AD_TAIL, SC_HEAD, hide_line, view_digest, _mask, net_probs, q1_used, group_row, card_rows, pool_key, DEFAULT, SHIPLIKE, _ads, decode (training rows, scoring, search and the batch inference loop left out) |
| listing/ll_sel.py | listing/ll_sel.py | `5b1fd24f374f` | trimmed | kept decode2 (the settings search on dev pages left out) |
| listing/ll_gate.py | listing/ll_gate.py | `833180a6f6ad` | trimmed | kept NUM, RANGE, TOTAL, SIZE_KEYS, CHECKS, CHECK_TEXT, _int, count_hints, _own, signals, apply (fitting the gate on dev pages left out) |
| listing/ll_final.py | listing/ll_final.py | `fa61eb7a3dd6` | trimmed | kept _entity, _write, _blocks. New header: `_dump` keeps the output in memory instead of writing a file (the sealed-test runner left out) |

## Tests (`tests/`, from `autoparser/tests/`)

| Copy | Source | Blob | Lines changed | What changed |
|---|---|---|---|---|
| tests/test_routing.py | autoparser/tests/test_routing.py | 443f86928770 | 2 | imports `_testenv` (data folder = a temp folder) |
| tests/test_urlkey.py | autoparser/tests/test_urlkey.py | 14e35d45d2b8 | 2 | imports `_testenv` |
| tests/test_parser_runtime.py | autoparser/tests/test_parser_runtime.py | fe3e2c3999d3 | 2 | imports `_testenv` |
| tests/test_sources.py | autoparser/tests/test_sources.py | cf0071d8a74c | 2 | imports `_testenv` |
| tests/test_checks.py | autoparser/tests/test_checks.py | 36d63071ca73 | 2 | imports `_testenv` |
| tests/test_backend_visual.py | autoparser/tests/test_backend_visual.py | cc060c51aaec | 22 | imports `_testenv`; skips the pillow test without pillow; a test for tiles saved on another drive than `<data>/shots` |
| tests/test_writer_loop.py | autoparser/tests/test_writer_loop.py | d367986a041c | 19 | imports `_testenv`; skips without pillow; the failure-capture grading test became an outputs test |
| tests/test_service_sources.py | autoparser/tests/test_service_sources.py | eec51ffad947 | 25 | imports `_testenv`; page types stubbed; Break test removed; tests for requests that bring HTML and unknown page types added |

## Background docs (`docs/`, copied)

| Copy | Source | Blob | Lines changed | What changed |
|---|---|---|---|---|
| docs/MODELS.md | docs/MODELS.md | 5f6207315124 | 2 | a header line saying where it came from |
| docs/LAYA-SERVING.md | docs/LAYA-SERVING.md | 20be4ae31157 | 2 | a header line saying where it came from |

## New in this folder (no source)

| File | What |
|---|---|
| server.py | the FastAPI app: tier 1 routes, tier 2 routes from autoparser/server.py (demo, UI, SSE, custom, agent routes left out); API and admin tokens, body-size limit, metrics route |
| core/config.py | tier 1 settings from the environment (`SDOAI_*`) |
| core/models.py | the models contract: manifest checks, load with sha256, smoke parse, atomic reload, shadow model |
| core/metrics.py | request counts and latency per endpoint, page type, route, model (JSON and Prometheus text) |
| smoke/*.html, *.json | made-up product and listing pages for the smoke parse (no real shop, property or person) |
| smoke/listing_page.html, listing_page.json | the made-up category page of the listing model: 12 products, 2 sponsored products inside the results, 1 promo tile that is not an entry |
| listing/lserve.py | the serving path of a listing page: loads a listing model folder, runs the `rules` engine or the `rules+laya` path for one page held in memory (the research code's page loop, `ll_run.infer` and `ll_final.run`, is batched over stored pages with a disk cache and worker processes; this is that loop for one page, calling the copied functions unchanged), the served contract, the smoke check |
| core/listing.py | a listing model in the models contract: sha256 of every file before load, fallback to the rules when Laya-listing cannot load, the listing lock, the request path, flagged-host counters |
| tools/package_listing.py | builds a listing model folder from a trained round (`--ckpt --fnet --sel --gate --ranker --name --out`): checkpoint files, the measurements net as safetensors (no pickle), both scorecards, decode and gate settings, the smoke page, `model_card.json` with every file's sha256 |
| tools/compare_listing.py | sends stored listing pages to a running service and compares entries, types, blocks and confidence with reference outputs (the research path, or answers saved from another model); prints the latency |
| tools/listing_sync.py | copies the listing engine's inference code from the research folder (verbatim, patched, trimmed) and checks the copies |
| tests/test_listing.py, tests/_listing_fixture.py | the listing engine without trained files: a model folder of invented numbers and a stand-in for the model forward; the rules engine, the rules+laya path, the contract, phone and e-mail masking, the package tool, the models contract for a listing model (digests, fallback, reload) and the routes |
| tests/test_models.py | the models contract without weights (manifest errors, load, swap, keep on failure, unload, shadow, filter), a bad sha256 through the real loader, a failing smoke parse, a request queued across a swap, the priority lock, a failed reload keeping the old field list, a swap installing and a swap back restoring it |
| tests/test_server.py | the HTTP layer: which route needs which token, the local opt-in (never for forwarded requests), 413, metrics, docs off |
| tests/_testenv.py | imported first by every test: AP_DATA_DIR = a temp folder, removed at exit (tests never write ./data) |
| tools/compare_engine.py | field-by-field check against the full repo's Laya path on the held-out test pages |
| tools/reload_check.py | hot reload under traffic, and failed reloads (`--expect-fail`) |
| tools/tier2_compare.py | parser runtime check against the full repo on stored specs and cached pages |
| tools/builder_dry_run.py | tier 2 end to end until the writer call, nothing spent |
| bundle.py | builds the hand-over folder (code + hard-linked models + manifest) |
| requirements.txt, requirements-cpu.txt, requirements-cuda.txt, requirements-builder.txt | every package pinned with the sha256 of every published wheel (generated from PyPI and the PyTorch index, 10 Nov 2026) |
| Dockerfile.cpu, Dockerfile.cuda, .env.example, .dockerignore | deployment (Dockerfiles untested: no Docker on the build PC) |
| docs/RULES-AND-GAPS.md | rules and known gaps quoted from extractAI's start-here guide (blob 43f124029c0a; its rules are in `AGENTS.md` now), `specs/failure-capture.md` (9fda07aa2921, plus the section 5 status line of 11 Nov 2026) and `specs/ai-parsing-spec.md` 12.1 (336c3d4eede6) |
| skills/parser-builder/SKILL.md | the parser builder for engineers and their AI agents, any model. Facts from `core/writer.py` (system prompt verbatim, schema), `core/parser_runtime.py`, `core/checks.py`, `core/visual.py`, `core/htmlreduce.py`, `core/backend.py`, extractAI `specs/ai-parsing-spec.md` 8-9, `backend_probe/FINDINGS.md`, `docs/MODELS.md`, `reports/AI parsing competitors.md`, `specs/failure-capture.md` and `listing/README.md`, `listing/NOTES.md`, `listing/ads.py`, `listing/dom.py`; its list-spec runtime is `listing/spec.py` without the gold-only parts (identical output on the 89 per-site specs of the listing evaluation). Blind-tested 11 Nov 2026 |

## Left out, and why

| Source | Why it is not core |
|---|---|
| listing/ (everything else: ll_data.py, score.py, the training and search parts of ll_run / ll_model / ll_sel / ll_gate, factory, gold tools, spec.py, eval pages and gold) | training, scoring, label building and the evaluation sets of the listing research: not serving. The per-site list parser runtime (`spec.py`) is described in skills/parser-builder/SKILL.md 5.3 and is not ported yet |
| autoparser/core/agent_brain.py | coding agents as the parser builder (they answer the build turns over HTTP): the demo's no-API-key path; production builds call the writer model's API |
| autoparser/core/custom.py | sites added live from the demo UI |
| autoparser/core/failures.py | failure capture: keeps AI-written parsers' answers as training labels (if you train on them, use a model whose licence allows training on its outputs); training, not serving |
| autoparser/demo_run.py, demo_urls*.json, ui/, tools/ | demo runner, URL lists, dashboard and playground, offline tools |
| replay/record cache in fetcher.py | demo only: replays recorded pages without credits |
| ai/ (everything else) | training, evaluation and research scripts |
| models laya-ml-r5b, prod-elements, prod-v6/7/8 | the October generalist and old product experiments (docs/MODELS.md) |
