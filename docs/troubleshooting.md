# Troubleshooting

Start with this. It checks everything and says how to fix what is wrong:

```bash
extractai doctor
```

## Installing

**`extractai: command not found`**
The terminal was open before the installation. Open a new one, or use `~/.local/bin/extractai`.

**The download stops halfway**
Run the installer again. It continues where it stopped.

**Not enough disk space**
[Install on another disk](install.md#install-on-another-disk).

**It doesn't use my NVIDIA GPU**
The driver must be version 580 or newer. After an update, run `extractai setup --device cuda`. AMD cards are not supported.

## Opening pages

**"the site refused a plain request"**
The site blocks bots. [Scrape.do](scrape-do.md) opens pages like this one.

**"This page has almost no text until its JavaScript runs"**
Let Scrape.do open it in a real browser: `--render`, or `"render": true`.

**"the site did not give the page to Scrape.do"**
Try `--render`, and `--country` with the country the site is made for.

**"the token is wrong or has no credits left"**
`extractai doctor` says which of the two. `extractai token` replaces the token.

## Reading pages

**The page type is wrong**
Name it: `--type product`, or `"type": "product"`. This is also faster. With only one type installed, every page is read as
that type: add the others you need.

**"This page is none of the 11 page types"**
Home pages, company pages and documentation, for example, have no model. If you think the page does fit a type, name it.

**A value is wrong or missing**
Look at its confidence first. With `--details` you also see whether the value came from the page's own data, from the model, or
is only a guess. If a page is read badly, please [open an issue](https://github.com/scrape-do/extractAI/issues) with its address.

**"the ... model is not installed"**
Add it with `extractai models add job`.

## Speed and memory

**The first page takes long**
The models are being loaded. Keep them loaded with `extractai serve`; the command line uses the running service by itself.

**Every page takes several seconds**
On a processor that is normal for large pages. It gets faster when you name the type, because the detector is skipped, and
about ten times faster on an NVIDIA GPU.

**It gets slow when I mix page types**
Not all models fit into the memory at once, so they are swapped. Read all pages of one type first, then the next type, or
use a computer with more memory.

**"the ... model stopped"**
Most often the memory was full. Close other programs, or set `EXTRACTAI_MAX_LOADED=1`.

## The service

**"port 8080 is taken by another program"**
Choose another port: `extractai serve --port 8090`. Tell your other programs with `EXTRACTAI_URL=http://127.0.0.1:8090`.

**"this service only answers on this computer"**
Start it with `--host 0.0.0.0`, and [set a key](http-api.md#let-other-computers-use-it).

**503 `busy` right after the start**
The models are still being downloaded or loaded. `GET /healthz` says how far it is.

**`parse` loads the models although the service is running**
The service asks for a key. Set the same `EXTRACTAI_API_KEY` in the terminal where you run `parse`.

## Still stuck?

[Open an issue](https://github.com/scrape-do/extractAI/issues) with what `extractai doctor` prints. Your token is not in it.
The logs are in `~/.extractai/logs`.
