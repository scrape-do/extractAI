# Laya playground

A local web page and server that show the Laya autoparser at work, one request at a time: the router picks the page
type, that type's Laya model reads the page, the site's sample stack fills, an AI writes a parser for the site, the
checks prove it, the parser takes over, and Laya re-checks it every K-th request.

Everything runs on this machine. Pages, results and API keys stay here.

## Run it

From the `extractAI` folder, with the repo's virtual environment:

```
.venv/Scripts/python.exe playground/server.py --mock      # Windows; no models, no keys, no network
.venv/bin/python playground/server.py --mock              # macOS, Linux
```

Then open <http://127.0.0.1:8765/>: one page that shows the pipeline as a 3D scene or a 2D map (the **2D | 3D**
switch beside the theme button).

| Mode | Command | What happens |
|---|---|---|
| Mock | `server.py --mock` | Run plays an example run on three made-up shops; Parse once answers from stored examples; Test connection makes no call |
| Live | `server.py` | The router and the installed models load on first use; Run fetches your URLs and goes through the real autoparser; the parser writer calls the AI provider you chose, with your key. List pages and reviews stay in mock mode for now, as does any model whose pack is not installed, and the page says so |
| Other port | `server.py --mock --port 8766` | |
| Another default UI | `server.py --mock --ui <name>` | `/` opens an added UI folder instead of the page ("Add your own UI or brand" below) |

Live mode loads the models the way you installed them: `models/serving.json` names each model's folder and settings,
and `SCRAPE_AI_MODELS` names the folder the packs went into (docs/dev/engine.md, docs/dev/model-packs.md). Set it, install the packs once,
start without `--mock`:

```
export SCRAPE_AI_MODELS=$HOME/extractai-models          # PowerShell: $env:SCRAPE_AI_MODELS = "$HOME\extractai-models"; or a line in .env
python scripts/addons.py install packs                  # once: every pack zip in that folder
python playground/server.py
```

On a shared GPU machine, start it through the guard:
`.venv/Scripts/python.exe listing/guard.py gpu-run playground -- .venv/Scripts/python.exe playground/server.py`.
The pill at the top says Mock or Live (and the device); Settings, Pipeline marks each model that stays in mock mode
and why. Memory, device and the other live settings are in [API.md](API.md), "Live mode".

The **Demo** button plays the example run inside the page, without the server's help, so anyone can watch or record
it. Its shops (homeware.example, jewelry.example, rentals.example) and their values are made up; the run shows how
the steps work, not measured results.

## The page

One page (`ui/play/`, run by `ui/shared/core.js`) shows the pipeline in one of two views. The **2D | 3D** switch in the
top bar, left of the theme button, changes the view at any time, also in the middle of a run or the demo: nothing
restarts and no event is lost. The page remembers the choice; `?view=2d` or `?view=3d` in the address picks one.
Light and dark mode follow your system at first; the theme button switches Auto, Light and Dark and is remembered;
`?theme=dark` or `?theme=light` picks one for a visit (`/?view=2d&theme=dark`, for a recording or a link).

| View | In one line |
|---|---|
| 3D (the default) | an isometric scene of recognisable objects (browser windows, a router, a shopping bag, a typewriter ...), with the command dock under the scene |
| 2D | the same pipeline as a technical line drawing on grid paper, in the same place on the page |

Every element of the map has a tooltip: hover it, Tab to it or tap it to read what it is, technically, and what it saw
on the last request; Esc hides it, and nothing on the page moves. The texts are in one file,
`ui/play/tooltips.json`, each with its sources. The older addresses still work: `/v1/` opens the 2D view, `/v3/` the
3D view and `/v2/` the page, each with the rest of its query.

## The controls

| Control | Where | What it does |
|---|---|---|
| URL box | the dock under the map | paste one URL or many, one per line |
| Parse once | next to the URL box | Laya reads the first URL right away; nothing is stacked and no parser is built |
| Add | next to the URL box | adds the URLs to the list (Ctrl+Enter in the box does the same) |
| The list | under the URL box | the URLs grouped by site; per site: Run site, Remove; per URL: Parse once, Run, Remove; Load the examples, Clear |
| Repeat, Page type | with the list | how many times Run goes through the list; Auto lets the router decide, a type switches the router off |
| Run, Stop, Reset | the dock | run the list through the autoparser; stop; drop parsers, stacks and counters |
| Demo | the dock, or Play the demo above the map | plays the example run in the page; a bar shows its progress with Pause, speed (0.5× to 4×) and Exit |
| 2D \| 3D | top bar, left of the theme button | the map as a 2D drawing or a 3D scene, in the same place; remembered |
| Any element of the map | the scene or the drawing | hover it, Tab to it or tap it: a tooltip says what it is and what it saw on the last request; Esc hides it |
| Result | below | the last answer: each field with its value, Laya's confidence and its source; Options and pick; Raw JSON |
| Sites | below | per site: state, sample stack, K, the re-check overlap, how many requests Laya and the parser answered |
| Event log | below | every event in plain words; filter, follow, clear, replay the last run |
| Settings | top bar | a panel with three tabs; changes wait for **Save settings**, **Cancel** drops them |

