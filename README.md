# TalkIMS

Stock entries by voice, for factory floor workers who cannot use the inventory software.

A worker taps one button and says it their own way, in Hindi or Gujarati:
"Balaji Kraft se bees reel kraft aaya", or "machine do se paanch sau badi patti ban gayi".
TalkIMS works out the entry, reads it back, and saves it to the inventory system only after a spoken yes.
When it hears a word it does not know, such as "badi patti", it asks once which item that is and remembers the answer for the whole factory.

Built for India Runs on Voice (Scaler × Wispr Flow), theme: Livelihoods and small business.

## Run it

```bash
docker compose up --build
```

Open http://localhost:3000. The page, the stock table and today's entries work with no keys and no `.env` file.

Speaking needs four keys. Copy `.env.example` to `.env`, fill it in, and run the command again:

| Key | From |
|---|---|
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | A LiveKit project (LiveKit Cloud has a free tier) |
| `GOOGLE_API_KEY` | Google AI Studio, for Gemini Live |

Without them the page says "Voice is off: key not set". Use Chrome; the microphone needs `localhost` or HTTPS.

### On a server

Any Linux machine with Docker (`deploy/startup.sh` installs it and adds swap; on GCP pass it as the VM's startup script), ports 80 and 443 open, and the same `.env`. Add `SITE_HOST`, a name that points at the machine (`<ip-with-dashes>.sslip.io` works with no DNS setup), and Caddy fetches the HTTPS certificate itself:

```bash
docker compose -f docker-compose.yml -f deploy/docker-compose.prod.yml up -d --build
```

Use 2 full CPU cores (on GCP, `e2-standard-2`). A shared-core machine cuts off the first words of a call. Stop any other copy that uses the same LiveKit project, or calls can land on it.

## Try it

1. Tap **Bolo** and wait for "Boliye."
2. Say "Balaji Kraft se bees reel kraft aaya." There are two kraft papers, so it asks which one.
3. Say "machine do se paanch sau badi patti ban gayi." It asks what "badi patti" is; say or tap "3-ply box 12 inch". It reads the entry back.
4. Say "haan". It says "Save ho gaya" and the stock of that box goes from 100 to 600.
5. Say the same sentence again. It no longer asks about "badi patti".
6. Say "last entry cancel" to undo the newest entry.

## First time and layout

- **First tap on Bolo starts a spoken lesson**, for a worker who may not read. The agent teaches three things by having the worker do each once: say an entry and answer "haan", stop a wrong entry with "nahi", and undo with "last entry cancel". Nothing in the lesson reaches the inventory, and the first real entry follows in the same conversation.
- **The page draws the lesson, it does not write it**: dots for progress, one large sign for what to do now, and the button to say or press pulses.
- **Help is by voice too**: saying "kaise bolun" or "sikhao", or tapping Seekhein, starts the lesson at any time.
- The agent learns a conversation is a lesson from the room token. Without voice keys the first tap shows a written guide instead.
- **The embed never covers the host page.** On a wide screen it is a column beside the page; on a phone it is a sheet under it, and the page is padded by the sheet's height. The row an entry would change is marked in the host's own stock table.

## How it works

```
 Page (browser)  <-- audio + data messages -->  Voice agent  <-- MCP -->  Inventory system
 talkims/web/static                              talkims/agent             talkims/inventory
```

- **Inventory system** (`talkims/inventory/`): a sample inventory with four items, exposed as an MCP server with six tools: `list_items`, `list_suppliers`, `list_machines`, `list_entries`, `save_entry`, `undo_entry`. It refuses an entry it should not take, for example issuing more paper than is in stock. Any inventory system that offers these tools over MCP can take its place.
- **Voice agent** (`talkims/agent/`): a LiveKit agent that hears and speaks through Gemini Live. `core.py` holds the rules and has no LiveKit in it; `worker.py` carries messages.
- **Page** (`talkims/web/`): a FastAPI app and one page. The microphone button and panel are the embed; the stock table around them stands in for the host inventory system's own screen.

### What keeps an entry from being saved by mistake

- The model can read the inventory's lists and nothing else. Only code calls `save_entry` and `undo_entry`.
- The model proposes an entry; code checks it against the inventory's lists and builds the sentence that is read back.
- A save needs two listeners to agree. The model hears a yes in the audio, and the transcript of the worker's last turn must not say otherwise: a word that takes a yes back refuses it ("haan, lekin quantity galat hai" is not a yes), and so does a long answer with no yes in it, or silence. A tap on Yes counts the same as the spoken word.
- The transcriber is told the languages and this factory's own vocabulary (item names, suppliers, learned words), so a short "haan" or "badi patti" is written down correctly.
- A quantity above the item's usual maximum needs its own "pakka" first.

## Conversation log

Every call is written down as text, one file per call, at `conversations/<date>/<time>-<room>.jsonl` in the data folder (the `data` volume under Docker). Each line is one event: what the worker said (`heard`), what the agent said (`said`), each tool the model called with its arguments and answer (`tool`), the answer to each read-back and whether it counted as a yes (`answer`), taps, and what the inventory saved, refused or cancelled. No audio is kept, and the page says so. To read them on a server:

```bash
docker compose exec agent ls -R /data/conversations
```

## Tests

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest
```

The tests cover the inventory rules, the voice entry rules and the agent's tools against the sample inventory.

The spoken conversation is tested by a caller that joins a room like the page does, speaks Hindi sentences with the Mac's Hindi voice, and checks what the agent shows and saves. It needs the app running with its keys, and macOS:

```bash
docker compose down -v && docker compose up --build -d
.venv/bin/python tests/e2e/speak.py
```

Seven scenarios: an unknown word taught and saved, a learned word then a no, an ambiguous word then a corrected yes, an issue the inventory refuses, a large quantity, cancel, and a tap on Yes.

## Limits

- One conversation at a time, and the sample inventory keeps its data in memory: restarting it resets the stock. Learned factory words are kept.
- Speech recognition is Gemini Live's. It can mishear a number (in testing, "bees" was once heard as 2); the read-back before every save is the guard. In a very noisy shed it will ask to repeat more often.
- `google-genai` is held below 3: the newer versions cannot reach the Gemini Live models with an AI Studio key.
