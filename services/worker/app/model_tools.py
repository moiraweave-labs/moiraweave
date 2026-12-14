"""Bounded MCP tool calls for native model agents."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from moiraweave_shared import mcp_config

if TYPE_CHECKING:
    from contextlib import AsyncExitStack

    from app.agent_adapters import CancelChecker, EventEmitter

MAX_CALLS = 4
ALLOWED = frozenset({"calculate", "days_between", "utc_now"})


async def connect(
    stack: AsyncExitStack, server: str | None = None, requested: list[str] | None = None
) -> tuple[ClientSession, list[dict[str, Any]]]:
    allowed = ALLOWED
    if server is not None or requested:
        config = mcp_config.resolve(server or "", requested or [])
        allowed = frozenset(requested or [])
        headers = {}
        if token := os.getenv(f"MOIRA_MCP_TOKEN_{(server or '').upper()}"):
            headers["Authorization"] = f"Bearer {token}"
        client = await stack.enter_async_context(
            httpx.AsyncClient(
                headers=headers, timeout=10, follow_redirects=False, trust_env=False
            )
        )
        read, write, _ = await stack.enter_async_context(
            streamable_http_client(config.url, http_client=client)
        )
    else:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-I", str(Path(__file__).with_name("mcp_server.py"))],
        )
        read, write = await stack.enter_async_context(stdio_client(params))
    session = await stack.enter_async_context(ClientSession(read, write))
    async with asyncio.timeout(10):
        await session.initialize()
        catalog = await session.list_tools()
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.inputSchema,
            },
        }
        for tool in catalog.tools
        if tool.name in allowed
        and (
            server is None
            or (tool.annotations and tool.annotations.readOnlyHint is True)
        )
    ]
    if len(tools) != len(allowed) or {t["function"]["name"] for t in tools} != allowed:
        raise ValueError(
            "MCP server did not advertise all selected tools as read-only."
        )
    return session, tools


async def run_calls(
    session: ClientSession,
    calls: list[Any],
    provider: str,
    emit: EventEmitter | None,
    canceled: CancelChecker | None,
    *,
    allowed: frozenset[str] = ALLOWED,
    server: str | None = None,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for call in calls:
        if canceled and await canceled():
            break
        function = call.get("function") if isinstance(call, dict) else None
        if (
            not isinstance(function, dict)
            or not isinstance(function.get("name"), str)
            or function["name"] not in allowed
        ):
            raise ValueError("Model requested an unsupported tool.")
        name = function["name"]
        arguments = function.get("arguments", {})
        if isinstance(arguments, str):
            arguments = json.loads(arguments)
        if not isinstance(arguments, dict) or len(json.dumps(arguments)) > 4096:
            raise ValueError("Invalid MCP tool arguments.")
        item: dict[str, Any] = {"role": "tool"}
        if provider == "openai":
            if not isinstance(call.get("id"), str) or not call["id"]:
                raise ValueError("Missing tool call ID.")
            item["tool_call_id"] = call["id"]
        else:
            item["tool_name"] = name
        async with asyncio.timeout(10):
            response = await session.call_tool(name, arguments)
        if emit:
            await emit(
                "executor.agent.tool",
                f"MCP tool: {name}",
                {
                    "tool": name,
                    "success": not response.isError,
                    **({"server": server} if server else {}),
                },
            )
        item["content"] = (
            "Invalid arguments. Check the tool schema."
            if response.isError
            else "\n".join(
                part.text for part in response.content if part.type == "text"
            )[:2048]
        )
        results.append(item)
    return results
