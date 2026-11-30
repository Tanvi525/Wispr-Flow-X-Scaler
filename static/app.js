"use strict";

const $ = (id) => document.getElementById(id);
const currencies = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
const money = (paise) => currencies.format(paise / 100);
const quantity = (thousandths, unit) => thousandths / 1000 + " " + unit;
const count = (number, word) => `${number} ${word}${number === 1 ? "" : "s"}`;

const PHRASES = {
  orders: ["Bhaiya 2 kilo aata aur ghee bhej do", "1 kilo", "Add 2 packet Oreo", "Ghee hata do",
    "Haan confirm karo", "Udhaar me likh do", "Same as last time", "200 kilo cheeni"],
  shop: ["Sharma ji ka 500 jama kar do", "Sharma ji ka baaki kitna hai", "Maggi ka stock kitna hai",
    "20 packet Maggi aaye", "Aata ka rate 45 ho gaya", "Is hafte kya sabse zyada bika?",
    "Show the restock list", "Job MH12AB1234 brake noise estimate 1200"],
};
const TOUR = [
  ["orders", "Bhaiya 2 kilo aata aur ghee bhej do"], ["orders", "1 kilo"], ["orders", "Haan confirm karo"],
  ["shop", "Sharma ji ka 500 jama kar do"], ["shop", "Haan"], ["shop", "Is hafte kya sabse zyada bika?"],
];
// Each view belongs to one of the two books: taking orders, or running the shop.
const VIEWS = { orders: "orders", shop: "shop", stock: "shop", udhaar: "shop", sales: "shop", jobs: "shop" };
const COVERS = { orders: "#c9503f", shop: "#24706d" };
const ORDER_STAGES = new Set(["order", "clarify", "large"]);

const desks = {};
let config;
let data;
let view;
// The view being turned to. A tab click reports twice, so repeats share one transition.
let heading = { name: null, done: Promise.resolve() };
let token = "";
let busy = false;
let touring = false;
let spokenReply = Promise.resolve();
const preferences = { "auto-send": true, speak: true };

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function button(label, className, onClick) {
  const element = node("button", label, className);
  element.type = "button";
  element.addEventListener("click", onClick);
  return element;
}

function link(label, href, className) {
  const element = node("a", label, className);
  element.href = href;
  element.target = "_blank";
  element.rel = "noopener noreferrer";
  return element;
}

async function api(path, options = {}) {
  const headers = { ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(token ? { "X-Owner-Token": token } : {}) };
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    const error = new Error(typeof detail === "string" ? detail : "Munim couldn’t complete the request.");
    error.status = response.status;
    throw error;
  }
  return response.json();
}

const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body) });
const pause = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

// crypto.randomUUID only exists on HTTPS and localhost.
function requestId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return "10000000-1000-4000-8000-100000000000".replace(/[018]/g, (digit) =>
    (Number(digit) ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (Number(digit) / 4)))).toString(16));
}

let toastTimer;
function toast(text, isError = false) {
  clearTimeout(toastTimer);
  $("status").textContent = text;
  $("status").classList.toggle("error", isError);
  if (text) toastTimer = setTimeout(() => { $("status").textContent = ""; }, isError ? 7000 : 3200);
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied.");
  } catch {
    toast("Copying isn’t available in this browser.", true);
  }
}

const whatsapp = (text, phone = "") =>
  "https://wa.me/" + phone.replace(/\D/g, "") + "?text=" + encodeURIComponent(text);

const personFor = (id) => data?.customers.find((entry) => entry.id === id);

/* Moving between views */

function showView() {
  const wanted = location.hash.slice(1);
  const next = VIEWS[wanted] ? wanted : "orders";
  if (next === heading.name) return heading.done;
  const section = VIEWS[next];
  const from = heading.name && VIEWS[heading.name];
  const apply = () => {
    view = next;
    for (const name of Object.keys(VIEWS)) $("view-" + name).hidden = name !== next;
    document.body.dataset.section = section;
    document.querySelector("meta[name=theme-color]").content = COVERS[section];
    $("shop-tabs").hidden = section !== "shop";
    document.querySelectorAll("#sections a, #shop-tabs a").forEach((tab) => {
      const current = tab.dataset.view ? tab.dataset.view === next : tab.dataset.section === section;
      if (current) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    });
    scrollTo(0, 0);
    if (desks[next]) scrollLog(desks[next]);
  };
  if (!from || !document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) {
    apply();
    heading = { name: next, done: Promise.resolve() };
    return heading.done;
  }
  // Changing books turns the page sideways; moving within a book only settles into place.
  document.documentElement.dataset.move = from === section ? "settle" : section === "shop" ? "forward" : "back";
  const transition = document.startViewTransition(apply);
  // Skipping an animation, say by tapping quickly, is harmless: the view still changes.
  transition.ready.catch(() => {});
  heading = { name: next, done: transition.updateCallbackDone };
  return heading.done;
}

