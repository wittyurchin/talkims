"""The rules of a voice entry, with no LiveKit and no network in them.

The model proposes; this module decides. It checks a proposal against the
inventory system's lists, builds the sentence that is read back, and decides
whether the worker's words are a yes. The worker process in `worker.py` only
carries messages between this, the model, the page and the inventory system.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

ENTRY_TYPES = ("received", "issued", "produced")

YES_WORDS = {
    "haan", "han", "haa", "ha", "ji", "yes", "sahi", "theek", "thik", "ok", "okay",
    "correct", "pakka", "bilkul",
    "हाँ", "हां", "हा", "जी", "सही", "ठीक", "पक्का", "बिल्कुल",
    "હા", "જી", "સાચું", "બરાબર", "પાક્કું",
}
NO_WORDS = {
    "nahi", "nahin", "nai", "na", "no", "galat", "lekin", "ruk", "ruko", "cancel", "mat",
    "नहीं", "नही", "ना", "गलत", "लेकिन", "रुक", "रुको", "मत",
    "ના", "નહીં", "નથી", "ખોટું", "પણ",
}

# Letters of Latin, Devanagari and Gujarati, with their vowel signs, so a
# word is cut at spaces and punctuation and never in the middle of "nahi".
_WORD = re.compile(r"[A-Za-zऀ-ॿ઀-૿]+")


def words_of(text: str) -> set[str]:
    # The danda that ends a Hindi sentence sits inside the Devanagari block,
    # so "नहीं।" would otherwise be one word that matches nothing.
    text = text.replace("।", " ").replace("॥", " ")
    return {word.lower() for word in _WORD.findall(text)}


def is_yes(transcript: str) -> bool:
    """A yes to the read-back: it has a yes word and nothing that takes it back.

    "Haan, lekin quantity galat hai" is not a yes.
    """
    words = words_of(transcript)
    return bool(words & YES_WORDS) and not (words & NO_WORDS)


#: A one-breath answer is at most this many words.
SHORT_ANSWER_WORDS = 3


def confirms(transcript: str) -> bool:
    """Whether the worker's words let a save go ahead, once the model has heard a yes.

    The model hears the audio; this reads the transcript, which is a second,
    weaker listener. A short "haan" is often written down wrongly ("हाथ", or
    another script altogether), so the two are weighed like this: any word
    that takes a yes back refuses; a yes word allows; a short answer with
    neither allows, because the model heard yes and nothing written says
    otherwise; a long answer with no yes in it refuses, and so does silence.
    """
    words = words_of(transcript)
    if words & NO_WORDS:
        return False
    if words & YES_WORDS:
        return True
    return 0 < len(transcript.split()) <= SHORT_ANSWER_WORDS


def is_factory_word(catalog: "Catalog", word: str) -> bool:
    """Whether a word is the factory's own name for an item, worth remembering.

    A word that is already part of an item's name is not: "kraft" fits two
    papers, and learning it for one would hide the question next time.
    """
    said = words_of(word)
    in_names = set().union(*(words_of(item["name"]) for item in catalog.items.values()))
    return bool(said) and not (said & in_names)


def vocabulary(catalog: "Catalog", factory_words: dict[str, str]) -> list[str]:
    """Words the transcriber should expect: this factory's items, parties and own words."""
    phrases = [item["name"] for item in catalog.items.values()]
    phrases += catalog.suppliers + catalog.machines + list(factory_words)
    phrases += ["haan", "nahi", "pakka", "sahi hai", "हाँ", "नहीं", "पक्का", "सही है", "હા", "ના"]
    return phrases


_STAGE_NOTE = re.compile(r"<[^>]*>|\{[^}]*\}")


def spoken_text(text: str) -> str:
    """What the assistant said, without the transcriber's own marks such as "<no speech>"."""
    return " ".join(_STAGE_NOTE.sub(" ", text).split())


def is_no(transcript: str) -> bool:
    return bool(words_of(transcript) & NO_WORDS)


@dataclass
class Catalog:
    """What the inventory system said it has, read once when a conversation starts."""

    items: dict[str, dict]
    suppliers: list[str]
    machines: list[str]

    @classmethod
    def build(cls, items: list[dict], suppliers: list[str], machines: list[str]) -> Catalog:
        return cls({item["code"]: item for item in items}, list(suppliers), list(machines))

    def party(self, entry_type: str, said: str) -> str | None:
        """The supplier or machine meant by `said`, or None when it matches none."""
        options = self.suppliers if entry_type == "received" else self.machines
        wanted = _plain(said)
        if not wanted:
            return None
        for option in options:
            if _plain(option) == wanted:
                return option
        if entry_type != "received":
            # "2", "machine 2" and "Machine two" all arrive for the same machine.
            digits = re.sub(r"\D", "", said)
            for option in options:
                if digits and re.sub(r"\D", "", option) == digits:
                    return option
        return None


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


