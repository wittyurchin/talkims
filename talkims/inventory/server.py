"""The inventory system's MCP server: six tools over streamable HTTP.

Run with `python -m talkims.inventory.server`. A refused entry comes back as
`{"ok": false, "reason": ...}` rather than an error, so the caller can say
the reason to the worker.
"""

from __future__ import annotations

import os

from mcp.server.fastmcp import FastMCP

from talkims.inventory.store import Refused, Store

store = Store()
mcp = FastMCP(
    "talkims-inventory",
    host=os.environ.get("INVENTORY_HOST", "0.0.0.0"),
    port=int(os.environ.get("INVENTORY_PORT", "8100")),
    stateless_http=True,
    json_response=True,
)


@mcp.tool()
def list_items() -> list[dict]:
    """Every item with its code, name, unit, stock now and usual maximum quantity."""
    return store.list_items()


@mcp.tool()
def list_suppliers() -> list[str]:
    """The suppliers stock can be received from."""
    return store.suppliers


@mcp.tool()
def list_machines() -> list[str]:
    """The machines material is issued to and boxes are produced on."""
    return store.machines


@mcp.tool()
def list_entries() -> list[dict]:
    """Today's stock entries, newest first."""
    return store.list_entries()


@mcp.tool()
def save_entry(type: str, item_code: str, quantity: int, party: str) -> dict:
    """Record one stock entry. `type` is received, issued or produced; `party` is
    the supplier for a receipt and the machine otherwise."""
    try:
        return {"ok": True, "entry": store.save_entry(type, item_code, quantity, party)}
    except Refused as refused:
        return {"ok": False, "reason": str(refused)}


@mcp.tool()
def undo_entry() -> dict:
    """Cancel the newest entry and put the stock back."""
    try:
        return {"ok": True, "entry": store.undo_entry()}
    except Refused as refused:
        return {"ok": False, "reason": str(refused)}


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