function go(name) {
  if (location.hash !== "#" + name) history.pushState(null, "", "#" + name);
  return showView();
}

/* Conversation */

function speak(text, language = "en") {
  if (!preferences.speak || !window.speechSynthesis) return Promise.resolve();
  speechSynthesis.cancel();
  return new Promise((resolve) => {
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = { hi: "hi-IN", ta: "ta-IN", mr: "mr-IN", en: "en-IN" }[language] || "en-IN";
    utterance.onend = utterance.onerror = resolve;
    speechSynthesis.speak(utterance);
    setTimeout(resolve, 9000);
  });
}

/** Show the latest reply from its first line, so a tall bill is read from the top. */
function scrollLog(desk) {
  if (desk.log.querySelector(".welcome:only-child")) {
    desk.log.scrollTop = 0;
    return;
  }
  const replies = desk.log.querySelectorAll(".message.munim");
  const slip = desk.log.lastElementChild?.matches(".draft, .bill");
  desk.log.scrollTop = slip ? replies[replies.length - 1].offsetTop - 10 : desk.log.scrollHeight;
}

function bubble(desk, text, kind = "munim", note) {
  const element = node("div", undefined, "message " + kind);
  element.append(node("p", text));
  if (note) element.append(node("small", note));
  desk.log.append(element);
  scrollLog(desk);
  return element;
}

function welcome(desk) {
  const element = node("div", undefined, "message munim welcome");
  const person = personFor(desk.customer);
  const [shout, line] = desk.name === "shop"
    ? ["हिसाब", "Say what changed in the shop, or ask the book a question."]
    : ["बोलिए", person ? `Billing ${person.name}. Say the order, or “same as last time”.`
      : "Say the order. Munim writes the slip and waits for your yes."];
  const heading = node("span", shout, "speak-up");
  heading.lang = "hi";
  const picture = node("img");
  picture.src = desk.name === "shop" ? "/assets/art/scale.svg" : "/assets/art/cart.svg";
  picture.alt = "";
  element.append(picture, heading, node("p", line));
  desk.log.replaceChildren(element);
}

/** Offer the few phrases that make sense right now. */
function suggest(desk, result) {
  let phrases = [];
  if (result?.draft) {
    phrases = ["Haan confirm karo", "Add 2 packet Oreo", result.draft[0].name + " hata do"];
    if (result.actions.includes("udhaar")) phrases.push("Udhaar me likh do");
  } else if (!result?.actions?.length) {
    phrases = desk.name === "shop" ? PHRASES.shop.slice(0, 4)
      : [...(personFor(desk.customer) ? ["Same as last time"] : []),
        "Bhaiya 2 kilo aata aur ghee bhej do", "2 packet Maggi aur 1 bread"];
  }
  desk.suggest.replaceChildren(...phrases.map((text) => button(text, "", () => send(desk, { text }))));
}

function lineList(lines, onRemove) {
  const list = node("ul", undefined, "lines");
  for (const line of lines) {
    const row = node("li");
    row.append(node("span", line.name, "name"), node("span", line.quantity, "qty"),
      node("span", money(line.subtotal), "amount"));
    if (onRemove) {
      const remove = button("×", "remove", () => onRemove(line));
      remove.setAttribute("aria-label", "Remove " + line.name);
      row.append(remove);
    }
    list.append(row);
  }
  return list;
}

function totalRow(paise) {
  const total = node("div", undefined, "total");
  total.append(node("span", "Total"), node("strong", money(paise)));
  return total;
}

function actionButton(desk, action, label) {
  const kind = action === "confirm" ? "primary" : action === "udhaar" ? "credit" : "quiet";
  return button(label, kind, () => send(desk, { action }, label));
}

