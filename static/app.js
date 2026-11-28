"use strict";

const $ = (id) => document.getElementById(id);
const currencies = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
const money = (paise) => currencies.format(paise / 100);
const demoTitles = {
  order: "Start an order", size: "Answer the size question", yes: "Confirm the draft",
  repeat: "Repeat the last order", large: "Check an unusual quantity", payment: "Record a payment",
  price: "Change a price", sales: "Hear weekly sales", restock: "Get a restock list",
  stock: "Receive inventory", job: "Create a garage job card",
};
const customerSamples = ["order", "size", "yes", "repeat", "large"];
const ownerSamples = ["payment", "yes", "sales", "restock", "price", "stock", "job"];
let config, session, recorder, recordingTimeout, busy = false;
let role = "customer";
let token = "";

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    throw new Error(typeof detail === "string" ? detail : "Munim couldn’t complete the request.");
  }
  return response.json();
}

const ownerHeaders = () => token ? { "X-Owner-Token": token } : {};

function speak(text, lang = "en") {
  if (!window.speechSynthesis) return;
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = { hi: "hi-IN", ta: "ta-IN", mr: "mr-IN", en: "en-IN" }[lang] || "en-IN";
  speechSynthesis.speak(utterance);
}

function message(text, fromYou = false) {
  const log = $("messages");
  log.append(node("p", text, fromYou ? "message you" : "message"));
  log.scrollTop = log.scrollHeight;
}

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
    row.forEach((value) => entry.insertCell().textContent = value);
  });
  return result;
}

function receipt(bill) {
  const card = node("section", undefined, "receipt");
  card.append(node("strong", "Bill #" + bill.id + " · " + bill.customer));
  card.append(table(["Item", "Quantity", "Subtotal"], bill.lines.map(
    (line) => [line.name, line.quantity, money(line.subtotal)])));
  card.append(node("p", "Total " + money(bill.total)));
  if (bill.upi && bill.qr) {
    const link = node("a", "Pay with UPI");
    link.href = bill.upi;
    const qr = node("img");
    qr.src = bill.qr;
    qr.alt = "Scan to pay " + money(bill.total);
    card.append(link, qr);
  }
  $("messages").append(card);
  $("messages").scrollTop = $("messages").scrollHeight;
}

function panel(title, content) {
  const section = node("article", undefined, "panel");
  section.append(node("h2", title), content);
  return section;
}

async function dashboard() {
  const { items, customers, orders, jobs, alerts, sales } = await api("/api/owner", { headers: ownerHeaders() });
  const aside = $("dashboard");
  aside.replaceChildren(
    panel("Shop activity", table(["Last 7 days", "Value"], [
      ["Orders", sales.orders], ["Sales", money(sales.current)], ["Previous 7 days", money(sales.previous)],
      ["Top items", sales.top.map((item) => item.name).join(", ") || "—"],
    ])),
    panel("Stock alerts", table(["Item", "Alert", "Suggested restock"], alerts.map(
      (item) => [item.name, item.detail, item.reorder || "—"]))),
    panel("Inventory", table(["Item", "On hand", "Unit price"], items.map(
      (item) => [item.name, item.stock / 1000 + " " + item.unit, money(item.price)]))),
    panel("Customer ledger", table(["Customer", "Orders", "Due"], customers.map(
      (customer) => [customer.name, customer.orders, money(customer.balance)]))),
    panel("Recent orders", table(["Order", "Customer", "Total"], orders.map(
      (order) => ["#" + order.id, order.customer, money(order.total)]))),
    panel("Garage job cards", table(["Vehicle", "Complaint", "Estimate"], jobs.map(
      (job) => [job.vehicle, job.complaint, money(job.estimate)]))),
  );
  aside.hidden = false;
}

function syncControls() {
  document.querySelectorAll("button, #person, #upload").forEach((element) => {
    element.disabled = busy || Boolean(recorder && element.id !== "record");
  });
}

async function run(task, status) {
  if (busy) return;
  busy = true;
  syncControls();
  $("status").textContent = status || "";
  try {
    await task();
    $("status").textContent = "";
  } catch (error) {
    $("status").textContent = error.message;
  } finally {
    busy = false;
    syncControls();
  }
}

function requestId() {
  return crypto.randomUUID();
}

