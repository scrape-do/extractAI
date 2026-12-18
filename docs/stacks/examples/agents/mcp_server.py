"""An MCP server (stdio) that gives any MCP client one tool, parse_page, backed by the scrape-ai service.

    python mcp_server.py            # started by the MCP client; SCRAPE_AI_URL or SCRAPE_AI_ENDPOINTS in its env

Client config (the shape most MCP clients use):
    {"mcpServers": {"scrape-ai": {"command": "python", "args": ["/path/to/mcp_server.py"],
                                  "env": {"SCRAPE_AI_URL": "http://127.0.0.1:8080"}}}}

Needs the `mcp` package (2.x; 1.x works too), page_tool.py and scrape_ai_client.py on the import path.
"""
try:
    from mcp.server.mcpserver import MCPServer                  # mcp 2.x
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer         # mcp 1.x

from page_tool import TOOL, parse_page as _parse_page

server = MCPServer("scrape-ai")


@server.tool(name="parse_page", description=TOOL["description"])
def parse_page(url: str, page_type: str, html: str | None = None) -> dict:
    """page_type: ecommerce_product, real_estate_listing, listing_page, news_article, job_posting, vehicle_listing,
    hotel_or_travel, local_business, event or discussion."""
    return _parse_page(url, page_type, html)


if __name__ == "__main__":
    server.run()          # stdio transport