@dataclass
class Pending:
    """The one entry waiting for the worker's yes."""

    type: str
    item_code: str
    quantity: int
    party: str
    # False while a quantity above the item's usual maximum still needs its
    # own "pakka": that yes only marks it checked, and the next one saves.
    checked: bool = True

    def as_card(self, catalog: Catalog) -> dict:
        item = catalog.items[self.item_code]
        return {
            "type": self.type,
            "item_code": self.item_code,
            "item_name": item["name"],
            "unit": item["unit"],
            "quantity": self.quantity,
            "party": self.party,
            "needs_pakka": not self.checked,
        }


@dataclass
class Asked:
    """What `propose` answers: a pending entry, or the one part to ask for."""

    pending: Pending | None = None
    ask: str = ""


def propose(catalog: Catalog, type: str, item_code: str, quantity: int, party: str) -> Asked:
    """Check the model's reading of a sentence against the inventory's own lists."""
    if type not in ENTRY_TYPES:
        return Asked(ask="type")
    if item_code not in catalog.items:
        return Asked(ask="item")
    if not isinstance(quantity, int) or quantity <= 0:
        return Asked(ask="quantity")
    known_party = catalog.party(type, party)
    if known_party is None:
        return Asked(ask="supplier" if type == "received" else "machine")
    item = catalog.items[item_code]
    return Asked(
        pending=Pending(
            type=type,
            item_code=item_code,
            quantity=quantity,
            party=known_party,
            checked=quantity <= item["usual_maximum"],
        )
    )


def examples(catalog: Catalog) -> list[dict]:
    """One sentence a worker could say for each kind of entry, made from this
    inventory's own lists so the guide never names something it does not have."""
    if not (catalog.items and catalog.suppliers and catalog.machines):
        return []
    items = list(catalog.items.values())
    raw, made = items[0], items[-1]
    supplier, machine = catalog.suppliers[0], catalog.machines[0]
    return [
        {"type": "received", "sentence": f"{supplier} se bees {raw['unit']} {raw['name']} aaya"},
        {"type": "issued", "sentence": f"{machine} ko das {raw['unit']} {raw['name']} diya"},
        {"type": "produced", "sentence": f"{machine} se pachaas {made['unit']} {made['name']} bana"},
    ]


LESSON_STEPS = ("yes", "no", "cancel")


@dataclass
class Lesson:
    """A first-time worker's spoken lesson: three things, each learned by doing
    it once. Nothing in it is saved. `expects` is what the worker does next."""

    received: str
    produced: str
    step: int = 0

    SAY_NO = "Is baar nahi boliye, taaki entry hat jaye."
    SAY_CANCEL = "Abhi boliye: last entry cancel."
    NOT_CANCELLED = "Yeh practice hai, kuch cancel nahi hua."
    DONE = "Shabash, aapne seekh liya. Practice mein kuch save nahi hua. Ab asli entry boliye."

    @property
    def expects(self) -> str:
        return LESSON_STEPS[self.step]

    def intro(self) -> str:
        return (
            "Namaste. Chaliye seekhte hain, kuch save nahi hoga. "
            f"Maal aaye to aise boliye: {self.received}. Ab aap boliye."
        )

    def again(self) -> str:
        return f"Koi baat nahi. Phir se boliye: {self.received}."

    def read_back(self, sentence: str) -> str:
        if self.expects == "no":
            return f"{sentence} Maan lijiye yeh galat hai. Nahi boliye."
        return f"{sentence} Sahi ho to haan boliye."

    def advance(self) -> str:
        """Move to the next thing to learn; the sentence that introduces it."""
        self.step += 1
        if self.expects == "no":
            return f"Shabash. Ab galat entry rokna seekhiye. Boliye: {self.produced}."
        return (
            "Bahut badhiya, entry hat gayi. Aakhri baat: galat entry save ho jaye "
            "to boliye, last entry cancel. Ab boliye."
        )

    def page(self) -> dict:
        """What the page draws: which step, and the words to say, for whoever can read."""
        say = {"yes": self.received, "no": self.produced, "cancel": "Last entry cancel"}
        return {"step": self.step + 1, "total": len(LESSON_STEPS), "expects": self.expects,
                "sentence": say[self.expects]}


ASK_PHRASES = {
    "type": "Aaya, issue hua, ya bana?",
    "item": "Kaun sa item?",
    "quantity": "Kitna?",
    "supplier": "Kis supplier se?",
    "machine": "Kaun si machine?",
}


