# Train the list-page model on your own pages

The list-page model reads search results, categories and other pages with many entries. Plain rules propose the main list, its
entries and which of them are ads. The model reads each entry with that proposal and corrects it where it is sure. A page
confidence (sure, likely, flagged) comes from checks that need no answer key.

**What makes it better:** exact labels from many **different** websites. More pages of the same websites teach it their
templates and little else. So collect a few pages from each of several hundred websites, not hundreds of pages from a few.

Training takes less than an hour on a graphics card with 12 GB of memory. Collecting the labels is most of the work.

Something simpler? For products there is [one command](../../docs/make-it-yours.md#train-it-on-your-pages).

## Files

| Path | What |
|---|---|
| `src/` | the code: the model, the rules, the label tools and their briefs, the scorer. A copy of the repository's `listing/` and what it imports, listed in `SOURCES.md` |
| `copy_src.py` | refreshes `src/`; `--check` says whether the copy is current |
| `gates.json`, `listing_gate.py` | the rules a new model has to pass, and the script that checks them |
| `smoke.py` | checks that the copy runs on its own: records, one training step, reading, scoring |

Two folders hold your data, and neither is in git: `RUN` (`LISTING_RUN`: pages, answer keys, checkpoints) and `OUT`
(`LISTING_OUT`: labels, records, scores). Set both, then run everything from the repository root with the Python of its `.venv`.

## Where the labels come from

| Source | How | Trust |
|---|---|---|
| **New websites** | an AI model writes, once per website, where its entries are. Code checks every page, and where the result differs from the rules, a second reader decides without knowing which answer is whose ([FACTORY.md](../../listing/FACTORY.md)) | exact |
| **More pages of websites you have** | two descriptions of the same website, written separately, run on new pages; a page counts when both agree (`python listing/expand_specs.py survey`, `trust`, `run`, `stats`) | exact, but no new websites |
| **The page's own data** | markup lined up with the entries (`python listing/labels2.py`) | weak: teaches only which list is the main one |

If you train on labels from AI-written parsers, use a model whose license allows training on its outputs.

## The steps

`N` is the name of the new model, `L` the name of the one you serve. Steps on the graphics card run through
`python listing/guard.py gpu-run <label> -- <command>`, so that two never run at once.

| # | Step | Command | Done when |
|---|---|---|---|
| 0 | Check | `python training/listing/copy_src.py --check` | `COPY-OK` |
| 1 | Labels | the sources above; `python listing/factory.py status` | several hundred new websites |
| 2 | A sealed test set | [EVAL4.md](../../listing/EVAL4.md) | 120 or more pages of websites no model has seen |
| 3 | A set for settings | the websites `ll_data.brand_dev` sets aside | 300 or more pages of 100 or more websites |
| 4 | Records | `python listing/ll_data.py build --sets eval1,learn,expand,factory,eval2,weak --workers 8` | errors under 5% |
| 5 | Train | `python -I listing/ll_run.py train --name N --sets eval1,learn,expand,factory,eval2,weak --init RUN\models\ll-L --epochs 4 --hide-views 0.3` | a checkpoint in `RUN\models\ll-N` |
| 6 | Settings | `python listing/ll_sel.py N` | `OUT\ll\models\N.sel.json` |
| 7 | Confidence | `python listing/ll_gate.py fit N` | `N.gate.json` says `target_reached: true` |
| 8 | Compare | `python listing/ll_run.py pick --a L --b N` | N is at least as good as L |
| 9 | Write down what counts as a win | `python listing/ll_final.py prereg --name N` | `prereg.json`, before anybody opens the sealed set |
| 10 | Read the sealed set, once | `python -I listing/ll_final.py run --sets <sealed set>`, then `listing/score.py` for N and L | scores for both on the same pages |
| 11 | Decide | `python training/listing/listing_gate.py --live-scores <L rows> --cand-scores <N rows> --gated <N's folder> --live-id L --cand-id N --out <folder>/gate_N.json` | `DECISION: PROMOTE` |
| 12 | Package | `python minimal/tools/package_listing.py --ckpt <ll-N> --fnet <N.fnet.pt> --sel <N.sel.json> --gate <N.gate.json> --ranker OUT\models\ranker2.json --name N --out <folder>` | a model folder |
| 13 | Switch | `python training/package_model.py shadow`, `promote` or `rollback` with `--page-type listing_page --model-id N --gate-report <folder>/gate_N.json` | [as for the other models](../README.md#switch-without-a-gap) |

**Which model to start from.** Continue the one you serve (`--init`). Start again from Laya (`--base laya`) after a change to the
form of the records.

## What a new model has to pass

`gates.json` holds the rules. Both models read the same fresh sealed set, and the new one has to:

- get more pages completely right, by more than chance explains;
- find the first and the last entry at least as often;
- flag ads as well as before;
- keep its promise: at least 80% of the pages it calls sure or likely are completely right.

The set you chose the settings on never decides. It flatters every model that was tuned on it.

## Rules

- **A sealed set is read once per model.** Build a new one for the next.
- **No website on both sides.** `brand_split.training_allowed` refuses the websites of the test sets when a page is fetched and
  again when the records are built.
- **Personal data.** Labels keep only the fields of a list entry. Names of agents, recruiters and sellers and all phone numbers
  stay out of labels, exports and reports.

## Tests

| Test | Command |
|---|---|
| The folder's tests | `python -m unittest discover -s training/tests` |
| The label tools | `python -m unittest discover -s listing/tests` |
| The copy runs on its own | set `LL_SMOKE_RUN`, `LL_SMOKE_MODELS`, `LL_SMOKE_FROZEN` and `LL_SMOKE_CKPT`, then `python -I training/listing/smoke.py`: `SMOKE-OK` in about two minutes, without a graphics card |
