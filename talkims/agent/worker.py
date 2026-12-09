"""The voice agent: joins a LiveKit room and talks, through Gemini Live.

It carries messages and decides nothing about an entry itself: `core.py`
holds the rules, the inventory system is reached through MCP, and the page is
told what to show over LiveKit data messages. The model can read the
inventory's lists but cannot write to it; only the code here calls
`save_entry` and `undo_entry`, and only after the worker's yes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from typing import Any

from google.genai import types as genai_types
from livekit import rtc
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, RunContext, cli, mcp
from livekit.agents import function_tool
from livekit.plugins import google

from talkims import config, inv_client
from talkims.agent import core
from talkims.agent.calllog import CallLog

logger = logging.getLogger("talkims.agent")

AGENT_NAME = "talkims"
TOPIC = "talkims"
READ_ONLY_TOOLS = ["list_items", "list_suppliers", "list_machines"]
#: Gemini's transcript of a turn can arrive a moment after the model has
#: already acted on the audio, so a yes is waited for this long before the
#: check gives up and the model asks again.
ANSWER_WAIT_S = 2.5
#: How long the model has to act on a clear yes before the code does it.
YES_NET_S = 4.0


@dataclass
class Conversation:
    """One room's state. `AgentSession(userdata=...)` carries it to the tools."""

    room: rtc.Room
    catalog: core.Catalog
    words: core.FactoryWords
    log: CallLog
    turns: core.Turns = field(default_factory=core.Turns)
    pending: core.Pending | None = None
    asking_word: str = ""
    tapped_yes: bool = False
    #: Set while a first-time worker is being taught: the same tools run, and
    #: nothing reaches the inventory.
    lesson: core.Lesson | None = None
    #: Counts answers acted on, so a yes the model let pass can be told apart.
    handled: int = 0

    async def show(self, kind: str, **fields: Any) -> None:
        """Tell the page what to show. Everything shown is also the call's record."""
        self.log.write(kind, **fields)
        payload = json.dumps({"type": kind, **fields}, ensure_ascii=False)
        try:
            await self.room.local_participant.publish_data(payload, reliable=True, topic=TOPIC)
        except Exception:  # the page has gone; the conversation ends on its own
            logger.warning("could not reach the page", exc_info=True)

    async def show_card(self) -> None:
        assert self.pending is not None
        card = self.pending.as_card(self.catalog)
        lesson = self.lesson.expects if self.lesson else ""
        await self.show("card", card={**card, "practice": bool(lesson), "lesson": lesson})

    async def begin_lesson(self) -> str:
        sentences = {example["type"]: example["sentence"] for example in core.examples(self.catalog)}
        if not sentences:
            return say("Boliye.")
        self.pending = None
        self.lesson = core.Lesson(sentences["received"], sentences["produced"])
        await self.show("cleared")
        await self.show("lesson", **self.lesson.page())
        return "This is a lesson; nothing is saved. " + say(self.lesson.intro())

    async def next_lesson_step(self) -> str:
        assert self.lesson is not None
        self.pending = None
        await self.show("cleared")
        line = self.lesson.advance()
        await self.show("lesson", **self.lesson.page())
        return "Practice, NOT saved. " + say(line)

    def question(self) -> str:
        """The sentence for the pending entry: the pakka check first, then the read-back."""
        assert self.pending is not None
        if not self.pending.checked:
            return core.pakka_question(self.pending, self.catalog)
        sentence = core.read_back(self.pending, self.catalog)
        return self.lesson.read_back(sentence) if self.lesson else sentence

    async def worker_said_yes(self) -> bool:
        """Whether the worker's own words since the last question are a yes."""
        if self.tapped_yes:
            self.tapped_yes = False
            return True
        deadline = time.monotonic() + ANSWER_WAIT_S
        while not self.turns.answer() and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        answer = self.turns.answer()
        self.turns.mark_used()
        confirmed = core.confirms(answer)
        self.log.write("answer", text=answer, yes=confirmed)
        return confirmed

    async def confirm(self) -> str:
        """What follows a yes: the pakka check passes, or the entry is saved."""
        pending = self.pending
        if pending is None:
            return "Nothing is waiting to be saved. Ask the worker to say the entry again."
        self.handled += 1
        if not pending.checked:
            pending.checked = True
            await self.show_card()
            return (
                "Quantity checked, NOT saved yet. "
                + say(core.read_back(pending, self.catalog))
                + " When the worker answers yes to that, call confirm_entry again."
            )
        if self.lesson:
            if self.lesson.expects == "no":
                return "Keep the entry waiting. " + say(core.Lesson.SAY_NO)
            return await self.next_lesson_step()
        try:
            result = await inv_client.call(
                "save_entry",
                type=pending.type,
                item_code=pending.item_code,
                quantity=pending.quantity,
                party=pending.party,
            )
        except inv_client.InventoryUnavailable:
            return "Not saved. " + say("Inventory system se jawab nahi aaya. Phir se boliye.")
        self.pending = None
        if not result["ok"]:
            await self.show("refused", reason=result["reason"])
            return (
                "NOT saved: the inventory system refused. Tell the worker this reason in "
                f"their language, and nothing else: {result['reason']}"
            )
        await self.show("saved", entry=result["entry"])
        return "Saved. " + say("Save ho gaya.")

    async def drop(self) -> str:
        self.handled += 1
        if self.lesson and self.lesson.expects == "no":
            return await self.next_lesson_step()
        self.pending = None
        await self.show("cleared")
        return say(self.lesson.again() if self.lesson else "Phir se boliye.")


