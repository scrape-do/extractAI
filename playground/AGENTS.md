# The playground, for agents: run it, test it, change it

Read [README.md](README.md) first (what it is, the controls, how to add a UI). This file is the working manual.

## The folder

| Path | What |
|---|---|
| `server.py` | the FastAPI server: the API (`/pg/*`) and the pages (every `ui/<name>/` folder) |
| `core/state.py` | config, keys (masked, never logged), the event bus, the counters |
| `core/mock.py` | mock mode: plays a fixture run, answers Parse once from fixture samples |
| `core/live.py`, `core/providers.py` | live mode: the models (over `minimal/`), the parser writer's providers |
| `core/uis.py` | the UI folders, the default UI, the mock fixture choice |
| `fixtures/` | `run_generic.jsonl` + `parse_samples_generic.json` (made-up shops, the default), `run_demo.jsonl` + `parse_samples.json` (assembled from stored pages of real shops; not in the public copy), `shots/` (page cards and screenshots); `build_fixtures.py` builds the real one, `make_generic.py` the generic one from it |
| `skills/parser-writer/SKILL.md` | the parser writer's instructions, for every provider |
| `ui/shared/` | the Scrape.do engine and look: `core.js` (state, API, events, settings, demo, the 2D \| 3D switch, the map's tooltips), `icons.js`, `sdo.css` (tokens, light and dark), `fonts/` (Geist, OFL), `brand/` (logos), `demo-run.json` + `shots/` (the in-page demo) |
| `ui/_shared/` | the site inspector (`inspector.js`, `inspector.css`): the overlay a site's name opens |
| `ui/play/` | the page, served at `/`: `index.html`, `viz3d.js` + `view.css` (the 3D scene and the page's layout), `viz2d.js` + `view2d.css` (the 2D map), `tooltips.json` (every map element's tooltip text, with its sources), `ui.json` |
| `tests/` | pytest (`test_*.py`) and the browser check `ui_check.py` |
| `data/` | runtime only, gitignored: config, `keys.json`, events, pid files |

## Run

```
.venv/Scripts/python.exe playground/server.py --mock                    # port 8765, data in playground/data
PG_DATA_DIR=<a folder of its own> .venv/Scripts/python.exe playground/server.py --mock --port 8767   # a second server
```

| Env | Default | Use |
|---|---|---|
| `PLAYGROUND_UI` or `PG_UI` | none | an added UI folder that opens at `/` instead of the page; same as `--ui` |
| `PG_FIXTURE` | `generic` | mock mode's run: `generic` (made-up shops) or `real` (needs the real shops' fixture, not in the public copy) |
| `PG_DATA_DIR` | `playground/data` | give every extra server its own, so tests never touch the user's config or keys |
| `PG_UI_DIR` | `playground/ui` | where the UI folders live |
| `SCRAPE_AI_MODELS` | none (or the repo's `.env`) | live mode: the folder the model packs went into; `models/serving.json` says what sits in it |
| live mode, more | | `PG_MODELS_ROOT` (overrides the folder for the playground), `PG_MAX_MODELS` (3), `PG_MAX_RSS_MB`, `PG_DISK_GUARD` (e.g. `D:=6`), `PG_DEVICE`: see [API.md](API.md) |

UI files are read from disk on every request and sent with `Cache-Control: no-cache`: after an edit, a browser
refresh shows it. Python changes need a server restart. Stop only the process id you started (the server prints it,
and writes `data/server-<port>.pid`).

## Test

```
.venv/Scripts/python.exe -m pytest playground/tests -q -p no:cacheprovider      # API, mock and live (stub models), UI folders
PG_DATA_DIR=<temp> .venv/Scripts/python.exe playground/server.py --mock --port 8767                # then, in another shell:
.venv/Scripts/python.exe playground/tests/ui_check.py --base http://127.0.0.1:8767 --out <folder outside the repo>
```

`ui_check.py` drives the page in Chromium (Playwright; browsers from `PLAYWRIGHT_BROWSERS_PATH`): the 2D and the 3D
view, light and dark, widths 1440 and 1024. Per configuration it plays the demo and switches the view in the middle of
it (counters, log and sites must stay, nothing restarts, no section moves), hovers and clicks every map element (its
tooltip must show its own text inside the screen, and no section of the page may move), opens the site inspector from
the legend, checks the router-off chip, the result views and the settings tabs; at 1440 it also works every control
(URLs good and bad, the list, Parse once, Run, Stop, Replay, Reset, the log, the page type, every setting, Save and
Cancel, a fake key saved, tested and removed, the SKILL.md). It fails on any console error, failed request,
`target="_blank"`, `window.open`, sideways overflow, text under AA contrast or an old design name on the page, and
checks the Tab order (every stop visible and ringed, every map element and the switch reached, each with its tooltip),
taps on a 390-wide phone, the old addresses (`/v1/`, `/v2/`, `/v3/`, `/ui/`) with their query, the focus trap of the
settings and reduced motion. At the end every `tooltips.json` entry must have shown. It writes screenshots and
`report.json` to `--out`; look at the screenshots yourself, the numbers do not see layout.

Never point `ui_check.py` at a server whose data you keep: it saves settings and a fake key.

## Change the page

- **The engine is shared.** `ui/shared/core.js` drives the page through element ids (`btn-run`, `urls-in`,
  `res-body`, `logl`, `drawer`, ...; a missing id is skipped) and through the map: `window.PGViz3D` and
  `window.PGViz2D` (`ui/play/viz3d.js`, `viz2d.js`), or one `window.PGViz` for a page without a switch. The interface
  is at the top of `core.js`. Every map call goes through core.js's view proxy, which keeps the last state each call
  drew: a 2D | 3D switch builds the other map in the same place and redraws that state. The settings drawer, the
  replay bar, the result tabs and the log tools are filled in by `core.js` when the container is empty.
- **Tooltips.** core.js shows one for any element with `data-tip="<id>"` (or a map step's `data-id`) inside `#viz` or
  `#legend`, with the entry `<id>` of `ui/play/tooltips.json` plus the element's live state. An overlay
  (`position: fixed`, `pointer-events: none`): it never moves the page and never takes a click. A new map element
  needs `data-tip`, `tabindex="0"`, an `aria-label` and an entry (1 to 3 short sentences, true to the code and the
  docs, numbers only where a doc states them, with its sources); `ui_check.py` lists the ids each view must show.
- **The look.** `view.css` sets the layout and the 3D scene, `view2d.css` the 2D map (every rule scoped to the 2D
  map's `svg`, so the two never mix), both on top of `ui/shared/sdo.css` (the tokens). Change a token in `sdo.css`
  when it should hold everywhere.
- **Light and dark.** A small script in each `<head>` sets `data-theme` before the first paint (stored choice, else
  the system). Every colour comes from a token with a value under `[data-theme="dark"]`; check both modes.
- **The demo** is `ui/shared/demo-run.json`, made by `fixtures/make_generic.py`. To change the demo, change the
  fixture builders and run `python playground/fixtures/make_generic.py`; it refuses to write if a value of the real
  shops survives.

## Rules that hold for every change

1. Pages never open new tabs (`target="_blank"`, `window.open`) and never take over scrolling; the page scrolls
   like a page.
2. Nothing loads from the internet at run time: fonts, logos and scripts are files in the folder.
3. Keys never appear in a response, an event, a log line, a screenshot or a file other than `data/keys.json`.
4. Anything mock mode makes up is marked: `"mock": true`, `"simulated": true`, and the page says so in words ("Demo:
   no call made", "Example answer").
5. Demo content stays generic: made-up shops or big sites, never small real sites, and no names, phones or e-mails of
   people.
6. Scrape.do brand (content repo, `visual-system/BRAND.md` from its main branch): yellow `#F9D94A` only as an
   accent mark, never a background; red and green only for failed and passed, always with a word; backgrounds
   between `#F7F7F7` and `#1E1E1E`; Geist for reading, Geist Mono for literals; the logo as published, never
   recoloured.
7. Field names show as words ("Review count"), the raw name stays in a tooltip and in the raw JSON.
8. Run pytest and `ui_check.py` before calling a change done, and look at the screenshots.
