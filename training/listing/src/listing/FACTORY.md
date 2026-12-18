# Label factory: training labels for the listing model

Per-site list specs (XPaths) written by an AI model, checked by code and on outlined tiles, then a blind second check
where the spec and the automatic pipeline disagree. Output: exact labels in the gold format of `README.md` ("Eval
gold"). If you train on labels from AI-written parsers, use a model whose licence allows training on its outputs.

## The process

| Step | Who / what | Command (`listing/factory.py ...`) | State of the site |
|---|---|---|---|
| 1. Seeds | scout agent (`factory_briefs/SCOUT.md`): verified list URLs per site, brand gate first | `check`, `probe`, `links`, `ingest <seeds.jsonl>` | `seeded` |
| 2. Fetch | daemon: every seed URL through Scrape.do (plain -> render -> super+render), a page 2 from `rel=next`, pre-screen (a repeated group of 3+), the pipeline's answer per page (`P2-D2-R`) | `fetchd [--workers 8]` | `ready` (or `failed`) |
| 3. Writer | one spec for the site, right on every page (`factory_briefs/WRITER.md` + gold rules 1-8) | `next --role writer`, `propose`, `outline`, `find`, `xpath`, `apply --shots`, `unusable`, `submit`, `giveup` | `writing` |
| 4. Checks | `submit` refuses on any code-check FAIL, on stale or missing tile checks (2+ pages looked at after the last edit), on a page with an unchecked kind of warning | inside `submit` | |
| 5. Agreement | the spec's labels against the pipeline's answer per page (same main list, types, sponsored entries) | inside `submit` | all agree -> `done`; else `adjudicate` |
| 6. Judge | blind A/B per disputed page (`factory_briefs/JUDGE.md`): tiles, neutral diff, verdict A / B / neither | `next --role judge`, `shot`, `verdict` | `judging` -> `done`, or `fixing` |
| 7. Fix | the judge fixes the spec where it lost, or leaves a page out | `submit --fix`, `unresolved` | `done` |
| 8. Finalize | labels first, then the spec, then ONE manifest line (a line never points at half-written files) | `finalize()` | `done` |

Lead commands: `status`, `stats`, `reclaim [--minutes 45]` (a silent claim goes back to the queue). `STOP` in the root
closes the queue; `STOP_FETCH` ends the fetch daemon.

## Files (root = `FACTORY_ROOT`, default `<LISTING_OUT>\factory`)

| Path | What |
|---|---|
| `sites/<brand>.json` | the site: vertical, lang, pages, state, history, writer / judge, agreement per page |
| `pages/<pid>.html.gz` + `.json` | stored pages (lids = `common.parse_doc` preorder) |
| `pipe/<pid>.json` | the pipeline's answer per page (the second opinion) |
| `wip/<brand>/spec.json` | the writer's spec while in work; `labels_writer.json`, `shots.json` |
| `adj/<brand>.json`, `adj/<brand>.verdict.json`, `_keys/<brand>.json` | judge pack, verdict, the blind A/B key (judges never read `_keys`) |
| `labels/<pid>.json` | finished labels, with `provenance` (writer model, tile-checked, agrees with pipeline, adjudicated) |
| `specs/<brand>.json` | the final spec per site |
| `manifest.jsonl`, `stats.json` | one line per finished site; totals by group and language |
| `claims/`, `shots/` | claim locks, outlined tiles |
| `api/convos/<run>/<brand>.<role>.json` | API route only: each conversation, saved after every complete round |

Calibration on 20 eval1 sites (gold known): `factory_calib.py setup|score` with `FACTORY_ROOT=OUT\factory_calib\<name>`.

## Route 1: coding agents

Start worker sessions with `factory_briefs/WORKER.md` (writer and judge in one session) or the role briefs; each
session runs the commands above through its shell, reads tiles with its Read tool and writes the spec with its Write
tool. The lead watches `status` and runs `reclaim`.

## Route 2: an AI model's API (`listing/factory_api.py`)

The same commands as tools (each runs `factory.py <command>` in a subprocess, so claims, checks and files are the
factory's own), one conversation per site, the brief + gold rules as the system prompt. The model: any
OpenAI-compatible server (Ollama, vLLM, LM Studio or a hosted API) at `WRITER_BASE_URL` (default
`http://127.0.0.1:11434/v1`), `WRITER_MODEL` (default `qwen3.5-27b`); one `/chat/completions` call per round, the
commands as function tools.

```
.venv\Scripts\python.exe -I listing\factory_api.py run --model qwen3.5-27b --sites 4 --usd-cap 100 --max-rounds 40 --approved
.venv\Scripts\python.exe -I listing\factory_api.py calibrate --model qwen3.5-27b --usd-cap 25 --approved
.venv\Scripts\python.exe -I listing\factory_api.py spend --run <run id>
```

| Control | How |
|---|---|
| Approval | no client is built without `--approved` (or `FACTORY_API_APPROVED=1`) |
| Key | `WRITER_API_KEY`, optional (a local server needs none), from the environment or `.env` through `autoparser/core/secrets_env.py`; never printed |
| Money | `--usd-cap` per run id, counted from the ledger (so a resumed run counts what it spent); each call first reserves its worst case (input estimate + `max_tokens` output) and no call starts that could pass the cap; the run then stops cleanly |
| Ledger | one line per call in `OUT\ledger.jsonl`: kind `writer`, model, run, site, role, tokens (input, output, cached input), dollars |
| Rounds | `--max-rounds` per site; a writer that hits it gives the site up |
| Caching | the system prompt is one block with the same bytes for every site of a role, so a server's prompt cache can reuse it |
| Model | `--model` (default `WRITER_MODEL`, else `qwen3.5-27b`); prices from `WRITER_PRICE_IN` / `WRITER_PRICE_OUT` ($ per 1M tokens, default 0) or `--price in,out[,cached_in]` |
| Tool inputs | validated against each tool's schema before they run; a bad input comes back as an error result, never runs; a reply cut at `max_tokens` or refused never runs its tools |
| Parallel | `--sites` conversations at once; tiles through `render.browser_slot` (at most 4 browsers); `guard.wait_ok()` before `apply` / `shot` |
| Resume | re-run with the same `--run`: open conversations continue from their last complete round, then new sites are claimed (judge work first) |
| Tests | `.venv\Scripts\python.exe -I -m unittest discover -s listing\tests -v` (scripted fake client: rounds, bad input, cap, ledger, crash and resume, the chat/completions mapping) |

## Related: labels without new writing

`listing/expand_specs.py` runs the eval1 sites' existing specs (gold, approach E, calibration) on new pages of the
same sites and keeps a page when two independent specs agree, the gold spec among them. Output:
`<LISTING_OUT>\factory_expand\` (same label format, provenance `spec-expansion`).