def say(sentence: str) -> str:
    return f'Say exactly this, in the worker\'s language: "{sentence}"'


@function_tool
async def propose_entry(
    context: RunContext[Conversation], type: str, item_code: str, quantity: int, party: str
) -> str:
    """Put one stock entry in front of the worker for their yes. Saves nothing.

    Args:
        type: received, issued or produced.
        item_code: The item's code from the ITEMS list, for example B312.
        quantity: How many, as a whole number.
        party: The supplier for a receipt, the machine otherwise.
    """
    talk = context.userdata
    if talk.lesson and talk.lesson.expects == "cancel":
        return "Not recorded. " + say(core.Lesson.SAY_CANCEL)
    asked = core.propose(talk.catalog, type, item_code, quantity, party)
    if asked.pending is None:
        return f"Not recorded: the {asked.ask} is missing or unknown. " + say(
            core.ASK_PHRASES[asked.ask]
        )
    talk.pending = asked.pending
    talk.tapped_yes = False
    talk.turns.mark_used()
    await talk.show_card()
    return say(talk.question()) + " When the worker answers yes, call confirm_entry."


@function_tool
async def confirm_entry(context: RunContext[Conversation]) -> str:
    """Call when the worker says yes to the entry you read back."""
    talk = context.userdata
    if talk.pending is None:
        return "Nothing is waiting to be saved. Ask the worker to say the entry again."
    if not await talk.worker_said_yes():
        return "Not confirmed: the worker has not clearly said yes. " + say(talk.question())
    return await talk.confirm()


@function_tool
async def reject_entry(context: RunContext[Conversation]) -> str:
    """Call when the worker says no and wants to drop the entry you read back."""
    return await context.userdata.drop()


@function_tool
async def ask_item(context: RunContext[Conversation], word: str, candidate_codes: list[str]) -> str:
    """Show up to three items as buttons when a word is unknown or fits two items.

    Args:
        word: The word the worker used, as they said it.
        candidate_codes: Up to three item codes it could mean, closest first.
    """
    talk = context.userdata
    codes = [code for code in candidate_codes if code in talk.catalog.items][:3]
    if not codes:
        codes = list(talk.catalog.items)[:3]
    talk.asking_word = word
    talk.turns.mark_used()
    names = [talk.catalog.items[code]["name"] for code in codes]
    await talk.show(
        "candidates",
        word=word,
        items=[{"code": code, "name": name} for code, name in zip(codes, names)],
    )
    return say(f"{word} kaun sa item hai?") + " Then name these: " + "; ".join(names) + "."


@function_tool
async def teach_word(context: RunContext[Conversation], word: str, item_code: str) -> str:
    """Remember that this factory's word means this item. Call once the worker has
    said which item an unknown word is.

    Args:
        word: The factory's word, as the worker said it.
        item_code: The item's code from the ITEMS list.
    """
    talk = context.userdata
    if item_code not in talk.catalog.items:
        return "Not learned: that item code is not in the list. " + say("Kaun sa item?")
    if not core.is_factory_word(talk.catalog, word):
        talk.asking_word = ""
        return (
            f'Not learned: "{word}" is part of an item\'s own name, so it stays a question '
            "each time. Now call propose_entry."
        )
    learned = talk.words.teach(word, item_code)
    talk.asking_word = ""
    await talk.show("words", words=described(learned, talk.catalog))
    return (
        f'Learned: "{word}" means {item_code}. Do not ask about this word again. '
        "Now call propose_entry."
    )