The settings:

| Tab | Setting | Meaning |
|---|---|---|
| Pipeline | Page-type router | on: the router picks each page's type; off: you pick one type for every request |
| | Page-type models | switch each of the 11 page models on or off (the router is the twelfth) |
| | Page markup first | the page's own JSON-LD and meta tags count as evidence when they agree |
| | Fetch | Live (this machine fetches), Stored pages, or Your HTML |
| Autoparser | Parser start | the request of a site at which the parser writer starts (N) |
| | Laya check, K ladder | once a parser serves, Laya re-checks every K-th request; K climbs the ladder while the checks agree and drops to the bottom rung on a disagreement |
| | Double check | one extra referee on one request: the site's backend endpoint, Laya, or both |
| | Screenshots | outline the parsed elements on screenshots of the pages while a parser is checked; pages per job |
| Parser writer | Provider | a local model (the default: any OpenAI-compatible server such as Ollama, vLLM or LM Studio), OpenAI or Google |
| | Model, Base URL | the model name per provider; the base URL of the local server |
| | API key | stored on this machine in `playground/data/keys.json` (never in the repo, shown masked), saved at once; Remove deletes it |
| | Test connection | one tiny call to the provider, only when you click (none in mock mode: it says "Demo: no call made") |
| | The writer's instructions | the SKILL.md the parser writer follows with every provider (`skills/parser-writer/SKILL.md`) |

## Add your own UI or brand

The server serves every folder under `playground/ui/` that has an `index.html`. A team can add its own page or
branding on top of a checkout without changing any file of the repo: add one folder, and say in it that it is the
default.

1. **Create the folder** `playground/ui/<name>/`. `<name>` uses lowercase letters, digits, `-` or `_` (for example
   `acme`). `pg`, `ui` and `shared` are taken.
2. **Put the page in it:** `playground/ui/<name>/index.html`, plus its own CSS, JavaScript, fonts, logos and images,
   all inside the folder. The page is served at `http://127.0.0.1:8765/<name>/`; link the folder's files with relative
   paths (`brand/logo.svg`) or with `/<name>/...`. Do not load anything from the internet at run time.
3. **Talk to the server** through the API in [API.md](API.md) (`/pg/health`, `/pg/config`, `/pg/run`, the event stream
   `/pg/events`, ...). The API is the contract: fields may be added, never renamed. To start from the Scrape.do
   engine instead, include `/shared/icons.js`, your own map script (it sets `window.PGViz`, or `window.PGViz2D` and
   `window.PGViz3D` for a 2D | 3D switch; see the top of `ui/shared/core.js`) and `/shared/core.js`, and use the
   element ids `ui/play/index.html` uses.
4. **Describe it and make it the default** with `playground/ui/<name>/ui.json`:

   ```json
   {"title": "Acme playground", "description": "One line for the list at /pg/uis.", "default": true, "order": 0}
   ```

   With `"default": true`, <http://127.0.0.1:8765/> opens your UI (the address keeps its query); the repo's page stays
   at `/play/`.
   Optional `"fixture": "real"` makes mock mode play a run you recorded yourself (`fixtures/run_demo.jsonl` and
   `parse_samples.json`) instead of the made-up shops.
5. **Check it:** start `server.py --mock`, open `/`, then `/pg/uis` (it lists every UI folder and says which one is
   the default and why).

How the default is picked, first match wins:

| Order | Source | Example |
|---|---|---|
| 1 | the environment variable `PLAYGROUND_UI` (or `PG_UI`), or `server.py --ui <name>` | `PLAYGROUND_UI=acme` |
| 2 | the file `playground/ui/DEFAULT`, one line with a folder name | another way for an overlay: add this file instead of setting `"default"` |
| 3 | a folder whose `ui.json` says `"default": true` | what an overlay adds; if several do, the first by name wins and the server says so at start |
| 4 | the repo's own page, `REPO_DEFAULT` in `core/uis.py` | `play`, served at `/` itself |

The repo ships no `DEFAULT` file and its page does not say `"default": true`, so an added folder never has to replace
a repo file. A UI is also reachable at `/ui/<name>/`. To remove an added UI, delete its folder (and the `DEFAULT` file
if you added one).

## For agents

How to run, test and change the playground: [AGENTS.md](AGENTS.md).