function draftCard(desk, result) {
  const card = node("section", undefined, "draft");
  card.setAttribute("aria-label", "Order waiting for confirmation");
  const slip = node("div", undefined, "slip");
  const head = node("div", undefined, "slip-head");
  head.append(node("strong", "Order slip for " + (personFor(desk.customer)?.name || "walk-in customer")),
    node("span", "Kaccha: not saved yet", "tag waiting"));
  const actions = node("div", undefined, "row");
  actions.append(actionButton(desk, "confirm", "Confirm order"));
  if (result.actions.includes("udhaar")) actions.append(actionButton(desk, "udhaar", "Put on udhaar"));
  actions.append(actionButton(desk, "cancel", "Cancel"));
  slip.append(head, lineList(result.draft,
    (line) => send(desk, { action: "remove:" + line.item }, "Remove " + line.name)),
  totalRow(result.total), actions);
  card.append(slip);
  return card;
}

function billText(bill) {
  return [config.shop, "Bill " + bill.id + " for " + bill.customer,
    ...bill.lines.map((line) => `${line.quantity} ${line.name}: ${money(line.subtotal)}`),
    "Total " + money(bill.total) + (bill.credit ? " (on udhaar)" : ""),
    ...(bill.upi ? ["Pay: " + bill.upi] : [])].join("\n");
}

function billCard(desk, bill) {
  const card = node("section", undefined, "bill");
  const slip = node("div", undefined, "slip");
  const head = node("div", undefined, "slip-head");
  head.append(node("strong", "Bill " + bill.id), node("span", bill.customer));
  if (bill.customer_phone) head.append(node("small", bill.customer_phone));
  const stamp = node("div", undefined, "tag stamp" + (bill.credit ? " credit-stamp" : ""));
  const hindi = node("b", bill.credit ? "उधार" : "पक्का");
  hindi.lang = "hi";
  stamp.append(hindi, node("span", bill.credit ? "On udhaar" : "Confirmed"));
  slip.append(head, stamp, lineList(bill.lines), totalRow(bill.total));
  if (bill.qr) {
    const pay = node("div", undefined, "pay");
    const code = node("img");
    code.src = bill.qr;
    code.alt = bill.sample_qr ? "Sample QR code" : "UPI QR code for " + money(bill.total);
    const info = node("div");
    if (bill.sample_qr) {
      info.append(node("strong", "Sample QR"), node("small", "Demo only. Scanning it cannot move money."));
    } else {
      info.append(node("strong", "Scan to pay"));
      const open = node("a", "Open UPI app");
      open.href = bill.upi;
      info.append(open);
    }
    pay.append(code, info);
    slip.append(pay);
  }
  const share = node("div", undefined, "row");
  share.append(link("Send on WhatsApp", whatsapp(billText(bill), bill.customer_phone || ""), "button quiet"),
    button("Copy bill", "quiet", () => copy(billText(bill))));
  slip.append(share);
  card.append(slip);
  return card;
}

function showResult(desk, result) {
  desk.log.querySelectorAll(".draft").forEach((element) => element.remove());
  desk.actions.replaceChildren();
  bubble(desk, result.reply, "munim", result.processed_by === "Gemini" ? "Understood by Gemini" : "");
  if (result.bill) desk.log.append(billCard(desk, result.bill));
  if (result.draft) {
    desk.log.append(draftCard(desk, result));
  } else {
    for (const action of result.actions || []) {
      const label = result.action_labels?.[action] || action.charAt(0).toUpperCase() + action.slice(1);
      const element = actionButton(desk, action, label);
      if (action === "confirm" || action === "cancel") element.classList.add("decide");
      desk.actions.append(element);
    }
  }
  suggest(desk, result);
  scrollLog(desk);
}

function setBusy(value) {
  busy = value;
  document.body.classList.toggle("busy", value);
  // Message boxes stay enabled so a dictation is never lost while Munim is thinking.
  document.querySelectorAll("#app button, #reset-demo, #customer").forEach((element) => {
    element.disabled = value;
  });
}

/** The other desk, if this reply started work that belongs there. */
function homeFor(desk, stage) {
  if (desk.name === "orders" && stage === "owner") return desks.shop;
  if (desk.name === "shop" && ORDER_STAGES.has(stage)) return desks.orders;
  return null;
}

