"use strict";

const $ = (id) => document.getElementById(id);
const role = document.body.dataset.role || "owner";
const currencies = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
const money = (paise) => currencies.format(paise / 100);
const languageNames = { en: "English", hi: "Hindi", ta: "Tamil", mr: "Marathi" };
const demoTitles = {
  order: "Start an order", size: "Answer the size question", yes: "Confirm the draft",
  repeat: "Repeat the last order", large: "Check an unusual quantity", payment: "Record a payment",
  price: "Change a price", sales: "Hear weekly sales", restock: "Get a restock list",
  stock: "Receive inventory", job: "Create a garage job card",
  balance: "Ask a customer’s balance", check: "Check stock of an item",
  remind: "Send a payment reminder", tamil: "Order in Tamil",
};
const samples = role === "customer"
  ? ["order", "size", "yes", "tamil", "repeat"]
  : ["order", "size", "yes", "payment", "balance", "remind", "check", "sales", "restock", "price", "stock", "repeat", "job", "large"];
let config, session, contact, recorder, recordingTimeout, busy = false, unlocked = role === "customer";
let token = "";
let seenRequests = new Set();
const settled = new Set();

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

function scrollLog() {
  $("messages").scrollTop = $("messages").scrollHeight;
}

function message(text, fromYou = false) {
  $("messages").append(node("p", text, fromYou ? "message you" : "message"));
  scrollLog();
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
    row.forEach((value) => {
      const cell = entry.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value;
    });
  });
  return result;
}

function receipt(bill) {
  const card = node("section", undefined, "receipt");
  card.append(node("strong", "Bill #" + bill.id + " · " + bill.customer));
  if (bill.customer_phone) card.append(node("p", bill.customer_phone));
  card.append(table(["Item", "Quantity", "Subtotal"], bill.lines.map(
    (line) => [line.name, line.quantity, money(line.subtotal)])));
  card.append(node("p", "Total " + money(bill.total), "total"));
  if (bill.paid) card.append(node("p", "Paid ✓", "paid"));
  else if (bill.upi && bill.qr) {
    const link = node("a", "Pay with UPI");
    link.href = bill.upi;
    const qr = node("img");
    qr.src = bill.qr;
    qr.alt = "Scan to pay " + money(bill.total);
    card.append(link, qr);
  }
  $("messages").append(card);
  scrollLog();
}

function shareLink(share, label = "Send on WhatsApp") {
  const link = node("a", label, "share-link");
  link.href = share.whatsapp;
  link.target = "_blank";
  link.rel = "noopener";
  return link;
}

function shareCard(share) {
  const card = node("section", undefined, "share");
  card.append(node("strong", share.label), node("p", share.text, "share-text"));
  const actions = node("div", undefined, "form-actions");
  const play = node("button", "▶ Play as voice note", "secondary");
  play.type = "button";
  play.addEventListener("click", () => speak(share.text, share.language));
  actions.append(shareLink(share), play);
  card.append(actions);
  return card;
}

function payButton(order) {
  if (order.paid) return node("span", "Paid ✓", "paid");
  const button = node("button", "Mark paid", "small secondary");
  button.type = "button";
  button.addEventListener("click", () => run(async () => {
    await api("/api/owner/orders/" + order.id + "/paid", { method: "POST", headers: ownerHeaders() });
    await dashboard();
  }, "Marking paid…"));
  return button;
}

function panel(title, content, className) {
  const section = node("article", undefined, "panel" + (className ? " " + className : ""));
  section.append(node("h2", title), content);
  return section;
}

