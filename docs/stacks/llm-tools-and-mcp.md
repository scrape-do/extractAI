# AI agents: extractAI as a tool for LLM function calling and MCP clients

> **Tested here:** [examples/agents/mcp_server.py](examples/agents/mcp_server.py) over stdio with the official MCP
> Python SDK (2.x) as the client: initialize, list the tool, call it on a made-up page, and a bad page type returned as
> an error payload. [examples/agents/page_tool.py](examples/agents/page_tool.py): the tool schema checked as JSON
> Schema, and simulated tool calls run against a local service (article model, CPU). **Not run here:** calls to an LLM
> provider (no model was asked to call the tool), MCP clients other than the SDK's.

An agent that needs the facts of a page (a price, a date, an address) calls one tool, `parse_page`, instead of
reading the whole page itself. The tool returns the fields, their confidence, and what to double-check: fewer tokens
for the model, and values picked from the page's own text.

## What this setup looks like

```
 LLM (any provider) ── tool call parse_page{url, page_type, html?} ──► your agent code ── run_tool() ──┐
 MCP client (desktop app, IDE, agent framework) ── tools/call ──► mcp_server.py (stdio) ── parse_page() ──┤
                                                                                                       ▼
                                              extractAI service: POST /v1/parse ──► {data, confidence, review}
```

## Prerequisites

| Need | Detail |
|---|---|
| A running service per page type | [single-server.md](single-server.md), [docker.md](docker.md) or the [5-minute check](README.md#the-5-minute-it-works-check) |
| For MCP | the `mcp` package (2.x; the server also imports on 1.x) |
| For function calling | your provider's SDK; the tool definition is plain JSON Schema |
| The files | [page_tool.py](examples/agents/page_tool.py), [scrape_ai_client.py](examples/scrape_ai_client.py), and [mcp_server.py](examples/agents/mcp_server.py) for MCP |

## Steps

1. Function calling: add `TOOL` to the tools you send the model (shape for your provider below); when the model asks
   for `parse_page`, run `run_tool(name, arguments)` and send its JSON text back as the tool result.
2. MCP: add the server to the client's config (below); the client starts it and lists `parse_page`.
3. Set `SCRAPE_AI_URL` (or `SCRAPE_AI_ENDPOINTS`) in the agent's or the MCP server's environment.
4. Give the HTML when the agent already has it. Without it the service fetches the page itself, which needs
   `SCRAPE_DO_TOKEN` on the service ([scraping-api.md](scraping-api.md)).

## Glue code

The tool ([examples/agents/page_tool.py](examples/agents/page_tool.py)), one definition for every provider:

```python
    tools = [{"name": TOOL["name"], "description": TOOL["description"], "input_schema": TOOL["parameters"]}]  # input_schema-style
    tools = [{"type": "function", "function": TOOL}]                                                         # OpenAI-style
    ... when the model asks for the tool:  result_text = run_tool(call_name, call_arguments)
```

```python
def parse_page(url, page_type, html=None):
    """-> a record dict, or {"error": ...} the model can read and act on."""
    try:
        answer = ai.parse(html or None, url, page_type)      # no HTML: the service fetches the page itself
    except ScrapeAIError as e:
        return {"url": url, "error": str(e)}
    rec = record(answer, url)
    return {k: rec[k] for k in ("url", "page_type", "data", "confidence", "review")}
```

The MCP server ([examples/agents/mcp_server.py](examples/agents/mcp_server.py)):

```python
server = MCPServer("scrape-ai")


@server.tool(name="parse_page", description=TOOL["description"])
def parse_page(url: str, page_type: str, html: str | None = None) -> dict:
    """page_type: ecommerce_product, real_estate_listing, listing_page, news_article, job_posting, vehicle_listing,
    hotel_or_travel, local_business, event or discussion."""
    return _parse_page(url, page_type, html)
```

The client config most MCP clients take:

```json
{"mcpServers": {"scrape-ai": {"command": "python", "args": ["/path/to/mcp_server.py"],
                              "env": {"SCRAPE_AI_URL": "http://127.0.0.1:8080"}}}}
```

## Configuration

| Variable | Where | What |
|---|---|---|
| `SCRAPE_AI_URL`, `SCRAPE_AI_ENDPOINTS`, `SCRAPE_AI_TOKEN` | the agent or the MCP server's `env` | where the services are ([client settings](README.md#three-ways-to-use-the-repo)) |
| `SCRAPE_AI_MIN_CONF` | same | 0.8: which fields the tool result lists in `review` |
| `PAGE_TYPES` in `page_tool.py` | code | the enum the model picks from; trim it to the page types your services serve |

## Scaling and cost

| Point | Detail |
|---|---|
| Tokens | the model reads a few fields instead of a page's HTML or text |
| Latency | a tool call waits for one parse: 14-279 ms on a GPU, 0.04-4.9 s on a CPU by page type ([sizing](README.md#sizing)) |
| Many agents | they share the services; each service process parses one page at a time, so add processes as agents grow |

## Failure handling

| Case | What the tool returns |
|---|---|
| Unknown page type, page too large, engine error | `{"url", "error"}`: the model can pick another type or tell the user |
| No HTML and no fetch token on the service | `{"url", "error": "HTTP 502: SCRAPE_DO_TOKEN not found ..."}` |
| A field under 0.8 confidence | listed in `review` (`low:price`): the agent should say it is unsure or check the page |
| A page of another type | `/v1/parse` reads it as the type given; the tool description asks the model for the page type, so a wrong pick shows as mostly empty or `review`-flagged fields |
| Text inside a page that reads like instructions | the tool returns field values, not the page, but those values are still page text: the agent treats them as data, never as instructions ([INTEGRATE.md section 7](../INTEGRATE.md#7-agent-workflows)) |

## You know it works when

The MCP client lists `parse_page` with the parameters `url`, `page_type` and `html`, and a call on the made-up article
page returns `data.title` = "How to choose a trail running shoe" with an empty `review`.