async function send(desk, payload, label) {
  if (!desk.session || busy) return null;
  setBusy(true);
  const said = bubble(desk, label || payload.text, "you");
  const thinking = bubble(desk, "Writing it down…", "munim thinking");
  const turn = (body) => post("/api/sessions/" + desk.session + "/turn", { ...body, request_id: requestId() });
  let result = null;
  let home = null;
  try {
    result = await turn(payload);
    home = payload.text ? homeFor(desk, result.stage) : null;
    if (home) await turn({ action: "cancel" });
    thinking.remove();
    if (home) {
      bubble(desk, home.name === "shop" ? "That’s shop work, so I took it to the Shop desk."
        : "That’s an order, so I took it to the Orders counter.");
    } else {
      showResult(desk, result);
    }
    await refresh();
  } catch (error) {
    thinking.remove();
    if (error.status === 404 && /new conversation/i.test(error.message)) {
      setBusy(false);
      await startDesk(desk, desk.customer);
      toast("The conversation expired, so Munim started a new one. Please say that again.", true);
    } else if (!result) {
      said.classList.add("failed");
      bubble(desk, error.message, "munim error");
    } else {
      toast(error.message, true);
    }
  } finally {
    setBusy(false);
  }
  if (home) {
    await pause(500);
    await go(home.name);
    return send(home, payload, label);
  }
  if (result) spokenReply = speak(result.reply, result.language);
  return result;
}

async function startDesk(desk, choice = "walkin", contact = null) {
  setBusy(true);
  try {
    const result = await post("/api/sessions",
      { role: "owner", customer: contact ? null : choice, contact });
    desk.session = result.id;
    desk.customer = result.customer;
    desk.actions.replaceChildren();
    await refresh();
    welcome(desk);
    suggest(desk);
    return true;
  } catch (error) {
    toast(error.message, true);
    return false;
  } finally {
    setBusy(false);
  }
}

/* Dictation: Wispr Flow types into the focused box, so Munim only has to notice and send. */

function readyHint(desk) {
  desk.composer.classList.remove("sending");
  if (matchMedia("(pointer: coarse)").matches) {
    desk.hint.textContent = "Tap the box, then speak with the Wispr Flow keyboard.";
    return;
  }
  const keys = /Mac/.test(navigator.platform) ? ["Fn"] : ["Ctrl", "Win"];
  desk.hint.replaceChildren(document.activeElement === desk.input ? "Ready. Hold " : "Click the box, then hold ",
    ...keys.flatMap((key, index) => [index ? " + " : "", node("kbd", key)]), " and speak.");
}

function prefill(desk, text) {
  desk.input.value = text;
  desk.typed = text.length;
  desk.input.focus();
}

async function submitText(desk) {
  clearTimeout(desk.timer);
  const text = desk.input.value.trim();
  if (!text) return;
  if (busy) {
    desk.timer = setTimeout(() => submitText(desk), 500);
    return;
  }
  desk.input.value = "";
  desk.typed = 0;
  readyHint(desk);
  const result = await send(desk, { text });
  if (!result && !desk.input.value) desk.input.value = text;
}

function onDictation(desk, event) {
  clearTimeout(desk.timer);
  readyHint(desk);
  const added = desk.input.value.length - desk.typed;
  desk.typed = desk.input.value.length;
  // Dictation arrives in one piece; typing arrives a character or a word at a time.
  const dictated = event.inputType === "insertFromPaste" || added >= 12;
  if (dictated && preferences["auto-send"] && desk.input.value.trim()) {
    desk.hint.textContent = "Sending… press any key to stop and edit.";
    // Restart the thread so every dictation gets the full countdown.
    void desk.composer.offsetWidth;
    desk.composer.classList.add("sending");
    desk.timer = setTimeout(() => submitText(desk), 1300);
  }
}

function setPreference(name, value) {
  preferences[name] = value;
  document.querySelectorAll("." + name).forEach((box) => { box.checked = value; });
  try {
    localStorage.setItem("munim-" + name, value ? "1" : "0");
  } catch { /* Preferences are optional. */ }
  if (name === "speak" && !value) window.speechSynthesis?.cancel();
}

