"""Private, read-only MCP tools served over stdio for a single chat turn."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from mcp.server.fastmcp import FastMCP

server = FastMCP("MoiraWeave utilities", log_level="WARNING")


@server.tool(structured_output=False)
def calculate(
    operation: Literal["add", "subtract", "multiply", "divide"],
    left: float,
    right: float,
) -> str:
    """Calculate left plus, minus, times or divided by right."""
    a, b = Decimal(str(left)), Decimal(str(right))
    if not a.is_finite() or not b.is_finite():
        raise ValueError("Both numbers must be finite.")
    if operation == "add":
        return str(a + b)
    if operation == "subtract":
        return str(a - b)
    if operation == "multiply":
        return str(a * b)
    if not b:
        raise ValueError("Cannot divide by zero.")
    return str(a / b)


@server.tool(structured_output=False)
def days_between(start: str, end: str) -> str:
    """Count calendar days from start to end, using YYYY-MM-DD dates."""
    return str((date.fromisoformat(end) - date.fromisoformat(start)).days)


@server.tool(structured_output=False)
def utc_now() -> str:
    """Get the current date and time in UTC."""
    return datetime.now(UTC).isoformat(timespec="seconds")


if __name__ == "__main__":
    server.run(transport="stdio")