@function_tool
async def cancel_last(context: RunContext[Conversation]) -> str:
    """Cancel the newest saved entry and put its stock back."""
    talk = context.userdata
    if talk.lesson:
        if talk.lesson.expects != "cancel":
            return say(core.Lesson.NOT_CANCELLED)
        talk.lesson = None
        await talk.show("practised")
        return "Lesson over; entries are real from now. " + say(core.Lesson.DONE)
    try:
        result = await inv_client.call("undo_entry")
    except inv_client.InventoryUnavailable:
        return say("Inventory system se jawab nahi aaya. Phir se boliye.")
    if not result["ok"]:
        return f"Nothing cancelled. Tell the worker this reason in their language: {result['reason']}"
    entry = result["entry"]
    await talk.show("cancelled", entry=entry)
    return say(f"Cancel ho gaya: {entry['quantity']} {entry['unit']}, {entry['item_name']}.")


@function_tool
async def start_lesson(context: RunContext[Conversation]) -> str:
    """Teach the worker how to speak an entry. Call when they ask how to use this."""
    return await context.userdata.begin_lesson()


TOOLS = [propose_entry, confirm_entry, reject_entry, ask_item, teach_word, cancel_last, start_lesson]


def described(words: dict[str, str], catalog: core.Catalog) -> list[dict]:
    return [
        {"word": word, "item_name": catalog.items[code]["name"]}
        for word, code in words.items()
        if code in catalog.items
    ]


