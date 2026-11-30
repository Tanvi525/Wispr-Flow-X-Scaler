"use strict";

const $ = (id) => document.getElementById(id);
const currencies = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
const money = (paise) => currencies.format(paise / 100);
const demoTitles = {
  order: "Start an order", size: "Answer the size question", yes: "Confirm the draft",
  repeat: "Repeat the last order", large: "Check an unusual quantity", payment: "Record a payment",
  price: "Change a price", sales: "Hear weekly sales", restock: "Get a restock list",
  stock: "Receive inventory", job: "Create a garage job card",
  balance: "Ask a customer’s balance", check: "Check stock of an item",
};
const samples = ["order", "size", "yes", "payment", "balance", "check", "sales", "restock", "price", "stock", "repeat", "job", "large"];
let config, session, contact, recorder, recordingTimeout, busy = false, unlocked = false;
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
  if (bill.customer_phone) card.append(node("p", bill.customer_phone));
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
    panel("Customer ledger", table(["Customer", "Phone", "Orders", "Due"], customers.map(
      (customer) => [customer.name, customer.phone || "—", customer.orders, money(customer.balance)]))),
    panel("Recent orders", table(["Order", "Customer", "Total"], orders.map(
      (order) => ["#" + order.id, order.customer, money(order.total)]))),
    panel("Garage job cards", table(["Vehicle", "Complaint", "Estimate"], jobs.map(
      (job) => [job.vehicle, job.complaint, money(job.estimate)]))),
  );
}

function syncControls() {
  document.querySelectorAll("button, input").forEach((element) => {
    element.disabled = busy || Boolean(recorder && element.id !== "record");
  });
}

async function run(task, status) {
  if (busy) return;
  busy = true;
  syncControls();
  $("status").textContent = status || "";
  $("status").classList.add("progress");
  try {
    await task();
    $("status").textContent = "";
  } catch (error) {
    $("status").classList.remove("progress");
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
    if (sampleVoice) speak(sampleVoice, /aata|kilo|Sharma|Haan|hafte|aaye|cheeni|kitna|bacha/i.test(sampleVoice) ? "hi" : "en");
    const result = payload instanceof Blob
      ? await api("/api/sessions/" + session + "/audio/" + id, { method: "POST", body: payload })
      : await api("/api/sessions/" + session + "/turn", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...payload, request_id: id }),
      });
    if (result.transcript) message(result.transcript, true);
    message(result.reply);
    $("processed").textContent = "Processed by " + result.processed_by;
    const review = $("draft");
    review.replaceChildren();
    review.hidden = !result.draft;
    if (result.draft) {
      const draft = node("div", undefined, "receipt");
      draft.append(node("strong", "Review order · " + money(result.total)),
        table(["Product", "Quantity", "Subtotal"], result.draft.map(
          (line) => [line.name, line.quantity, money(line.subtotal)])));
      review.append(draft);
    }
    if ($("speak").checked) speak(result.reply, result.language);
    $("actions").replaceChildren();
    for (const action of result.actions || []) {
      const label = result.action_labels?.[action] || action.charAt(0).toUpperCase() + action.slice(1);
      const button = node("button", label);
      button.type = "button";
      button.addEventListener("click", () => send({ action }));
      $("actions").append(button);
    }
    if (result.bill) receipt(result.bill);
    await dashboard();
  }, "Processing…");
}

function renderWorkspace() {
  const started = Boolean(session);
  const desktop = config.input_mode === "desktop";
  const hasMic = window.MediaRecorder && navigator.mediaDevices?.getUserMedia;
  $("unlock").hidden = config.demo || unlocked;
  $("workspace").hidden = !unlocked;
  $("reset").hidden = !started;
  $("customer").hidden = Boolean(contact);
  $("tools").hidden = started || config.demo;
  $("contact-card").hidden = !contact;
  $("contact-name").textContent = contact?.name || "";
  $("contact-phone").textContent = contact?.phone || "";
  $("voice").hidden = !started;
  $("conversation-title").textContent = contact ? "Voice order" : "Shop tools";
  $("dictation").hidden = !desktop || !started;
  $("record").hidden = !started || config.demo || !hasMic;
  $("mic-status").hidden = !started || config.demo;
  $("mic-status").textContent = hasMic
    ? "Audio processed by " + config.microphone_provider + "."
    : "Microphone unavailable in this browser. You can upload audio.";
  $("upload-label").hidden = !started || config.demo;
  $("sample-panel").hidden = !config.demo || !started;
}

function renderSamples() {
  $("samples").replaceChildren();
  for (const key of samples) {
    const text = config.samples[key];
    if (!text) continue;
    const button = node("button", undefined, "sample");
    button.append(node("strong", demoTitles[key]), node("span", "“" + text + "”"));
    button.addEventListener("click", () => send({ sample: key }, text));
    $("samples").append(button);
  }
}

function resetOrder() {
  session = null;
  contact = null;
  $("customer").reset();
  $("messages").replaceChildren();
  $("actions").replaceChildren();
  $("draft").replaceChildren();
  $("draft").hidden = true;
  $("processed").textContent = "";
  $("text").value = "";
  $("status").textContent = "";
  renderWorkspace();
  $("customer-name").focus();
}

