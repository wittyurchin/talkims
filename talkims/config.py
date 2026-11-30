"""Settings, all from the environment. Nothing here is required to start the page."""

from __future__ import annotations

import os
from pathlib import Path

INVENTORY_MCP_URL = os.environ.get("INVENTORY_MCP_URL", "http://127.0.0.1:8100/mcp")
DATA_DIR = Path(os.environ.get("TALKIMS_DATA_DIR", "./data"))
FACTORY_WORDS_FILE = DATA_DIR / "factory_words.json"

LIVEKIT_URL = os.environ.get("LIVEKIT_URL", "")
LIVEKIT_API_KEY = os.environ.get("LIVEKIT_API_KEY", "")
LIVEKIT_API_SECRET = os.environ.get("LIVEKIT_API_SECRET", "")
GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "")
GEMINI_LIVE_MODEL = os.environ.get("GEMINI_LIVE_MODEL", "") or "gemini-3.8-live"
GEMINI_VOICE = os.environ.get("GEMINI_VOICE", "") or "Puck"

VOICE_KEYS = {
    "LIVEKIT_URL": LIVEKIT_URL,
    "LIVEKIT_API_KEY": LIVEKIT_API_KEY,
    "LIVEKIT_API_SECRET": LIVEKIT_API_SECRET,
    "GOOGLE_API_KEY": GOOGLE_API_KEY,
}


def missing_voice_keys() -> list[str]:
    """Keys that are empty or still the placeholder from .env.example."""
    return [
        name
        for name, value in VOICE_KEYS.items()
        if not value.strip() or "your-" in value
    ]
