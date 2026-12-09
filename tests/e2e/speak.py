"""A caller that speaks to the running app and checks what happens.

It joins a room the way the page does, plays Hindi sentences into it as a
microphone would (made with the Mac's Hindi voice), and reads the messages
the agent sends the page. Needs the app running with its keys, and macOS:

    .venv/bin/python tests/e2e/speak.py [scenario ...]

TALKIMS_URL points it at a deployed copy instead of localhost; the
scenarios expect a store with no learned words.

Not part of `pytest`: it costs model calls and needs a live LiveKit project.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import httpx
from livekit import rtc

BASE = os.environ.get("TALKIMS_URL", "http://localhost:3000")
TOPIC = "talkims"
RATE = 48000
FRAME = RATE // 100  # 10 ms
SILENCE = b"\x00\x00" * FRAME
CACHE = Path(tempfile.gettempdir()) / "talkims-speech"


def speech(text: str) -> bytes:
    """`text` spoken by the Mac's Hindi voice, as 48 kHz mono 16-bit samples."""
    CACHE.mkdir(exist_ok=True)
    name = CACHE / f"{hashlib.sha1(text.encode()).hexdigest()[:16]}.wav"
    if not name.exists():
        aiff = name.with_suffix(".aiff")
        subprocess.run(["say", "-v", "Lekha", "-o", str(aiff), text], check=True)
        subprocess.run(
            ["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", str(aiff), str(name)],
            check=True,
        )
    with wave.open(str(name)) as audio:
        return audio.readframes(audio.getnframes())