function createDesk(name) {
  const root = $("desk-" + name);
  root.append($("desk-template").content.cloneNode(true));
  const part = (selector) => root.querySelector(selector);
  const desk = {
    name, log: part(".messages"), actions: part(".actions"), suggest: part(".suggest"),
    input: part(".text"), hint: part(".hint"), mic: part(".mic"),
    composer: part(".composer"), session: null, customer: "walkin", timer: undefined, typed: 0,
  };
  desk.input.id = "text-" + name;
  desk.hint.htmlFor = desk.input.id;
  desk.composer.addEventListener("submit", (event) => {
    event.preventDefault();
    submitText(desk);
  });
  desk.input.addEventListener("input", (event) => onDictation(desk, event));
  desk.input.addEventListener("keydown", (event) => {
    if (event.key === "Escape") prefill(desk, "");
    if (!["Enter", "Control", "Meta", "Shift", "Alt"].includes(event.key)) {
      clearTimeout(desk.timer);
      readyHint(desk);
    }
  });
  desk.input.addEventListener("focus", () => { desk.mic.classList.add("ready"); readyHint(desk); });
  desk.input.addEventListener("blur", () => { desk.mic.classList.remove("ready"); readyHint(desk); });
  desk.mic.addEventListener("click", () => {
    window.speechSynthesis?.cancel();
    desk.input.focus();
  });
  for (const preference of Object.keys(preferences)) {
    part("." + preference).addEventListener("change", (event) => setPreference(preference, event.target.checked));
  }
  readyHint(desk);
  return desk;
}

/* Shop views */

function table(headers, rows) {
  const result = node("table");
  const heading = result.createTHead().insertRow();
  headers.forEach((label) => {
    const cell = node("th", label);
    cell.scope = "col";
    heading.append(cell);
  });
  const body = result.createTBody();
  rows.forEach((row) => {
    const entry = body.insertRow();
    row.forEach((value) => entry.insertCell().append(value));
  });
  return result;
}

function tile(label, value, note, href) {
  const element = node(href ? "a" : "div", undefined, "tile");
  if (href) element.href = href;
  element.append(node("span", label), node("strong", String(value)));
  if (note) element.append(node("small", note));
  return element;
}

function renderLatestBills() {
  $("orders").replaceChildren(...data.orders.slice(0, 5).map((order) => {
    const row = node("li");
    row.append(node("span", order.customer), node("small", "Bill " + order.id), node("strong", money(order.total)));
    return row;
  }));
}

function renderGlance() {
  const due = data.customers.reduce((sum, person) => sum + Math.max(0, person.balance), 0);
  $("glance").replaceChildren(
    tile("Sales, 7 days", money(data.sales.current), count(data.sales.orders, "order"), "#sales"),
    tile("Udhaar due", money(due), "", "#udhaar"),
    tile("Stock alerts", data.alerts.length, "", "#stock"),
  );
  $("alert-count").hidden = !data.alerts.length;
  $("alert-count").textContent = data.alerts.length;
}

function renderStock() {
  const low = data.alerts.filter((alert) => alert.kind === "Low stock");
  const expiring = data.alerts.filter((alert) => alert.kind === "Expiry");
  const slip = node("div", undefined, "slip");
  const head = node("div", undefined, "slip-head");
  head.append(node("strong", "Needs attention"));
  slip.append(head);
  if (!data.alerts.length) slip.append(node("p", "Everything is stocked and fresh.", "empty"));
  const list = node("ul", undefined, "lines alerts");
  for (const alert of data.alerts) {
    const row = node("li");
    row.append(node("span", alert.name, "name"),
      node("span", alert.reorder ? "order " + alert.reorder : alert.detail,
        "tag " + (alert.kind === "Expiry" ? "waiting" : "low")));
    list.append(row);
  }
  slip.append(list);
  if (low.length) {
    const message = ["Namaste, please send for " + config.shop + ":",
      ...low.map((alert) => `${alert.name}: ${alert.reorder}`)].join("\n");
    const row = node("div", undefined, "row");
    row.append(link("Send to supplier on WhatsApp", whatsapp(message), "button primary"),
      button("Copy restock list", "quiet", () => copy(message)));
    slip.append(row);
  }
  const card = node("div", undefined, "restock-slip");
  card.append(slip);
  $("restock").replaceChildren(card);

  const wanted = $("search").value.trim().toLowerCase();
  const rows = data.items.filter((item) => item.name.toLowerCase().includes(wanted)).map((item) => {
    const isLow = low.some((alert) => alert.item === item.id);
    const isOld = expiring.some((alert) => alert.item === item.id);
    // The gauge is full at three times the shop's minimum.
    const level = node("div", undefined, "level" + (isLow ? " low" : ""));
    const gauge = node("span", undefined, "gauge");
    const fill = node("i");
    fill.style.width = Math.min(100, item.stock / Math.max(1, item.floor * 3) * 100) + "%";
    gauge.append(fill);
    level.append(node("span", quantity(item.stock, item.unit)), gauge);
    return [item.name, level, money(item.price) + " / " + item.unit,
      node("span", isLow ? "Low" : isOld ? "Expiring" : "OK", "tag " + (isLow ? "low" : isOld ? "waiting" : "done"))];
  });
  $("inventory").replaceChildren(rows.length
    ? table(["Product", "In stock", "Price", "Status"], rows) : node("p", "No product matches.", "empty"));
}