def read_back(pending: Pending, catalog: Catalog) -> str:
    """The sentence the worker hears before anything is saved. Always this order."""
    item = catalog.items[pending.item_code]
    return (
        f"{pending.quantity} {item['unit']}, {item['name']}, {pending.party}, "
        f"{pending.type}. Sahi hai?"
    )


def pakka_question(pending: Pending, catalog: Catalog) -> str:
    return f"{pending.quantity} {catalog.items[pending.item_code]['unit']}? Pakka?"


@dataclass
class Turns:
    """What the worker said, in order, and how much of it has been used.

    A yes counts once. The sentence that gave the order must not count as the
    yes to its own read-back, and the "pakka" must not also save the entry.
    """

    said: list[str] = field(default_factory=list)
    used: int = 0

    def heard(self, transcript: str) -> None:
        if transcript.strip():
            self.said.append(transcript.strip())

    def mark_used(self) -> None:
        self.used = len(self.said)

    def fresh(self) -> list[str]:
        return self.said[self.used :]

    def answer(self) -> str:
        """The worker's newest words since the last question, or '' when none arrived."""
        fresh = self.fresh()
        return fresh[-1] if fresh else ""


class FactoryWords:
    """The factory's own names for items, learned once and kept in a file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, str]:
        try:
            words = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}
        return {str(word): str(code) for word, code in words.items()}

    def teach(self, word: str, item_code: str) -> dict[str, str]:
        words = self.load()
        words[" ".join(word.lower().split())] = item_code
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(words, ensure_ascii=False, indent=2), encoding="utf-8")
        return words


def instructions(catalog: Catalog, factory_words: dict[str, str]) -> str:
    """What the model is told at the start of a conversation."""
    items = "\n".join(
        f"- {code}: {item['name']} (unit: {item['unit']})" for code, item in catalog.items.items()
    )
    learned = "\n".join(
        f"- \"{word}\" means {code} ({catalog.items[code]['name']})"
        for word, code in factory_words.items()
        if code in catalog.items
    ) or "- none yet"
    return f"""
You are the voice of a factory's inventory system. A floor worker in a noisy
packaging factory speaks to you with busy hands. You record stock entries.
You are heard, not read: speak short, plain sentences.

LANGUAGE
The worker speaks Hindi or Gujarati, mixed with English trade words. Answer
in the language they used. Sentences a tool gives you are in Hindi; say them
in Gujarati when the worker speaks Gujarati. Say numbers as words.

WHAT YOU RECORD
Three kinds of entry:
- received: stock came in from a supplier ("aaya", "aavyu", "mila").
- issued: material given to a machine ("diya", "issue kiya", "aapyu").
- produced: boxes made on a machine ("bana", "ban gayi", "banyu").

ITEMS
{items}

SUPPLIERS
{", ".join(catalog.suppliers)}

MACHINES
{", ".join(catalog.machines)}

THIS FACTORY'S OWN WORDS
{learned}

HOW A TURN GOES
1. The worker says one sentence. Work out the type, the item, the quantity and
   the supplier or machine.
2. If a part is missing, ask only for that part: "Kitna?", "Kaun sa item?",
   "Kis supplier se?" or "Kaun si machine?". Do not guess it.
3. If a word could be two items, such as "kraft" for K120 and K150, or a word
   is not in the lists above, call ask_item with the word and up to three
   closest item codes, then ask "<word> kaun sa item hai?" and name them.
   When the answer comes: if the word was the factory's own name for the
   item, like "badi patti", call teach_word, then propose_entry. If the word
   was only unclear between two items, like "kraft", do not call teach_word;
   call propose_entry.
4. When you have all four parts, call propose_entry. Then say exactly the
   sentence it returns. Never say an entry is saved at this point.
5. When the worker answers yes, call confirm_entry and say what it returns.
   When the worker corrects something ("nahi, tees reel"), call propose_entry
   again with the corrected values. When the worker only says no, call
   reject_entry at once and say what it returns; do not ask what to correct.
6. "Last entry cancel" or "pichhli entry cancel": call cancel_last and say
   what it returns.
8. When the worker asks how to use this or to be taught ("kaise bolun",
   "sikhao", "samajh nahi aaya"): call start_lesson and say what it returns.
   During a lesson the tools tell you each next sentence; keep calling them
   exactly as in a real entry.
7. Asked how much stock there is: call list_items and say the stock.

RULES THAT OVERRIDE EVERYTHING
- Only confirm_entry saves. Never say "save ho gaya" unless confirm_entry
  returned it in this turn.
- Say only what a tool returned, or one of the short questions above. Do not
  add advice, greetings or explanations.
- If you are not sure of any word because of noise, say "Sunai nahi diya,
  phir se boliye." Never guess a quantity.
- If the worker starts speaking while you speak, stop and listen.
""".strip()