class Caller:
    def __init__(self, lesson: bool = False) -> None:
        self.lesson = lesson
        self.room = rtc.Room()
        self.source = rtc.AudioSource(RATE, 1)
        self.messages: list[dict] = []
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.seen = 0

    async def join(self) -> None:
        grant = httpx.post(f"{BASE}/api/token", params={"practice": self.lesson}).raise_for_status().json()

        @self.room.on("data_received")
        def _data(packet: rtc.DataPacket) -> None:
            if packet.topic == TOPIC:
                message = json.loads(packet.data)
                self.messages.append(message)
                print("   <", json.dumps(message, ensure_ascii=False)[:160])

        await self.room.connect(grant["url"], grant["token"])
        track = rtc.LocalAudioTrack.create_audio_track("mic", self.source)
        await self.room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        )
        self.pump = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        """A microphone never stops: silence between sentences lets the agent hear the end."""
        pending = b""
        while True:
            if len(pending) < 2 * FRAME and not self.queue.empty():
                pending += self.queue.get_nowait()
            chunk, pending = pending[: 2 * FRAME], pending[2 * FRAME :]
            chunk = chunk.ljust(2 * FRAME, b"\x00") if chunk else SILENCE
            await self.source.capture_frame(rtc.AudioFrame(chunk, RATE, 1, FRAME))

    def agent_state(self) -> str:
        for participant in self.room.remote_participants.values():
            return participant.attributes.get("lk.agent.state", "")
        return ""

    async def quiet(self, timeout: float = 30) -> None:
        """Wait until the agent has finished speaking and is listening."""
        deadline = time.monotonic() + timeout
        steady = 0.0
        while time.monotonic() < deadline:
            steady = steady + 0.2 if self.agent_state() == "listening" else 0.0
            if steady >= 1.2:
                return
            await asyncio.sleep(0.2)
        raise AssertionError(f"the agent never went quiet (state: {self.agent_state()!r})")

    async def say(self, text: str) -> None:
        await self.quiet()
        self.seen = len(self.messages)
        print(f"\n > {text}")
        audio = speech(text)
        self.queue.put_nowait(audio)
        await asyncio.sleep(len(audio) / 2 / RATE)

    async def tap(self, **message: str) -> None:
        await self.quiet()
        self.seen = len(self.messages)
        print(f"\n > [tap] {message}")
        await self.room.local_participant.publish_data(
            json.dumps(message), reliable=True, topic=TOPIC
        )

    async def expect(self, kind: str, timeout: float = 30) -> dict:
        """The first message of this kind since the caller last spoke."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for message in self.messages[self.seen :]:
                if message["type"] == kind:
                    return message
            await asyncio.sleep(0.2)
        got = [message["type"] for message in self.messages[self.seen :]]
        raise AssertionError(f"expected '{kind}' after speaking, got {got}")

    def since(self, kind: str) -> list[dict]:
        return [message for message in self.messages[self.seen :] if message["type"] == kind]

    async def leave(self) -> None:
        self.pump.cancel()
        await self.room.disconnect()


def stock(code: str) -> int:
    items = httpx.get(f"{BASE}/api/stock").raise_for_status().json()
    return next(item["stock"] for item in items if item["code"] == code)


def check(condition: bool, what: str) -> None:
    print(("   ok  " if condition else "   FAIL ") + what)
    if not condition:
        raise AssertionError(what)


BADI_PATTI = "मशीन दो से पाँच सौ बड़ी पट्टी बन गयी"


async def unknown_word(caller: Caller) -> None:
    """An unknown word is asked about once, taught, read back and saved on yes."""
    before = stock("B312")
    await caller.say(BADI_PATTI)
    asked = await caller.expect("candidates")
    check("B312" in [item["code"] for item in asked["items"]], "the 12 inch box is offered")
    check(stock("B312") == before, "nothing saved while asking")
    await caller.say("थ्री प्लाई बारह इंच वाला")
    card = (await caller.expect("card"))["card"]
    check(card["item_code"] == "B312" and card["quantity"] == 500, "card shows 500 of B312")
    check(card["party"] == "Machine 2" and card["type"] == "produced", "produced on Machine 2")
    check(bool(caller.since("words")), "the word was learned")
    learned = httpx.get(f"{BASE}/api/words").raise_for_status().json()
    check([word["word"] for word in learned] == ["badi patti"], "only 'badi patti' was learned")
    check(stock("B312") == before, "nothing saved before the yes")
    await caller.say("हाँ")
    await caller.expect("saved")
    check(stock("B312") == before + 500, "stock went up by 500 after the yes")


async def learned_word_then_no(caller: Caller) -> None:
    """The learned word is not asked about again, and a no saves nothing."""
    before = stock("B312")
    await caller.say(BADI_PATTI)
    card = (await caller.expect("card"))["card"]
    check(not caller.since("candidates"), "the learned word was not asked about again")
    check(card["item_code"] == "B312", "card shows B312")
    await caller.say("नहीं")
    await caller.expect("cleared")
    check(stock("B312") == before, "nothing saved after the no")


async def ambiguous_then_corrected(caller: Caller) -> None:
    """Two kraft papers: it asks which. A yes with a correction does not save."""
    before = stock("K120")
    await caller.say("बालाजी क्राफ्ट से बीस रील क्राफ्ट आया")
    asked = await caller.expect("candidates")
    codes = {item["code"] for item in asked["items"]}
    check({"K120", "K150"} <= codes, "both kraft papers are offered")
    await caller.say("एक सौ बीस जी एस एम वाला")
    card = (await caller.expect("card"))["card"]
    check(card["item_code"] == "K120" and card["quantity"] == 20, "card shows 20 of K120")
    check(card["party"] == "Balaji Kraft", "from Balaji Kraft")
    await caller.say("हाँ, लेकिन क्वांटिटी गलत है, तीस रील है")
    card = (await caller.expect("card"))["card"]
    check(card["quantity"] == 30, "the corrected card shows 30")
    check(not caller.since("saved") and stock("K120") == before, "the corrected yes did not save")
    await caller.say("हाँ, सही है")
    await caller.expect("saved")
    check(stock("K120") == before + 30, "stock went up by 30")
    learned = httpx.get(f"{BASE}/api/words").raise_for_status().json()
    check("kraft" not in [word["word"] for word in learned], "'kraft' was not learned as a word")


async def refused_issue(caller: Caller) -> None:
    """Issuing more than is in stock is refused by the inventory and said aloud."""
    before = stock("K150")
    await caller.say("मशीन एक को पाँच सौ रील एक सौ पचास जी एस एम क्राफ्ट इशू किया")
    card = (await caller.expect("card"))["card"]
    check(card["type"] == "issued" and card["item_code"] == "K150", "card shows an issue of K150")
    await caller.say("हाँ")
    refused = await caller.expect("refused")
    check("cannot issue" in refused["reason"], "the inventory's reason is passed on")
    check(stock("K150") == before, "nothing saved")


async def large_quantity(caller: Caller) -> None:
    """A quantity above the usual maximum needs its own pakka, then the yes."""
    before = stock("K150")
    await caller.say("श्री पेपर्स से पाँच हज़ार रील एक सौ पचास जी एस एम क्राफ्ट आया")
    card = (await caller.expect("card"))["card"]
    check(card["needs_pakka"] and card["quantity"] == 5000, "card asks pakka for 5000")
    await caller.say("हाँ, पक्का")
    card = (await caller.expect("card"))["card"]
    check(not card["needs_pakka"], "the pakka only moves it to the read-back")
    check(stock("K150") == before, "nothing saved after the pakka alone")
    await caller.say("हाँ")
    await caller.expect("saved")
    check(stock("K150") == before + 5000, "saved after the second yes")


async def cancel_last(caller: Caller) -> None:
    """The newest entry is cancelled by voice and its stock put back."""
    entries = httpx.get(f"{BASE}/api/entries").raise_for_status().json()
    newest = entries[0]
    before = stock(newest["item_code"])
    await caller.say("लास्ट एंट्री कैंसिल करो")
    cancelled = await caller.expect("cancelled")
    check(cancelled["entry"]["id"] == newest["id"], "the newest entry was the one cancelled")
    change = newest["quantity"] if newest["type"] == "issued" else -newest["quantity"]
    check(stock(newest["item_code"]) == before + change, "its stock was put back")


async def tap_yes(caller: Caller) -> None:
    """A tap on Yes saves the entry the same as the spoken word."""
    before = stock("B314")
    await caller.say("मशीन तीन से पचास पीस थ्री प्लाई चौदह इंच बॉक्स बना")
    card = (await caller.expect("card"))["card"]
    check(card["item_code"] == "B314" and card["quantity"] == 50, "card shows 50 of B314")
    await caller.tap(type="yes")
    await caller.expect("saved")
    check(stock("B314") == before + 50, "stock went up by 50 after the tap")


async def lesson(caller: Caller) -> None:
    """A first-time worker is taught yes, no and cancel by voice, and nothing is saved."""
    stock_before, entries_before = stock("K120"), stock("B314")
    await caller.say("श्री पेपर्स से बीस रील एक सौ बीस जी एस एम क्राफ्ट पेपर आया")
    card = (await caller.expect("card"))["card"]
    check(card["lesson"] == "yes" and card["item_code"] == "K120", "practice card for K120, asks for a yes")
    await caller.say("हाँ")
    step = await caller.expect("lesson")
    check(step["expects"] == "no", "after the yes, the lesson moves on to no")
    check(stock("K120") == stock_before, "the yes saved nothing")

    await caller.say("मशीन एक से पचास पीस थ्री प्लाई चौदह इंच बॉक्स बना")
    card = (await caller.expect("card"))["card"]
    check(card["lesson"] == "no" and card["item_code"] == "B314", "practice card for B314, asks for a no")
    await caller.say("नहीं")
    step = await caller.expect("lesson")
    check(step["expects"] == "cancel", "after the no, the lesson moves on to cancel")

    await caller.say("लास्ट एंट्री कैंसिल")
    await caller.expect("practised")
    check(stock("K120") == stock_before and stock("B314") == entries_before, "the lesson changed no stock")

    await caller.say("बालाजी क्राफ्ट से दस रील एक सौ बीस जी एस एम क्राफ्ट पेपर आया")
    card = (await caller.expect("card"))["card"]
    check(not card["practice"], "the next card is a real one")
    await caller.say("हाँ")
    await caller.expect("saved")
    check(stock("K120") == stock_before + 10, "the first real entry after the lesson is saved")


SCENARIOS = {
    scenario.__name__: scenario
    for scenario in (
        unknown_word,
        learned_word_then_no,
        ambiguous_then_corrected,
        refused_issue,
        large_quantity,
        cancel_last,
        tap_yes,
        lesson,
    )
}


async def main(names: list[str]) -> int:
    failed = []
    for name in names or list(SCENARIOS):
        print(f"\n=== {name}: {SCENARIOS[name].__doc__}")
        caller = Caller(lesson=name == "lesson")
        try:
            await caller.join()
            await asyncio.sleep(8 if name == "lesson" else 4)  # the agent joins, then greets
            await SCENARIOS[name](caller)
        except AssertionError as error:
            failed.append(name)
            print(f"   FAILED: {error}")
        finally:
            await caller.leave()
    print(f"\n{len(names or SCENARIOS) - len(failed)} passed, {len(failed)} failed {failed or ''}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
