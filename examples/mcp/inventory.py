"""Loopback-only MCP example with fictional stock data."""

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

server = FastMCP("Inventory", host="127.0.0.1", port=18767, stateless_http=True)
STOCK = {"A17": 327, "B22": 415}


@server.tool(annotations=ToolAnnotations(readOnlyHint=True), structured_output=False)
def stock_count(sku: str) -> str:
    """Return units in stock for the given product SKU."""
    count = STOCK.get(sku.strip().upper())
    return str(count) if count is not None else "Unknown SKU"


@server.tool(annotations=ToolAnnotations(readOnlyHint=True), structured_output=False)
def list_products() -> str:
    """Return the product SKUs available in inventory."""
    return ", ".join(sorted(STOCK))


if __name__ == "__main__":
    server.run(transport="streamable-http")