async function start(details = null) {
  await run(async () => {
    if (!unlocked) return;
    const result = await api("/api/sessions", {
      method: "POST", headers: { "Content-Type": "application/json", ...ownerHeaders() },
      body: JSON.stringify({ role: "owner", customer: null, contact: details }),
    });
    session = result.id;
    contact = result.contact;
    $("messages").replaceChildren();
    $("actions").replaceChildren();
    $("draft").replaceChildren();
    $("draft").hidden = true;
    $("processed").textContent = "";
    renderWorkspace();
    message(contact ? "Say the products and quantities for " + contact.name + "." : "Ask about stock, balances, or sales.");
    await dashboard();
  }, "Opening conversation…");
}

function monitorSpeech(stream, capture) {
  if (!window.AudioContext) return () => {};
  let context;
  try {
    context = new AudioContext();
    const input = context.createMediaStreamSource(stream);
    const analyser = context.createAnalyser();
    input.connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    context.resume().catch(() => {});
    let spoken = false;
    let lastSpeech = 0;
    $("mic-level").hidden = false;
    const timer = setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      const level = Math.sqrt(samples.reduce((sum, value) => sum + value * value, 0) / samples.length);
      $("mic-level").value = Math.min(1, level * 6);
      const now = performance.now();
      if (level > 0.025) {
        spoken = true;
        lastSpeech = now;
      } else if (spoken && now - lastSpeech > 1100 && capture.state === "recording") {
        capture.stop();
      }
    }, 120);
    return () => {
      clearInterval(timer);
      $("mic-level").hidden = true;
      context.close().catch(() => {});
    };
  } catch {
    context?.close().catch(() => {});
    return () => {};
  }
}

async function record() {
  if (recorder) {
    if (recorder.state === "recording") recorder.stop();
    return;
  }
  if (!session) return;
  await run(async () => {
    let stream;
    try {
      window.speechSynthesis?.cancel();
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      const capture = new MediaRecorder(stream);
      const chunks = [];
      let stopMonitor = () => {};
      const finish = () => {
        clearTimeout(recordingTimeout);
        stopMonitor();
        stream.getTracks().forEach((track) => track.stop());
        recorder = null;
        $("record-label").textContent = "Start listening";
        $("record").setAttribute("aria-pressed", "false");
        $("mic-status").textContent = "Audio processed by " + config.microphone_provider + ".";
        syncControls();
      };
      capture.ondataavailable = (event) => chunks.push(event.data);
      capture.onstop = () => {
        if (recorder !== capture) return;
        const clip = new Blob(chunks, { type: capture.mimeType });
        finish();
        if (clip.size) send(clip);
        else $("status").textContent = "No audio was recorded. Try again.";
      };
      capture.onerror = () => {
        if (recorder !== capture) return;
        finish();
        $("status").textContent = "Recording stopped unexpectedly. Try again.";
      };
      capture.start();
      recorder = capture;
      stopMonitor = monitorSpeech(stream, capture);
      $("record-label").textContent = "Stop and send";
      $("record").setAttribute("aria-pressed", "true");
      $("mic-status").textContent = "Listening… Speak, then pause or click Stop and send.";
      recordingTimeout = setTimeout(() => {
        if (capture.state === "recording") capture.stop();
      }, 58_000);
    } catch (error) {
      stream?.getTracks().forEach((track) => track.stop());
      if (error.name === "NotAllowedError") throw new Error("Allow microphone access in your browser, then try again.");
      if (error.name === "NotFoundError") throw new Error("Connect a microphone, then try again.");
      throw error;
    }
  }, "Opening microphone…");
}

async function initialize() {
  config = await api("/api/config");
  $("shop").textContent = config.shop;
  $("engine").textContent = config.demo ? "Demo mode" : "Vertex AI · " + config.gemini_model;
  renderSamples();
  $("reset").addEventListener("click", resetOrder);
  $("customer").addEventListener("submit", (event) => {
    event.preventDefault();
    start({ name: $("customer-name").value.trim(), phone: $("customer-phone").value.trim() });
  });
  $("tools").addEventListener("click", () => start());
  $("record").addEventListener("click", record);
  $("upload").addEventListener("change", () => {
    const file = $("upload").files[0];
    $("upload").value = "";
    if (file) send(file);
  });
  $("dictation").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || recorder) return;
    const text = $("text").value.trim();
    if (!text) return;
    await send({ text });
    if (!$("status").textContent && $("text").value.trim() === text) $("text").value = "";
    $("text").focus();
  });
  async function unlock() {
    await run(async () => {
      await dashboard();
      unlocked = true;
      renderWorkspace();
      $("customer-name").focus();
    }, "Opening shop…");
  }
  $("unlock").addEventListener("submit", (event) => {
    event.preventDefault();
    token = $("token").value;
    $("token").value = "";
    unlock();
  });
  renderWorkspace();
  if (config.demo) await unlock();
}

initialize().catch((error) => { $("status").textContent = error.message; });