function inboxCard(request) {
  const card = node("div", undefined, "request " + request.status);
  const heading = node("div", undefined, "request-heading");
  heading.append(node("strong", request.customer + (request.phone ? " · " + request.phone : "")),
    node("span", languageNames[request.language] || request.language, "badge"));
  card.append(heading);
  if (request.summary) card.append(node("p", request.summary, "summary"));
  if (request.heard.length) {
    const quote = node("blockquote");
    quote.append(...request.heard.map((text) => node("p", "“" + text + "”")));
    card.append(quote);
  }
  card.append(table(["Item", "Qty", "Subtotal"], request.lines.map(
    (line) => [line.name, line.quantity, money(line.subtotal)])));
  card.append(node("p", "Total " + money(request.total), "total"));
  for (const problem of request.problems) card.append(node("p", "⚠ " + problem, "warning"));
  if (request.status !== "pending") {
    card.append(node("p", request.status === "accepted"
      ? "Accepted · bill #" + request.order_id + " sent" : "Declined" + (request.note ? ": " + request.note : ""), "decided"));
    return card;
  }
  const actions = node("div", undefined, "form-actions");
  const accept = node("button", "Accept & send bill");
  accept.type = "button";
  accept.addEventListener("click", () => decide(request.id, "accept"));
  const reason = node("input");
  reason.placeholder = "Reason (optional)";
  reason.maxLength = 200;
  reason.setAttribute("aria-label", "Reason for declining");
  const decline = node("button", "Decline", "secondary");
  decline.type = "button";
  decline.addEventListener("click", () => decide(request.id, "decline", reason.value));
  actions.append(accept, reason, decline);
  card.append(actions);
  return card;
}

async function decide(id, decision, note = "") {
  await run(async () => {
    await api("/api/owner/requests/" + id, {
      method: "POST", headers: { "Content-Type": "application/json", ...ownerHeaders() },
      body: JSON.stringify({ decision, note }),
    });
    await dashboard();
  }, decision === "accept" ? "Sending the bill…" : "Declining…");
}

async function dashboard() {
  const { items, customers, orders, jobs, alerts, sales, inbox, restock } = await api("/api/owner", { headers: ownerHeaders() });
  const pending = inbox.filter((request) => request.status === "pending");
  const fresh = pending.filter((request) => !seenRequests.has(request.id));
  if (fresh.length && seenRequests.size && $("speak").checked) {
    speak(fresh.length === 1 ? "Naya order aaya, " + fresh[0].customer : fresh.length + " naye order aaye", "hi");
  }
  seenRequests = new Set([...seenRequests, ...inbox.map((request) => request.id), 0]);
  const inboxBody = node("div", undefined, "inbox");
  if (inbox.length) inboxBody.append(...inbox.map(inboxCard));
  else inboxBody.append(node("p", "No voice orders yet. Customers can order at /order.", "empty"));
  const aside = $("dashboard");
  aside.replaceChildren(
    panel("Voice order inbox" + (pending.length ? " (" + pending.length + ")" : ""), inboxBody, "inbox-panel"),
    panel("Shop activity", table(["Last 7 days", "Value"], [
      ["Orders", sales.orders], ["Sales", money(sales.current)], ["Previous 7 days", money(sales.previous)],
      ["Top items", sales.top.map((item) => item.name).join(", ") || "—"],
    ])),
    panel("Stock alerts", withExtra(table(["Item", "Alert", "Suggested restock"], alerts.map(
      (item) => [item.name, item.detail, item.reorder || "—"])), restock && shareLink(restock, "Send restock list to supplier ↗"))),
    panel("Inventory", table(["Item", "On hand", "Unit price"], items.map(
      (item) => [item.name, item.stock / 1000 + " " + item.unit, money(item.price)]))),
    panel("Customer ledger", table(["Customer", "Phone", "Orders", "Due", ""], customers.map(
      (customer) => [customer.name, customer.phone || "—", customer.orders, money(customer.balance),
        customer.reminder ? shareLink(customer.reminder, "Remind ↗") : ""]))),
    panel("Recent orders", table(["Order", "Customer", "Total", "Payment"], orders.map(
      (order) => ["#" + order.id, order.customer, money(order.total), payButton(order)]))),
    panel("Garage job cards", table(["Vehicle", "Complaint", "Estimate"], jobs.map(
      (job) => [job.vehicle, job.complaint, money(job.estimate)]))),
  );
}

function withExtra(content, extra) {
  if (!extra) return content;
  const wrapper = node("div");
  wrapper.append(content, extra);
  return wrapper;
}