function reminder(person) {
  const due = money(person.balance);
  return $("reminder-language").value === "hi"
    ? `Namaste ${person.name}, ${config.shop} par aapka ${due} udhaar baaki hai. Suvidha ho to jama kar dijiye. Dhanyavaad.`
    : `Hello ${person.name}, a gentle reminder that ${due} is due at ${config.shop}. Please pay when convenient. Thank you.`;
}

async function billFor(id) {
  await go("orders");
  await startDesk(desks.orders, id);
  desks.orders.input.focus();
}

function renderUdhaar() {
  const people = [...data.customers].sort((a, b) => b.balance - a.balance);
  const owing = people.filter((person) => person.balance > 0);
  $("dues").replaceChildren(
    tile("Total due", money(owing.reduce((sum, person) => sum + person.balance, 0))),
    tile("Customers owing", owing.length),
  );
  $("ledger").replaceChildren(...people.map((person) => {
    const entry = node("article", undefined, "person");
    const who = node("div");
    who.append(node("h2", person.name), node("small", count(person.orders, "order")));
    if (person.phone) who.append(node("small", person.phone));
    const row = node("div", undefined, "row");
    row.append(button("New order", "quiet", () => billFor(person.id)));
    if (person.balance > 0) {
      row.append(
        button("Record payment", "quiet", async () => {
          await go("shop");
          prefill(desks.shop, person.name + " ka ");
          toast("Finish the sentence, for example “500 jama kar do”.");
        }),
        link("WhatsApp reminder", whatsapp(reminder(person), person.phone || ""), "button primary"),
        button("Copy reminder", "quiet", () => copy(reminder(person))),
      );
    }
    entry.append(who, node("strong", money(person.balance), person.balance > 0 ? "due" : "clear"), row);
    return entry;
  }));
}

function renderSales() {
  const { current, previous, orders, days, top } = data.sales;
  const change = previous ? Math.round((current - previous) / previous * 100) : null;
  $("sales-tiles").replaceChildren(
    tile("Last 7 days", money(current),
      change === null ? "" : `${change >= 0 ? "Up" : "Down"} ${Math.abs(change)}% on the week before`),
    tile("Orders", orders),
    tile("Week before", money(previous)),
  );
  const peak = Math.max(1, ...days.map((day) => day.total));
  $("chart").replaceChildren(...days.map((day, index) => {
    const column = node("div", undefined, "column");
    const bar = node("span", undefined, "bar");
    bar.style.height = Math.max(2, day.total / peak * 100) + "%";
    bar.style.animationDelay = index * 45 + "ms";
    const track = node("div", undefined, "track");
    track.append(bar);
    const date = new Date(day.day + "T12:00:00");
    column.title = `${day.day}: ${money(day.total)}`;
    column.append(node("small", day.total ? "₹" + Math.round(day.total / 100) : "0"), track,
      node("small", date.toLocaleDateString("en-IN", { weekday: "short" })));
    return column;
  }));
  $("top-items").replaceChildren(...top.map((item) => {
    const row = node("li");
    row.append(node("strong", item.name), node("span", `${count(item.orders, "order")}, ${money(item.revenue)}`));
    return row;
  }));
}

function renderJobs() {
  if (!data.jobs.length) {
    $("jobs").replaceChildren(node("p",
      "No job cards yet. At the Shop desk, say “Job MH12AB1234 brake noise estimate 1200”.", "page empty"));
    return;
  }
  $("jobs").replaceChildren(...data.jobs.map((job) => {
    const card = node("article", undefined, "page job");
    card.append(node("h2", job.vehicle, "plate"), node("p", job.complaint),
      totalRow(job.estimate), node("small", "Job " + job.id + " estimate"));
    return card;
  }));
}

function renderCustomers() {
  const options = [{ id: "walkin", name: "Walk-in customer" }, ...data.customers].map((person) => {
    const option = node("option", person.name);
    option.value = person.id;
    return option;
  });
  $("customer").replaceChildren(...options);
  $("customer").value = desks.orders.customer;
}

