// The host page (stock, entries, words) and the embed (button and panel).
// The page decides nothing about an entry: it shows what the agent sends and
// sends back taps. Stock is always re-read from the server after a change.

const TOPIC = "talkims";
const TYPE_WORDS = { received: "received from", issued: "issued to", produced: "produced on" };
const $ = (id) => document.getElementById(id);

let room = null;
let voice = { ready: false, missing: [] };
let lastStock = {};
let pendingCode = "";
const GUIDED = "talkims.guided";

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function getJson(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || response.statusText);
  return response.json();
}

function notice(text) {
  $("notice").textContent = text || "";
  $("notice").hidden = !text;
}

function renderStock(items) {
  const body = $("stock");
  body.replaceChildren();
  for (const item of items) {
    const row = el("tr");
    row.dataset.code = item.code;
    row.append(el("td", item.name), el("td", item.code));
    const stock = el("td", String(item.stock), "num");
    stock.append(" ", el("small", item.unit));
    row.append(stock);
    if (item.code in lastStock && lastStock[item.code] !== item.stock) row.classList.add("changed");
    if (item.code === pendingCode) row.classList.add("pending");
    lastStock[item.code] = item.stock;
    body.append(row);
  }
}

function entryLine(entry) {
  return `${entry.quantity} ${entry.unit} · ${entry.item_name} · ${TYPE_WORDS[entry.type]} ${entry.party}`;
}

function renderEntries(entries) {
  const list = $("entries");
  list.replaceChildren();
  if (!entries.length) return list.append(el("li", "No entries yet.", "empty"));
  for (const entry of entries) {
    const row = el("li");
    row.append(el("span", entryLine(entry)), el("time", entry.time));
    list.append(row);
  }
}

function renderWords(words) {
  const list = $("words");
  list.replaceChildren();
  if (!words.length) return list.append(el("li", "None learned yet.", "empty"));
  for (const word of words) {
    const row = el("li");
    row.append(el("span", `“${word.word}”`), el("span", word.item_name));
    list.append(row);
  }
}

async function reload() {
  try {
    const [items, entries, words] = await Promise.all([
      getJson("/api/stock"), getJson("/api/entries"), getJson("/api/words"),
    ]);
    renderStock(items);
    renderEntries(entries);
    renderWords(words);
  } catch (error) {
    notice(`The inventory system is not answering. ${error.message}`);
  }
}

function line(kind, text) {
  $("talk").append(el("li", text, kind));
  while ($("talk").children.length > 6) $("talk").firstChild.remove();
  $("panel").scrollTop = $("panel").scrollHeight;
}