async function checkRequests() {
  const requests = await api("/api/sessions/" + session + "/requests");
  for (const request of requests.slice().reverse()) {
    if (request.status === "pending" || settled.has(request.id)) continue;
    settled.add(request.id);
    if (request.status === "accepted") {
      message(request.reply);
      receipt(request.bill);
      if ($("speak").checked) speak(request.reply, request.language);
    } else {
      message("The shop couldn’t accept this order" + (request.note ? ": " + request.note : ".") + " You can send a new voice note.");
    }
  }
  $("waiting").hidden = !requests.some((request) => request.status === "pending");
}

function poll() {
  setInterval(() => {
    if (busy || recorder || document.hidden) return;
    if (role === "owner" && unlocked) dashboard().catch(() => {});
    if (role === "customer" && session) checkRequests().catch(() => {});
  }, 3000);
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
    if (sampleVoice) speak(sampleVoice, /[\u0b80-\u0bff]/.test(sampleVoice) ? "ta" : /aata|kilo|Sharma|Haan|hafte|aaye|cheeni|kitna|bacha|bhejo/i.test(sampleVoice) ? "hi" : "en");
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
    for (const share of result.shares || []) {
      $("messages").append(shareCard(share));
      scrollLog();
    }
    if (result.request) $("waiting").hidden = false;
    if (role === "owner") await dashboard();
  }, "Processing…");
}

function show(id, visible) {
  const element = $(id);
  if (element) element.hidden = !visible;
}

function renderWorkspace() {
  const started = Boolean(session);
  const desktop = config.input_mode === "desktop";
  const hasMic = window.MediaRecorder && navigator.mediaDevices?.getUserMedia;
  // In desktop mode the microphone goes to Gemini, which is reserved for the shopkeeper.
  const micAllowed = !config.demo && (role === "owner" || !desktop);
  show("unlock", !config.demo && !unlocked);
  show("workspace", unlocked);
  show("reset", started);
  show("customer", !contact);
  show("tools", !started && !config.demo);
  show("contact-card", Boolean(contact));
  $("contact-name").textContent = contact?.name || "";
  $("contact-phone").textContent = contact?.phone || "";
  show("voice", started);
  if (role === "owner") $("conversation-title").textContent = contact ? "Voice order" : "Shop tools";
  show("dictation", desktop && started);
  show("record", started && micAllowed && hasMic);
  show("mic-status", started && micAllowed);
  $("mic-status").textContent = hasMic
    ? "Audio processed by " + config.microphone_provider + "."
    : "Microphone unavailable in this browser. You can upload audio.";
  show("upload-label", started && micAllowed);
  show("sample-panel", config.demo && started);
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

function clearConversation() {
  $("messages").replaceChildren();
  $("actions").replaceChildren();
  $("draft").replaceChildren();
  $("draft").hidden = true;
  $("processed").textContent = "";
  $("waiting").hidden = true;
}

function resetOrder() {
  session = null;
  contact = null;
  $("customer").reset();
  clearConversation();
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
      body: JSON.stringify({ role, customer: null, contact: details }),
    });
    session = result.id;
    contact = result.contact;
    clearConversation();
    renderWorkspace();
    if (role === "customer") {
      message("Namaste " + contact.name + "! Send a voice note with what you need, like you would on WhatsApp.");
    } else {
      message(contact ? "Say the products and quantities for " + contact.name + "." : "Ask about stock, balances, or sales.");
      await dashboard();
    }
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
  $("reset")?.addEventListener("click", resetOrder);
  $("customer").addEventListener("submit", (event) => {
    event.preventDefault();
    start({ name: $("customer-name").value.trim(), phone: $("customer-phone").value.trim() });
  });
  $("tools")?.addEventListener("click", () => start());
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
  $("unlock")?.addEventListener("submit", (event) => {
    event.preventDefault();
    token = $("token").value;
    $("token").value = "";
    unlock();
  });
  renderWorkspace();
  poll();
  if (role === "owner" && config.demo) await unlock();
}

initialize().catch((error) => { $("status").textContent = error.message; });
