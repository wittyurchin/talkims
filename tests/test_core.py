import pytest

from talkims.agent import core
from talkims.inventory.store import Store


@pytest.fixture
def catalog():
    store = Store()
    return core.Catalog.build(store.list_items(), store.suppliers, store.machines)


@pytest.mark.parametrize(
    "said",
    ["haan", "Haan.", "ha ji", "yes", "sahi hai", "theek hai", "हाँ", "हां जी", "હા", "Haan, sahi hai."],
)
def test_a_plain_yes_is_a_yes(said):
    assert core.is_yes(said)


@pytest.mark.parametrize(
    "said",
    [
        "nahi",
        "Haan, lekin quantity galat hai",
        "Nahi, sahi nahi hai",
        "Haan nahi, ruk jaiye",
        "नहीं",
        "ના",
        "machine do se paanch sau badi patti ban gayi",
        "",
    ],
)
def test_a_yes_taken_back_or_missing_is_not_a_yes(said):
    assert not core.is_yes(said)


def test_ha_inside_nahi_does_not_count():
    assert "ha" not in core.words_of("nahi")
    assert not core.is_yes("nahi nahi")


def test_a_complete_proposal_becomes_the_pending_entry(catalog):
    asked = core.propose(catalog, "produced", "B312", 500, "machine 2")
    assert asked.pending is not None
    assert asked.pending.party == "Machine 2"
    assert asked.pending.checked
    assert core.read_back(asked.pending, catalog) == (
        "500 piece, 3-ply box 12 inch, Machine 2, produced. Sahi hai?"
    )


@pytest.mark.parametrize(
    ("args", "ask"),
    [
        (("bought", "K120", 5, "Balaji Kraft"), "type"),
        (("received", "KRAFT", 5, "Balaji Kraft"), "item"),
        (("received", "K120", 0, "Balaji Kraft"), "quantity"),
        (("received", "K120", 5, "Machine 1"), "supplier"),
        (("issued", "K120", 5, "Balaji Kraft"), "machine"),
    ],
)
def test_a_value_not_in_the_lists_names_the_part_to_ask_for(catalog, args, ask):
    asked = core.propose(catalog, *args)
    assert asked.pending is None
    assert asked.ask == ask


def test_a_quantity_above_the_usual_maximum_needs_its_own_yes(catalog):
    pending = core.propose(catalog, "received", "K120", 5000, "Shree Papers").pending
    assert pending is not None and not pending.checked
    assert core.pakka_question(pending, catalog) == "5000 reel? Pakka?"
    assert pending.as_card(catalog)["needs_pakka"]


def test_the_order_sentence_is_not_the_yes_to_its_own_read_back():
    turns = core.Turns()
    turns.heard("haan bhai, Balaji Kraft se bees reel kraft aaya")
    turns.mark_used()
    assert turns.answer() == ""
    turns.heard("haan")
    assert core.is_yes(turns.answer())
    turns.mark_used()
    assert turns.answer() == ""


def test_a_taught_word_is_kept_and_put_in_the_instructions(tmp_path, catalog):
    words = core.FactoryWords(tmp_path / "words.json")
    assert words.load() == {}
    words.teach("Badi  Patti", "B312")
    assert words.load() == {"badi patti": "B312"}
    text = core.instructions(catalog, words.load())
    assert '"badi patti" means B312 (3-ply box 12 inch)' in text
    assert "K150: 150 GSM kraft paper" in text


@pytest.mark.parametrize("said", ["haan", "हां, सही है।", "हाथ पका", "好。", "ha ji bilkul"])
def test_a_short_answer_with_nothing_against_it_lets_the_save_go_ahead(said):
    assert core.confirms(said)


@pytest.mark.parametrize(
    "said",
    ["", "नहीं।", "लेकिन क्वांटिटी गलत है, 30 रील है।", "haan lekin tees reel", "machine do se paanch sau badi patti ban gayi"],
)
def test_a_no_a_correction_a_long_answer_or_silence_does_not(said):
    assert not core.confirms(said)


def test_only_the_factorys_own_words_are_worth_learning(catalog):
    assert core.is_factory_word(catalog, "badi patti")
    assert not core.is_factory_word(catalog, "kraft")
    assert not core.is_factory_word(catalog, "3-ply box")
    assert not core.is_factory_word(catalog, "")


def test_the_transcribers_marks_are_not_shown_as_speech():
    assert core.spoken_text("<no speech>{pause}") == ""
    assert core.spoken_text("<speaker:0>\nBoliye.") == "Boliye."


def test_the_vocabulary_holds_the_factorys_items_and_own_words(catalog):
    phrases = core.vocabulary(catalog, {"badi patti": "B312"})
    assert {"3-ply box 12 inch", "Balaji Kraft", "Machine 2", "badi patti", "हाँ"} <= set(phrases)


def test_guide_examples_use_only_what_the_inventory_has():
    from talkims.inventory.store import Store

    store = Store()
    catalog = core.Catalog.build(store.list_items(), store.suppliers, store.machines)
    received, issued, produced = core.examples(catalog)
    assert received["sentence"] == "Shree Papers se bees reel 120 GSM kraft paper aaya"
    assert "Machine 1" in issued["sentence"] and "Machine 1" in produced["sentence"]
    assert core.examples(core.Catalog.build([], [], [])) == []
