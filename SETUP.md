# Set up extractAI: instructions for an AI agent

Someone gave you this file so that you install extractAI for them. extractAI reads web pages into JSON with small models that
run on their computer. Work through the steps in order. Every command here is safe to run twice.

## 1. Ask first

Ask these questions together, then wait for the answers:

1. **Which pages do you want to read?** Any of: product, list (search results and categories), article, job, real-estate,
   vehicle, hotel, business, event, discussion, reviews. Each is a download of about 650 MB (reviews is tiny). If they don't
   know: `product`.
2. **Do you have a Scrape.do token?** With one, extractAI can also open sites that block bots, and pages that need
   JavaScript. A free one is at https://dashboard.scrape.do/signup (1,000 credits a month, no card). It is optional.

Never ask for the token itself in the chat. Step 4 shows how they enter it.

## 2. Check the computer

| Needed | Check |
|---|---|
| 64-bit Linux, Windows, or macOS on Apple silicon | `uname -sm`, on Windows `$env:PROCESSOR_ARCHITECTURE` |
| 8 GB of memory | `free -h`, on macOS `sysctl -n hw.memsize`, on Windows `(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory` |
| 3 GB of free disk space for one page type, 4 GB for two, 0.7 GB more for each one after that | `df -h ~`, on Windows `Get-PSDrive C` |

A Mac with an Intel processor, Alpine Linux, or Windows on ARM: use Docker instead, see
https://github.com/scrape-do/extractAI/blob/main/docs/docker.md

## 3. Install

Replace `product,article` with their page types.

macOS and Linux:

```bash
curl -fsSL https://aiwebscraping.com/install.sh | bash -s -- --yes --types product,article
```

Windows, in PowerShell:

```powershell
& ([scriptblock]::Create((irm https://aiwebscraping.com/install.ps1))) --yes --types product,article
```

This takes a few minutes, so allow ten before you give up on it. If the connection breaks, run the same command again: it
continues where it stopped. It ends with a sample product page read into a table, when `product` is one of the types.

Everything goes into `~/.extractai`. In a terminal that was open before, `extractai` may not be found yet. Use
`~/.local/bin/extractai` there (Windows: `$HOME\.local\bin\extractai.exe`).

## 4. Connect Scrape.do, if they want it

Ask them to run this in their own terminal and paste the token there. It is not shown on the screen:

```bash
extractai token
```

## 5. Check that it works

```bash
extractai doctor
```

It ends with "Everything works." If `product` is one of their types, read the sample page too:

```bash
extractai parse https://aiwebscraping.com/samples/product/ --json
```

That prints JSON with `"title": "Halden Desk Lamp"` and `"price": 89.95`. For other types, try a page of theirs.

## 6. Connect it to what they use

| They want | Do this |
|---|---|
| to use it from this agent | add the MCP server: command `extractai`, argument `mcp`. Details: https://github.com/scrape-do/extractAI/blob/main/docs/ai-agents.md |
| to call it from their code | start `extractai serve` and send pages to `http://127.0.0.1:8080/v1/parse`. In Python: `pip install extractai`, then `ExtractAI().parse(url)` |
| a spreadsheet from a list of links | `extractai parse links.txt --out products.csv` |

## 7. Tell them

Say in a few lines what you installed, where it is, and the one command they will use most. Mention that values with a
confidence under 0.5 need a second look, and that `extractai uninstall` removes everything (on Windows it prints a last line
for them to paste).

## If something goes wrong

| What you see | What to do |
|---|---|
| `extractai: command not found` | open a new terminal, or use the full path from step 3 |
| the site refused a plain request | that site needs Scrape.do: step 4 |
| the page has almost no text until its JavaScript runs | add `--render`. Needs Scrape.do |
| anything else | `extractai doctor`, then https://github.com/scrape-do/extractAI/blob/main/docs/troubleshooting.md |
