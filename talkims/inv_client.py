"""Calls to the inventory system, always through its MCP server."""

from __future__ import annotations

import json
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from talkims import config


class InventoryUnavailable(Exception):
    """The inventory system did not answer."""


async def call(tool: str, **arguments: Any) -> Any:
    """Call one MCP tool and return its result as plain Python data."""
    try:
        async with streamablehttp_client(config.INVENTORY_MCP_URL) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, arguments)
    except Exception as error:  # the transport raises many kinds; all mean "not reachable"
        raise InventoryUnavailable(str(error)) from error
    if result.isError:
        raise InventoryUnavailable(_text(result) or f"{tool} failed")
    structured = result.structuredContent
    if structured is not None:
        # FastMCP wraps a list or a string as {"result": ...}; a dict comes as itself.
        return structured["result"] if set(structured) == {"result"} else structured
    text = _text(result)
    return json.loads(text) if text else None


def _text(result: Any) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)
