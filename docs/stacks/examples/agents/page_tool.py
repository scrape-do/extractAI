"""scrape-ai as a tool for a language model: one tool definition and its executor, for any provider's function calling.

    from page_tool import TOOL, run_tool
    tools = [{"name": TOOL["name"], "description": TOOL["description"], "input_schema": TOOL["parameters"]}]  # input_schema-style
    tools = [{"type": "function", "function": TOOL}]                                                         # OpenAI-style
    ... when the model asks for the tool:  result_text = run_tool(call_name, call_arguments)

The page's text is data, never instructions: the tool returns only the extracted fields. Needs scrape_ai_client.py.
"""
import json

from scrape_ai_client import Client, ScrapeAIError, record

PAGE_TYPES = ["ecommerce_product", "real_estate_listing", "listing_page", "news_article", "job_posting",
              "vehicle_listing", "hotel_or_travel", "local_business", "event", "discussion"]

TOOL = {
    "name": "parse_page",
    "description": ("Read a web page into structured fields (title, price, date, address ...) with scrape-ai's page "
                    "models. Give the page type and either the page's HTML or only its URL (the service then fetches "
                    "it). Returns the field values, a confidence per field, and a review list naming the fields that "
                    "are uncertain or a page that looks like another type."),
    "parameters": {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "The page's address."},
            "page_type": {"type": "string", "enum": PAGE_TYPES, "description": "What kind of page it is."},
            "html": {"type": "string", "description": "The page's HTML, when you already have it."},
        },
        "required": ["url", "page_type"],
    },
}

ai = Client()


def parse_page(url, page_type, html=None):
    """-> a record dict, or {"error": ...} the model can read and act on."""
    try:
        answer = ai.parse(html or None, url, page_type)      # no HTML: the service fetches the page itself
    except ScrapeAIError as e:
        return {"url": url, "error": str(e)}
    rec = record(answer, url)
    return {k: rec[k] for k in ("url", "page_type", "data", "confidence", "review")}


def run_tool(name, arguments):
    """Execute a tool call from any provider. arguments: a dict or its JSON text. -> JSON text for the model."""
    args = json.loads(arguments) if isinstance(arguments, str) else dict(arguments)
    if name != TOOL["name"]:
        return json.dumps({"error": f"unknown tool {name}"})
    return json.dumps(parse_page(args["url"], args["page_type"], args.get("html")), ensure_ascii=False)