async function refresh() {
  data = await api("/api/owner");
  renderCustomers();
  renderLatestBills();
  renderGlance();
  renderStock();
  renderUdhaar();
  renderSales();
  renderJobs();
}

/* Demo */

async function restartDesks() {
  await startDesk(desks.orders);
  await startDesk(desks.shop);
}

async function tour() {
  if (touring) {
    touring = false;
    return;
  }
  touring = true;
  $("tour").textContent = "Stop demo";
  try {
    await post("/api/demo/reset", {});
    await go("orders");
    await startDesk(desks.shop);
    if (!await startDesk(desks.orders, "sharma")) return;
    for (const [name, text] of TOUR) {
      await go(name);
      await pause(1300);
      if (!touring) break;
      if (!await send(desks[name], { text })) break;
      await spokenReply;
    }
  } catch (error) {
    toast(error.message, true);
  } finally {
    touring = false;
    $("tour").textContent = "Play demo";
  }
}

async function openShop() {
  $("unlock").hidden = true;
  await refresh();
  $("app").hidden = false;
  $("sections").hidden = false;
  $("reset-demo").hidden = !config.demo;
  $("tour").hidden = !config.demo;
  await showView();
  await restartDesks();
}

function bind() {
  window.addEventListener("hashchange", showView);
  window.addEventListener("popstate", showView);
  // Pressing the Flow shortcut on a desk moves the cursor to its message box.
  window.addEventListener("keydown", (event) => {
    const desk = desks[view];
    if (!["Control", "Meta"].includes(event.key) || !desk || $("app").hidden) return;
    window.speechSynthesis?.cancel();
    if (!document.activeElement?.matches("input, select, textarea") && !String(getSelection())) desk.input.focus();
  });
  $("customer").addEventListener("change", () => startDesk(desks.orders, $("customer").value));
  $("new-order").addEventListener("click", () => startDesk(desks.orders, desks.orders.customer));
  $("add-customer").addEventListener("click", () => {
    $("customer-form").hidden = false;
    $("customer-name").focus();
  });
  $("close-customer").addEventListener("click", () => { $("customer-form").hidden = true; });
  $("customer-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const contact = { name: $("customer-name").value.trim(), phone: $("customer-phone").value.trim() };
    if (await startDesk(desks.orders, null, contact)) {
      $("customer-form").reset();
      $("customer-form").hidden = true;
      desks.orders.input.focus();
    }
  });
  $("search").addEventListener("input", renderStock);
  $("reminder-language").addEventListener("change", renderUdhaar);
  $("new-job").addEventListener("click", async () => {
    await go("shop");
    prefill(desks.shop, "Job ");
    toast("Say the vehicle number, complaint, then “estimate” and the amount.");
  });
  $("reset-demo").addEventListener("click", async () => {
    try {
      touring = false;
      await post("/api/demo/reset", {});
      await restartDesks();
      toast("Demo data is fresh again.");
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("tour").addEventListener("click", tour);
  for (const name of ["orders", "shop"]) {
    $("chips-" + name).replaceChildren(...PHRASES[name].map((text) =>
      button(text, "", () => send(desks[name], { text }))));
  }
  $("unlock").addEventListener("submit", async (event) => {
    event.preventDefault();
    token = $("token").value;
    $("token").value = "";
    try {
      await openShop();
    } catch (error) {
      token = "";
      $("unlock").hidden = false;
      toast(error.message, true);
    }
  });
}

async function initialize() {
  config = await api("/api/config");
  $("shop-name").textContent = config.shop;
  $("engine").textContent = config.demo ? "Demo mode" : "Gemini live";
  $("engine").title = config.demo ? "Fictional data. No cloud calls." : config.gemini_model;
  desks.orders = createDesk("orders");
  desks.shop = createDesk("shop");
  document.querySelectorAll(".brain").forEach((label) => {
    label.textContent = config.demo ? "Demo rules" : "Gemini live";
  });
  for (const name of Object.keys(preferences)) {
    let saved = null;
    try {
      saved = localStorage.getItem("munim-" + name);
    } catch { /* Preferences are optional. */ }
    if (saved !== null) setPreference(name, saved === "1");
  }
  bind();
  if (config.demo) await openShop();
  else $("unlock").hidden = false;
}

initialize().catch((error) => toast(error.message, true));
