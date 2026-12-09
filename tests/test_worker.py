"""The agent's tools end to end, with a real inventory behind them and no LiveKit.

What the model would do is played by the test: it calls the tools in the
order the instructions give, and the worker's words are fed in as transcripts.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from talkims import inv_client
from talkims.agent import core, worker
from talkims.agent.calllog import CallLog
from talkims.inventory.store import Refused, Store


class FakeRoom:
    def __init__(self):
        self.shown = []
        self.local_participant = self

    async def publish_data(self, payload, *, reliable=True, topic=""):
        self.shown.append(json.loads(payload))


@pytest.fixture
def talk(tmp_path, monkeypatch):
    store = Store()

    async def call(tool, **arguments):
        try:
            result = getattr(store, tool)(**arguments)
        except Refused as refused:
            return {"ok": False, "reason": str(refused)}
        return {"ok": True, "entry": result} if tool in ("save_entry", "undo_entry") else result

    monkeypatch.setattr(inv_client, "call", call)
    monkeypatch.setattr(worker, "ANSWER_WAIT_S", 0.05)
    catalog = core.Catalog.build(store.list_items(), store.suppliers, store.machines)
    conversation = worker.Conversation(
        room=FakeRoom(),
        catalog=catalog,
        words=core.FactoryWords(tmp_path / "words.json"),
        log=CallLog(tmp_path, "talkims-test"),
    )
    conversation.store = store
    return conversation


def run(tool, talk, **arguments):
    return asyncio.run(tool(SimpleNamespace(userdata=talk), **arguments))


def stock(talk, code):
    return talk.store.items[code].stock


def test_an_unknown_word_is_asked_once_taught_then_saved_on_yes(talk):
    talk.turns.heard("machine do se paanch sau badi patti ban gayi")
    asked = run(worker.ask_item, talk, word="badi patti", candidate_codes=["B312", "B314"])
    assert "badi patti kaun sa item hai?" in asked
    assert talk.room.shown[-1]["type"] == "candidates"

    talk.turns.heard("three-ply barah inch")
    run(worker.teach_word, talk, word="badi patti", item_code="B312")
    assert talk.words.load() == {"badi patti": "B312"}

    said = run(worker.propose_entry, talk, type="produced", item_code="B312", quantity=500, party="Machine 2")
    assert "500 piece, 3-ply box 12 inch, Machine 2, produced. Sahi hai?" in said
    assert talk.room.shown[-1]["card"]["quantity"] == 500
    assert stock(talk, "B312") == 100

    talk.turns.heard("haan")
    assert "Save ho gaya." in run(worker.confirm_entry, talk)
    assert stock(talk, "B312") == 600
    assert talk.room.shown[-1]["type"] == "saved"
    assert talk.pending is None


def test_the_call_is_written_down_as_it_happens(talk):
    run(worker.propose_entry, talk, type="received", item_code="K120", quantity=20, party="Shree Papers")
    talk.turns.heard("haan")
    run(worker.confirm_entry, talk)

    lines = [json.loads(line) for line in talk.log.path.read_text(encoding="utf-8").splitlines()]
    assert [line["event"] for line in lines] == ["card", "answer", "saved"]
    assert lines[1]["text"] == "haan" and lines[1]["yes"] is True
    assert lines[2]["entry"]["quantity"] == 20
    assert talk.log.path.parent.parent.name == "conversations"


def test_nothing_is_saved_when_the_model_confirms_without_a_yes(talk):
    talk.turns.heard("Balaji Kraft se bees reel kraft aaya")
    run(worker.propose_entry, talk, type="received", item_code="K120", quantity=20, party="Balaji Kraft")
    assert "Not confirmed" in run(worker.confirm_entry, talk)

    talk.turns.heard("haan, lekin quantity galat hai")
    assert "Not confirmed" in run(worker.confirm_entry, talk)
    assert stock(talk, "K120") == 100
    assert talk.pending is not None


def test_a_large_quantity_takes_two_yeses(talk):
    said = run(worker.propose_entry, talk, type="received", item_code="K120", quantity=5000, party="Shree Papers")
    assert "5000 reel? Pakka?" in said

    talk.turns.heard("haan pakka")
    assert "Sahi hai?" in run(worker.confirm_entry, talk)
    assert stock(talk, "K120") == 100

    # The same "pakka" must not also be the yes to the read-back.
    assert "Not confirmed" in run(worker.confirm_entry, talk)
    talk.turns.heard("haan")
    assert "Save ho gaya." in run(worker.confirm_entry, talk)
    assert stock(talk, "K120") == 5100


def test_a_refused_entry_is_spoken_and_not_saved(talk):
    run(worker.propose_entry, talk, type="issued", item_code="K150", quantity=400, party="Machine 1")
    talk.turns.heard("haan")
    answer = run(worker.confirm_entry, talk)
    assert "NOT saved" in answer and "Only 100 reel" in answer
    assert talk.room.shown[-1]["type"] == "refused"
    assert stock(talk, "K150") == 100


def test_a_tap_on_yes_counts_as_the_yes(talk):
    run(worker.propose_entry, talk, type="produced", item_code="B314", quantity=50, party="Machine 3")
    assert "Save ho gaya." in asyncio.run(talk.confirm())
    assert stock(talk, "B314") == 150


def test_cancel_last_puts_the_stock_back_and_says_what_it_removed(talk):
    run(worker.propose_entry, talk, type="produced", item_code="B314", quantity=50, party="Machine 3")
    talk.turns.heard("yes")
    run(worker.confirm_entry, talk)
    assert "Cancel ho gaya: 50 piece, 3-ply box 14 inch." in run(worker.cancel_last, talk)
    assert stock(talk, "B314") == 100


def test_a_missing_part_is_asked_for_and_nothing_is_pending(talk):
    said = run(worker.propose_entry, talk, type="received", item_code="K120", quantity=0, party="Balaji Kraft")
    assert "Kitna?" in said
    assert talk.pending is None


def test_a_word_from_an_items_own_name_is_not_learned(talk):
    answer = run(worker.teach_word, talk, word="kraft", item_code="K120")
    assert "Not learned" in answer
    assert talk.words.load() == {}


def test_the_lesson_teaches_yes_no_and_cancel_and_saves_nothing(talk):
    talk.store.save_entry("received", "K150", 5, "Balaji Kraft")
    intro = asyncio.run(talk.begin_lesson())
    assert "Shree Papers se bees reel 120 GSM kraft paper aaya" in intro
    assert talk.room.shown[-1] == {
        "type": "lesson", "step": 1, "total": 3, "expects": "yes",
        "sentence": "Shree Papers se bees reel 120 GSM kraft paper aaya",
    }

    asked = run(worker.propose_entry, talk, type="received", item_code="K120", quantity=20, party="Shree Papers")
    assert "Sahi ho to haan boliye." in asked
    assert talk.room.shown[-1]["card"]["lesson"] == "yes"
    talk.turns.heard("haan")
    assert "Ab galat entry rokna seekhiye" in run(worker.confirm_entry, talk)
    assert stock(talk, "K120") == 100

    asked = run(worker.propose_entry, talk, type="produced", item_code="B314", quantity=50, party="Machine 1")
    assert "Nahi boliye." in asked
    talk.turns.heard("haan")
    assert "Is baar nahi boliye" in run(worker.confirm_entry, talk)
    assert talk.pending is not None
    assert "last entry cancel" in run(worker.reject_entry, talk)
    assert talk.room.shown[-1]["expects"] == "cancel"

    assert "Abhi boliye: last entry cancel." in run(
        worker.propose_entry, talk, type="received", item_code="K120", quantity=20, party="Shree Papers"
    )
    assert "Ab asli entry boliye." in run(worker.cancel_last, talk)
    assert talk.room.shown[-1]["type"] == "practised"
    assert talk.lesson is None
    assert stock(talk, "K150") == 105 and stock(talk, "B314") == 100

    run(worker.propose_entry, talk, type="received", item_code="K120", quantity=20, party="Shree Papers")
    talk.turns.heard("haan")
    run(worker.confirm_entry, talk)
    assert stock(talk, "K120") == 120


def test_a_no_in_the_first_lesson_step_asks_for_the_sentence_again(talk):
    asyncio.run(talk.begin_lesson())
    run(worker.propose_entry, talk, type="received", item_code="K120", quantity=20, party="Shree Papers")
    assert "Phir se boliye: Shree Papers" in run(worker.reject_entry, talk)
    assert talk.lesson.expects == "yes"
