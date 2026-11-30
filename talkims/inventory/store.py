"""The sample inventory system: a stock table and a list of entries, in memory.

It stands in for a real inventory system. Everything else reaches it only
through the MCP tools in `server.py`, the way it would reach a real one.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

ENTRY_TYPES = ("received", "issued", "produced")
IST = ZoneInfo("Asia/Kolkata")


class Refused(Exception):
    """The inventory system will not record this entry. The message is for the worker."""


@dataclass
class Item:
    code: str
    name: str
    unit: str
    stock: int
    usual_maximum: int


@dataclass
class Entry:
    id: int
    type: str
    item_code: str
    item_name: str
    unit: str
    quantity: int
    party: str
    time: str


def seed_items() -> list[Item]:
    return [
        Item("K120", "120 GSM kraft paper", "reel", 100, 1000),
        Item("K150", "150 GSM kraft paper", "reel", 100, 1000),
        Item("B312", "3-ply box 12 inch", "piece", 100, 1000),
        Item("B314", "3-ply box 14 inch", "piece", 100, 1000),
    ]


@dataclass
class Store:
    items: dict[str, Item] = field(default_factory=lambda: {i.code: i for i in seed_items()})
    suppliers: list[str] = field(default_factory=lambda: ["Shree Papers", "Balaji Kraft"])
    machines: list[str] = field(default_factory=lambda: ["Machine 1", "Machine 2", "Machine 3"])
    entries: list[Entry] = field(default_factory=list)
    _next_id: int = 1

    def list_items(self) -> list[dict]:
        return [asdict(item) for item in self.items.values()]

    def list_entries(self) -> list[dict]:
        return [asdict(entry) for entry in reversed(self.entries)]

    def save_entry(self, type: str, item_code: str, quantity: int, party: str) -> dict:
        if type not in ENTRY_TYPES:
            raise Refused(f"Unknown entry type '{type}'. Use received, issued or produced.")
        item = self.items.get(item_code)
        if item is None:
            raise Refused(f"There is no item with code '{item_code}'.")
        if quantity <= 0:
            raise Refused("The quantity must be more than zero.")
        allowed = self.suppliers if type == "received" else self.machines
        if party not in allowed:
            kind = "supplier" if type == "received" else "machine"
            raise Refused(f"'{party}' is not a known {kind}.")
        if type == "issued" and quantity > item.stock:
            raise Refused(
                f"Only {item.stock} {item.unit} of {item.name} in stock; cannot issue {quantity}."
            )
        item.stock += -quantity if type == "issued" else quantity
        entry = Entry(
            id=self._next_id,
            type=type,
            item_code=item.code,
            item_name=item.name,
            unit=item.unit,
            quantity=quantity,
            party=party,
            time=datetime.now(IST).strftime("%H:%M"),
        )
        self._next_id += 1
        self.entries.append(entry)
        return asdict(entry)

    def undo_entry(self) -> dict:
        if not self.entries:
            raise Refused("There is no entry to cancel.")
        entry = self.entries[-1]
        item = self.items[entry.item_code]
        # Cancelling a receipt takes stock back out, which a later issue may
        # already have used. Refuse rather than leave the stock negative.
        change = entry.quantity if entry.type == "issued" else -entry.quantity
        if item.stock + change < 0:
            raise Refused(
                f"Cannot cancel: only {item.stock} {item.unit} of {item.name} is left in stock."
            )
        item.stock += change
        self.entries.pop()
        return asdict(entry)
