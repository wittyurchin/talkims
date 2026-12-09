"""A written record of each call: what the worker said, what the agent said,
which tools the model called and what the inventory did.

One JSON object per line, one file per call, under
`<data dir>/conversations/<date>/`. Nothing of the audio is kept.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class CallLog:
    def __init__(self, data_dir: Path, room: str) -> None:
        started = datetime.now(IST)
        folder = data_dir / "conversations" / started.strftime("%Y-%m-%d")
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / f"{started.strftime('%H%M%S')}-{room}.jsonl"

    def write(self, event: str, **fields: Any) -> None:
        line = {"at": datetime.now(IST).isoformat(timespec="milliseconds"), "event": event, **fields}
        # Appended and closed each time, so a call cut off by a crash or a
        # restart still has every line written before it.
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")