async function send(payload, sampleVoice) {
  if (!session) return;
  await run(async () => {
    const id = requestId();
    if (sampleVoice) speak(sampleVoice, /aata|kilo|Sharma|Haan|hafte|aaye|cheeni/i.test(sampleVoice) ? "hi" : "en");
    const result = payload instanceof Blob
      ? await api("/api/sessions/" + session + "/audio/" + id, { method: "POST", body: payload })
      : await api("/api/sessions/" + session + "/turn", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...payload, request_id: id }),
      });
    if (result.transcript) message(result.transcript, true);
    message(result.reply);
    if ($("speak").checked) speak(result.reply, result.language);
    $("actions").replaceChildren();
    for (const action of result.actions || []) {
      const button = node("button", action.charAt(0).toUpperCase() + action.slice(1));
      button.type = "button";
      button.addEventListener("click", () => send({ action }));
      $("actions").append(button);
    }
    if (result.bill) receipt(result.bill);
    if (role === "owner") await dashboard();
  }, "Processing…");
}

function renderMode() {
  const unlocked = Boolean(session);
  const needsToken = role === "owner" && !config.demo && !unlocked;
  $("customer-tab").setAttribute("aria-pressed", role === "customer");
  $("owner-tab").setAttribute("aria-pressed", role === "owner");
  $("hero-caption").textContent = role === "customer"
    ? "Send a voice note to place an order with your local shop."
    : "Use voice to update stock, record udhaar, and review your shop’s sales.";
  $("mode").textContent = role === "owner" ? "SHOP DESK" : "VOICE COUNTER";
  $("unlock").hidden = !needsToken;
  $("customer-label").hidden = !config.demo;
  $("manual").hidden = !config.demo || !unlocked;
  $("record").hidden = config.demo || !unlocked || !window.MediaRecorder || !navigator.mediaDevices;
  $("upload-label").hidden = config.demo || !unlocked;
  $("sample-panel").hidden = !config.demo;
  $("layout").classList.toggle("live", !config.demo);
  $("dashboard").hidden = role !== "owner" || !unlocked;
  $("samples").replaceChildren();
  for (const key of role === "owner" ? ownerSamples : customerSamples) {
    const text = config.samples[key];
    if (!text) continue;
    const button = node("button", undefined, "sample");
    button.append(node("strong", demoTitles[key]), node("span", "“" + text + "”"));
    button.addEventListener("click", () => send({ sample: key }, text));
    $("samples").append(button);
  }
}

async function start(nextRole = role) {
  await run(async () => {
    role = nextRole;
    session = null;
    $("messages").replaceChildren();
    $("actions").replaceChildren();
    renderMode();
    if (role === "owner" && !config.demo && !token) return;
    const result = await api("/api/sessions", {
      method: "POST", headers: { "Content-Type": "application/json", ...ownerHeaders() },
      body: JSON.stringify({ role, customer: $("person").value }),
    });
    session = result.id;
    renderMode();
    message(role === "owner" ? "What would you like to update or check today?" : "Namaste! What would you like to order?");
    if (role === "owner") await dashboard();
  }, "Opening conversation…");
}

async function record() {
  if (recorder) {
    if (recorder.state === "recording") recorder.stop();
    return;
  }
  let stream;
  try {
    await run(async () => {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      recorder = new MediaRecorder(stream);
      const chunks = [];
      recorder.ondataavailable = (event) => chunks.push(event.data);
      recorder.onstop = () => {
        clearTimeout(recordingTimeout);
        const clip = new Blob(chunks, { type: recorder.mimeType });
        stream.getTracks().forEach((track) => track.stop());
        recorder = null;
        $("record").textContent = "● Record voice note";
        $("record").classList.remove("active");
        syncControls();
        if (clip.size) send(clip);
      };
      recorder.start();
      $("record").textContent = "■ Stop and send";
      $("record").classList.add("active");
      recordingTimeout = setTimeout(() => {
        if (recorder?.state === "recording") recorder.stop();
      }, 58_000);
    }, "Opening microphone…");
  } finally {
    if (recorder?.state !== "recording") {
      stream?.getTracks().forEach((track) => track.stop());
      recorder = null;
      syncControls();
    }
  }
}

async function initialize() {
  config = await api("/api/config");
  $("shop").textContent = config.shop.toUpperCase();
  $("customer-tab").addEventListener("click", () => start("customer"));
  $("owner-tab").addEventListener("click", () => start("owner"));
  $("person").addEventListener("change", () => start());
  $("reset").addEventListener("click", () => start());
  $("record").addEventListener("click", record);
  $("upload").addEventListener("change", () => {
    const file = $("upload").files[0];
    $("upload").value = "";
    if (file) send(file);
  });
  $("manual").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = $("text").value.trim();
    $("text").value = "";
    if (text) send({ text });
  });
  $("unlock").addEventListener("submit", (event) => {
    event.preventDefault();
    token = $("token").value;
    $("token").value = "";
    start("owner");
  });
  await start();
}

initialize().catch((error) => { $("status").textContent = error.message; });