// The row an entry would change is marked in the host page's own table, so
// the worker checks the card against the stock it is about to move.
function markRow(code) {
  pendingCode = code || "";
  for (const row of $("stock").rows) row.classList.toggle("pending", row.dataset.code === pendingCode);
  // Once the sheet has grown to hold the card, or the row is judged against
  // the smaller sheet and left underneath it.
  setTimeout(() => {
    const row = pendingCode && $("stock").querySelector(".pending");
    if (row) row.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, 200);
}

// The lesson is drawn for someone who may not read: dots for how far along,
// one large sign for what to do now. The words are there for a helper.
const SIGNS = { say: "🗣️", yes: "✓", no: "✗", cancel: "↩", done: "✓" };
let lesson = null;

function coach(sign, text, done) {
  const box = $("coach");
  box.replaceChildren();
  box.hidden = !sign;
  box.className = done ? "coach done" : "coach";
  if (!sign) return;
  if (lesson && !done) {
    const dots = el("div", undefined, "dots");
    for (let step = 1; step <= lesson.total; step += 1) {
      dots.append(el("span", undefined, step < lesson.step ? "dot past" : step === lesson.step ? "dot now" : "dot"));
    }
    dots.setAttribute("aria-label", `Step ${lesson.step} of ${lesson.total}`);
    const skip = el("button", "Skip ⏭", "plain");
    skip.type = "button";
    skip.onclick = () => {
      send({ type: "skip" });
      endLesson();
      coach();
      $("status").textContent = "Listening. Speak one entry.";
    };
    const head = el("div", undefined, "coach-head");
    head.append(dots, skip);
    box.append(head);
  }
  const row = el("div", undefined, "coach-row");
  row.append(el("div", SIGNS[sign], `sign ${sign}`), el("div", text, "do"));
  box.append(row);
}

function endLesson() {
  lesson = null;
  localStorage.setItem(GUIDED, "1");
}

function showLesson(message) {
  lesson = message;
  $("status").textContent = "Practice. Nothing will be saved.";
  coach(message.expects === "cancel" ? "cancel" : "say", `“${message.sentence}”`);
}

function send(message) {
  if (!room) return;
  const bytes = new TextEncoder().encode(JSON.stringify(message));
  room.localParticipant.publishData(bytes, { reliable: true, topic: TOPIC });
}

function clearCard() {
  markRow("");
  $("card").hidden = true;
  $("card").replaceChildren();
  $("candidates").hidden = true;
  $("candidates").replaceChildren();
}

function showCard(card) {
  clearCard();
  const box = $("card");
  box.className = card.needs_pakka ? "card pakka" : "card";
  const quantity = el("div", String(card.quantity), "qty");
  quantity.append(" ", el("small", card.unit));
  const yes = el("button", card.needs_pakka ? "✓ Pakka" : "✓ Haan / Yes", "big yes");
  const no = el("button", "✗ Nahi / No", "big");
  yes.type = no.type = "button";
  yes.onclick = () => send({ type: "yes" });
  no.onclick = () => send({ type: "no" });
  const buttons = el("div", undefined, "buttons");
  buttons.append(no, yes);
  if (card.practice) {
    box.append(el("div", "PRACTICE", "tag"));
    // The button to say or press is the one that moves.
    (card.lesson === "no" ? no : yes).classList.add("nudge");
    coach(card.lesson === "no" ? "no" : "yes", card.lesson === "no" ? "“Nahi” boliye" : "“Haan” boliye");
  } else {
    coach();
  }
  markRow(card.item_code);
  box.append(
    quantity,
    el("div", card.item_name, "item"),
    el("div", `${TYPE_WORDS[card.type]} ${card.party}`, "meta"),
    el("div", card.needs_pakka ? "That is a large quantity. Pakka?" : "Sahi hai?", "ask"),
    buttons,
  );
  box.hidden = false;
}

function showCandidates(word, items) {
  clearCard();
  const box = $("candidates");
  box.append(el("p", `“${word}” kaun sa item hai?`));
  for (const item of items) {
    const button = el("button", item.name, "big");
    button.type = "button";
    button.onclick = () => { send({ type: "pick", code: item.code }); clearCard(); };
    box.append(button);
  }
  box.hidden = false;
}

function fromAgent(message) {
  switch (message.type) {
    case "heard": return line("heard", message.text);
    case "said": return line("said", message.text);
    case "card": return showCard(message.card);
    case "candidates": return showCandidates(message.word, message.items);
    case "words": return renderWords(message.words);
    case "cleared": return clearCard();
    case "lesson": return showLesson(message);
    case "practised":
      clearCard();
      endLesson();
      $("status").textContent = "Listening. Speak one entry.";
      return coach("done", "Ab asli entry boliye.", true);
    case "refused": clearCard(); return line("said", `Not saved: ${message.reason}`);
    case "saved":
    case "cancelled": clearCard(); return reload();
  }
}

function openPanel(open) {
  $("panel").hidden = !open;
  document.body.classList.toggle("embed-open", open);
}

function showGuide(show) {
  $("guide").hidden = !show;
  $("help").setAttribute("aria-expanded", String(show));
  // Mid-conversation the guide is a reminder; it starts nothing.
  $("guide-buttons").hidden = $("guide-note").hidden = Boolean(room);
  // Reading the guide is the one time the sheet may take most of a phone.
  document.body.classList.toggle("guide-open", show);
  if (show) openPanel(true);
  else if (!room && !$("status").textContent) openPanel(false);
}

function setTalking(on, status) {
  $("mic").setAttribute("aria-pressed", String(on));
  $("mic-label").textContent = on ? "Stop" : "Bolo";
  $("status").textContent = status || "";
  $("close").hidden = on;
  if (on) showGuide(false);
  openPanel(on || Boolean(status) || !$("guide").hidden);
}

async function stop(status) {
  const leaving = room;
  room = null;
  clearCard();
  lesson = null;
  coach();
  if (leaving) await leaving.disconnect();
  setTalking(false, status);
}

async function start(practice = false) {
  showGuide(false);
  if (!voice.ready) {
    setTalking(false, `Voice is off: key not set (${voice.missing.join(", ")}). Add them to .env and restart.`);
    return;
  }
  if (!window.LivekitClient) {
    setTalking(false, "The voice library did not load. Check the internet connection.");
    return;
  }
  setTalking(true, "Connecting…");
  $("talk").replaceChildren();
  try {
    const { Room, RoomEvent, Track } = window.LivekitClient;
    const grant = await fetch(`/api/token?practice=${practice}`, { method: "POST" }).then((r) => {
      if (!r.ok) throw new Error("no token");
      return r.json();
    });
    room = new Room();
    room.on(RoomEvent.TrackSubscribed, (track) => {
      if (track.kind === Track.Kind.Audio) document.body.append(track.attach());
    });
    room.on(RoomEvent.TrackUnsubscribed, (track) => track.detach().forEach((node) => node.remove()));
    room.on(RoomEvent.DataReceived, (payload, _participant, _kind, topic) => {
      if (topic !== TOPIC) return;
      try { fromAgent(JSON.parse(new TextDecoder().decode(payload))); } catch { /* not ours */ }
    });
    room.on(RoomEvent.Disconnected, () => {
      // The pending entry lives in the agent's room and goes with it.
      if (room) { room = null; clearCard(); setTalking(false, "Connection lost. Tap Bolo: phir se shuru karein."); }
    });
    await room.connect(grant.url, grant.token);
    await room.localParticipant.setMicrophoneEnabled(true);
    setTalking(true, practice ? "Practice. Nothing will be saved." : "Listening. Speak one entry.");
    if (!practice) localStorage.setItem(GUIDED, "1");
  } catch (error) {
    await stop(`Could not start: ${error.message}`);
  }
}

// A first-time worker meets the guide before the microphone.
$("mic").onclick = () => {
  if (room) return stop("");
  // First time, the lesson is spoken. The written guide is what is left
  // when voice is off.
  if (!localStorage.getItem(GUIDED)) return voice.ready ? start(true) : showGuide($("guide").hidden);
  return start();
};
$("help").onclick = () => {
  if (room) return send({ type: "teach" });
  return voice.ready ? start(true) : showGuide($("guide").hidden);
};
$("practice").onclick = () => start(true);
$("skip").onclick = () => { localStorage.setItem(GUIDED, "1"); start(); };
$("close").onclick = () => { $("status").textContent = ""; showGuide(false); openPanel(false); };

// The page is padded by the embed's own size, so it must know that size.
new ResizeObserver(() => {
  const open = document.body.classList.contains("embed-open");
  document.documentElement.style.setProperty("--embed-h", `${open ? $("embed").offsetHeight : 0}px`);
}).observe($("embed"));

async function loadGuide() {
  try {
    const examples = await getJson("/api/guide");
    $("examples").replaceChildren(...examples.map((example) => el("li", example.sentence)));
  } catch { /* the steps still read without examples */ }
}

(async () => {
  try {
    voice = await getJson("/api/voice");
    if (!voice.ready) notice(`Voice is off: key not set (${voice.missing.join(", ")}). The page works; speaking needs the keys in .env.`);
  } catch { /* shown by reload */ }
  await Promise.all([reload(), loadGuide()]);
})();
