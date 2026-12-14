"""Test real Streamable HTTP negotiation with a local MCP server."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
from typing import TYPE_CHECKING

import pytest
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from app import model_tools

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@pytest.fixture
async def registry(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    server = FastMCP("Test inventory", stateless_http=True, json_response=True)

    @server.tool(
        annotations=ToolAnnotations(readOnlyHint=True), structured_output=False
    )
    def stock_count() -> str:
        return "327"

    @server.tool()
    def unknown_permissions() -> str:
        raise AssertionError("This tool must not be called")

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
        monkeypatch.setenv(
            "MOIRA_MCP_SERVERS",
            json.dumps(
                {"stock": {"url": url, "tools": ["stock_count", "unknown_permissions"]}}
            ),
        )
        http = uvicorn.Server(
            uvicorn.Config(server.streamable_http_app(), log_level="error", ws="none")
        )
        task = asyncio.create_task(http.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(5):
                while not http.started:
                    if task.done():
                        await task
                    await asyncio.sleep(0.01)
            yield
        finally:
            http.should_exit = True
            await task


async def test_remote_tool(registry: None) -> None:
    async with contextlib.aclosing(contextlib.AsyncExitStack()) as stack:
        session, tools = await model_tools.connect(stack, "stock", ["stock_count"])
        assert [item["function"]["name"] for item in tools] == ["stock_count"]
        result = await model_tools.run_calls(
            session,
            [{"function": {"name": "stock_count"}}],
            "ollama",
            None,
            None,
            allowed=frozenset({"stock_count"}),
            server="stock",
        )
        assert result[0]["content"] == "327"
        with pytest.raises(ValueError, match="unsupported"):
            await model_tools.run_calls(
                session,
                [{"function": {"name": "calculate"}}],
                "ollama",
                None,
                None,
                allowed=frozenset({"stock_count"}),
                server="stock",
            )


async def test_remote_requires_read_only_annotation(registry: None) -> None:
    async with contextlib.aclosing(contextlib.AsyncExitStack()) as stack:
        with pytest.raises(ValueError, match="read-only"):
            await model_tools.connect(stack, "stock", ["unknown_permissions"])
        with pytest.raises(ValueError, match="permitted"):
            await model_tools.connect(stack, "stock", ["not_configured"])
