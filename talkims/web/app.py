"""The page and the few requests it makes.

Stock and entries are read from the inventory system through its MCP server
on every request; nothing is kept here.
"""

from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from livekit import api

from talkims import config, inv_client
from talkims.agent.core import Catalog, FactoryWords, examples

AGENT_NAME = "talkims"
app = FastAPI(title="TalkIMS")


async def _inventory(tool: str):
    try:
        return await inv_client.call(tool)
    except inv_client.InventoryUnavailable as error:
        raise HTTPException(503, "The inventory system is not reachable.") from error


@app.get("/api/stock")
async def stock() -> list[dict]:
    return await _inventory("list_items")


@app.get("/api/entries")
async def entries() -> list[dict]:
    return await _inventory("list_entries")


@app.get("/api/words")
async def words() -> list[dict]:
    names = {item["code"]: item["name"] for item in await _inventory("list_items")}
    learned = FactoryWords(config.FACTORY_WORDS_FILE).load()
    return [
        {"word": word, "item_name": names[code]} for word, code in learned.items() if code in names
    ]


@app.get("/api/guide")
async def guide() -> list[dict]:
    """What a first-time worker is shown they can say."""
    catalog = Catalog.build(
        await _inventory("list_items"),
        await _inventory("list_suppliers"),
        await _inventory("list_machines"),
    )
    return examples(catalog)


@app.get("/api/voice")
async def voice() -> dict:
    missing = config.missing_voice_keys()
    return {"ready": not missing, "missing": missing}


@app.post("/api/token")
async def token(practice: bool = False) -> dict:
    """A token for a new room, which asks LiveKit to send this app's agent to it.

    `practice` rides in the token as an attribute the agent reads, so the page
    cannot switch a real conversation to practice or back halfway through.
    """
    missing = config.missing_voice_keys()
    if missing:
        raise HTTPException(503, f"key not set: {', '.join(missing)}")
    room = f"talkims-{secrets.token_hex(4)}"
    jwt = (
        api.AccessToken(config.LIVEKIT_API_KEY, config.LIVEKIT_API_SECRET)
        .with_identity(f"worker-{secrets.token_hex(3)}")
        .with_attributes({"practice": "1" if practice else "0"})
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
            )
        )
        .with_room_config(
            api.RoomConfiguration(agents=[api.RoomAgentDispatch(agent_name=AGENT_NAME)])
        )
        .to_jwt()
    )
    return {"url": config.LIVEKIT_URL, "token": jwt, "room": room}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="page")