async def entrypoint(ctx: JobContext) -> None:
    await ctx.connect()
    try:
        catalog = core.Catalog.build(
            await inv_client.call("list_items"),
            await inv_client.call("list_suppliers"),
            await inv_client.call("list_machines"),
        )
    except inv_client.InventoryUnavailable:
        logger.error("the inventory system did not answer; leaving the room")
        ctx.shutdown(reason="The inventory system is not reachable.")
        return

    words = core.FactoryWords(config.FACTORY_WORDS_FILE)
    log = CallLog(config.DATA_DIR, ctx.room.name)
    talk = Conversation(room=ctx.room, catalog=catalog, words=words, log=log)
    session: AgentSession[Conversation] = AgentSession(
        llm=google.realtime.RealtimeModel(
            model=config.GEMINI_LIVE_MODEL,
            voice=config.GEMINI_VOICE,
            temperature=0.2,
            # The transcript is what the yes check reads. Telling it the
            # languages and this factory's words keeps a short "haan" from
            # being written down as something else.
            input_audio_transcription=genai_types.AudioTranscriptionConfig(
                language_codes=["hi-IN", "gu-IN", "en-IN"],
                custom_vocabulary=core.vocabulary(catalog, words.load()),
            ),
            # Without the languages, "Boliye" is sometimes written in Urdu script.
            output_audio_transcription=genai_types.AudioTranscriptionConfig(
                language_codes=["hi-IN", "gu-IN", "en-IN"],
            ),
            # A one-word "haan" is the most important thing the worker says,
            # and at the default sensitivity a short one is sometimes not
            # counted as speech at all. The cost is more false starts in noise.
            realtime_input_config=genai_types.RealtimeInputConfig(
                automatic_activity_detection=genai_types.AutomaticActivityDetection(
                    start_of_speech_sensitivity=genai_types.StartSensitivity.START_SENSITIVITY_HIGH,
                )
            ),
        ),
        userdata=talk,
    )

    async def _yes_left_unanswered(pending: core.Pending, handled: int) -> None:
        """Now and then the model answers a clear yes in its own words ("entry
        done") and calls nothing, which would tell the worker a thing is saved
        that is not. The yes is the worker's, so the code acts on it."""
        await asyncio.sleep(YES_NET_S)
        if talk.pending is pending and talk.handled == handled:
            logger.warning("the model let a yes pass; acting on it")
            await session.interrupt()
            session.generate_reply(instructions=await talk.confirm())

    @session.on("user_input_transcribed")
    def _heard(event: Any) -> None:
        if event.is_final:
            talk.turns.heard(event.transcript)
            asyncio.create_task(talk.show("heard", text=event.transcript))
            if talk.pending is not None and core.is_yes(event.transcript):
                asyncio.create_task(_yes_left_unanswered(talk.pending, talk.handled))

    @session.on("function_tools_executed")
    def _tools(event: Any) -> None:
        for call, output in zip(event.function_calls, event.function_call_outputs):
            try:
                arguments = json.loads(call.arguments or "{}")
            except ValueError:
                arguments = call.arguments
            log.write(
                "tool",
                name=call.name,
                arguments=arguments,
                output=output.output,
                error=output.is_error,
            )

    @session.on("conversation_item_added")
    def _said(event: Any) -> None:
        item = event.item
        if getattr(item, "role", "") != "assistant":
            return
        text = core.spoken_text(getattr(item, "text_content", None) or "")
        if text:
            asyncio.create_task(talk.show("said", text=text))

    async def _from_page(message: dict) -> None:
        """A tap on the page does what the spoken word would have done."""
        kind = message.get("type")
        log.write("tap", tap=message)
        # A tap often lands while the read-back is still being spoken; without
        # this the reply to the tap is lost behind it.
        await session.interrupt()
        if kind == "yes" and talk.pending is not None:
            session.generate_reply(instructions=await talk.confirm())
        elif kind == "no" and talk.pending is not None:
            session.generate_reply(instructions=await talk.drop())
        elif kind == "teach":
            session.generate_reply(instructions=await talk.begin_lesson())
        elif kind == "skip" and talk.lesson is not None:
            talk.lesson = None
            talk.pending = None
            await talk.show("cleared")
            session.generate_reply(instructions=say("Boliye."))
        elif kind == "pick" and message.get("code") in catalog.items:
            code = message["code"]
            name = catalog.items[code]["name"]
            word = talk.asking_word
            session.generate_reply(
                instructions=(
                    f'The worker tapped the item {code} ({name}) for the word "{word}". '
                    "If that word is not in THIS FACTORY'S OWN WORDS or the ITEMS list, call "
                    f'teach_word with word "{word}" and item_code {code}. Then call '
                    f"propose_entry with item_code {code} and the other values already said."
                )
            )

    @ctx.room.on("data_received")
    def _data(packet: rtc.DataPacket) -> None:
        if packet.topic != TOPIC:
            return
        try:
            message = json.loads(packet.data)
        except ValueError:
            return
        if isinstance(message, dict):
            asyncio.create_task(_from_page(message))

    await session.start(
        agent=Agent(
            instructions=core.instructions(catalog, words.load()),
            tools=TOOLS,
            # The model reads the inventory's lists itself, and nothing more:
            # save_entry and undo_entry are not in its reach.
            mcp_servers=[mcp.MCPServerHTTP(config.INVENTORY_MCP_URL, allowed_tools=READ_ONLY_TOOLS)],
        ),
        room=ctx.room,
    )
    # The page asks for the lesson in its token, so it is known before the
    # first word is spoken.
    worker = await ctx.wait_for_participant()
    practice = worker.attributes.get("practice") == "1"
    log.write("start", room=ctx.room.name, practice=practice)

    async def _ended(reason: str = "") -> None:
        log.write("end", reason=reason)

    ctx.add_shutdown_callback(_ended)
    if practice:
        session.generate_reply(instructions=await talk.begin_lesson())
    else:
        session.generate_reply(instructions=say("Boliye."))


def build_server() -> AgentServer:
    server = AgentServer(
        ws_url=config.LIVEKIT_URL,
        api_key=config.LIVEKIT_API_KEY,
        api_secret=config.LIVEKIT_API_SECRET,
        # One conversation at a time is the prototype; LiveKit's defaults keep
        # ten warm processes and refuse rooms under CPU load, for a fleet.
        num_idle_processes=1,
        load_threshold=float("inf"),
    )
    # Named, so only rooms whose token asks for this agent get it. Unnamed,
    # LiveKit would hand it every room on the project.
    server.rtc_session(entrypoint, agent_name=AGENT_NAME)
    return server


def main() -> None:
    logger.setLevel(logging.INFO)
    missing = config.missing_voice_keys()
    if missing:
        # The page still works without voice, so this is not a failure: stay
        # up and quiet rather than make `docker compose up` look broken.
        print(f"Voice is off: key not set ({', '.join(missing)}). See .env.example.", flush=True)
        while True:
            time.sleep(3600)
    if len(sys.argv) == 1:
        sys.argv.append("start")
    cli.run_app(build_server())
