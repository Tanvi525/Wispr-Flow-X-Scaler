# Munim

**Bolo, aur hisaab ho jaye.** Munim lets a small shop run on voice. Customers send voice notes in their own language, and the shopkeeper confirms orders, keeps the udhaar ledger, tracks stock and asks about sales by speaking. Built for the Scaler × Wispr Flow "India Runs on Voice" hackathon, Small Businesses track.

## Start it (one command, no keys)

```bash
docker compose up --build
```

Open **http://localhost:8000** for the shopkeeper's counter and **http://localhost:8000/order** for the customer ordering page. No `.env` file or API key is needed: the app starts in demo mode with a seeded kirana shop (21 products, three customers, order history and a ₹1,700 udhaar balance). Data persists in the `munim-data` Docker volume. To reset it, run `docker compose down -v`.

## Two-minute walkthrough

Open the two pages side by side. In demo mode you can type, use the sample buttons, or dictate with the Wispr Flow desktop app (see below).

1. **Customer page (`/order`).** Enter any name and phone. Send *"Bhaiya 2 kilo aata aur ghee bhej do"*. Munim asks *"ghee 500 gram ya 1 kilo?"*. Answer *"1 kilo"*, then *"Haan"*. The order goes to the shop, and no stock moves yet.
2. **Shopkeeper page (`/`).** The order appears in the **Voice order inbox**, showing the exact words heard and a summary. Click **Accept & send bill**. Stock drops, and the itemised ₹842 bill (with a UPI QR when `MUNIM_UPI_ID` is set) appears on the customer's page in Hindi.
3. **Another language.** On the customer page, send the Tamil sample *"ரெண்டு கிலோ அரிசி, ஒரு லிட்டர் பால்"*. The shopkeeper reads *"Selvi ne 2 kg chawal, 1 l doodh manga hai"*, and the customer's reply and bill come back in Tamil.
4. **Shopkeeper by voice.** Start an order or open shop tools, then try:
   - *"Sharma ji ka 500 jama kar do"*: ledger entry, confirmed before saving
   - *"Sharma ji ko payment reminder bhejo"*: a reminder in Sharma ji's language, ready for WhatsApp or as a voice note
   - *"Chawal kitna bacha hai"*: stock check
   - *"Is hafte kya sabse zyada bika?"*: weekly sales summary
   - *"Show the restock list"*: suggested quantities, shareable with the supplier
   - *"20 packet Maggi aaye"*, *"Aata ka rate 45 ho gaya"*: stock and price updates
   - *"Job MH12AB1234 brake noise estimate 1200"*: garage job card
5. **Mistakes get caught.** *"200 kilo cheeni"* asks for a double-check, and unknown items are flagged instead of guessed.

## What it does

| Area | Features |
| --- | --- |
| Orders | Hinglish, Hindi, English, Tamil and Marathi; everyday units (paav, aadha kilo, dozen, do packet); one clarifying question when unsure; read-back before saving; "same as last time" |
| Customer voice notes | Ordering page that works on a phone; shopkeeper accepts in one tap; bill and UPI QR returned in the customer's language; declines carry a reason |
| Languages | Customer and shopkeeper each use their own language. Inbox summaries in `MUNIM_OWNER_LANGUAGE`; replies, questions and reminders in the customer's |
| Inventory | Stock drops only on confirmation; low-stock alerts based on how fast items sell; expiry alerts; restock list for the supplier on WhatsApp; voice stock and price updates; substitutes when something runs out |
| Credit and payments | Voice udhaar ledger with running balance; payment reminders by voice or one tap; mark bills paid |
| Insights | Weekly sales, top items, week-on-week comparison, answers to spoken questions |
| Reliability | Nothing is written without confirmation; retried requests are deduplicated; stock and price are re-checked at acceptance; two drafts can't oversell |

## Voice input

**Wispr Flow desktop dictation (no keys).** Open the signed-in Wispr Flow app, click into **Type or use your Wispr Flow shortcut** on either page, hold your Flow shortcut while speaking, release, and click **Send**. Flow handles mixed languages within a sentence. [Wispr Flow dictation guide](https://docs.wisprflow.ai/articles/6409258247-starting-your-first-dictation)

**Live mode (keys required).** Copy `.env.example` to `.env`, set `MUNIM_DEMO=0`, `MUNIM_OWNER_TOKEN` and a Google service-account path, then run:

```bash
docker compose -f docker-compose.yml -f compose.vertex.yml up --build -d
```

- `MUNIM_INPUT_MODE=desktop`: Wispr Flow dictation into the text box, and the shopkeeper's microphone goes to Gemini, which transcribes and interprets each recording in one request.
- `MUNIM_INPUT_MODE=api`: the browser microphone and uploaded voice notes go to the **Wispr Flow REST API** (`WISPR_API_KEY`), and Gemini structured output extracts the order.

Without keys, live features show a "key not set" startup error, so leave `MUNIM_DEMO=1` to run without keys. In demo mode a deterministic local parser understands the phrasings above. Audio is processed in memory. Browser recording needs localhost or HTTPS, and native runs need FFmpeg.

## How it works

`Munim/app` is a FastAPI service with SQLite:
- `nlu.py` parses speech locally or through Gemini into a fixed schema.
- `logic.py` validates against the catalog and stock, drafts, asks clarifying questions and applies confirmed changes.
- `main.py` holds the HTTP API, inbox and bills.
- `audio.py` normalises recordings with FFmpeg and calls Wispr Flow.

The frontend is plain HTML and JavaScript in `Munim/static`. Stock is stored in thousandths of a unit and money in paise. One SQLite transaction records each order, decrements stock and stores the response used to deduplicate retries. Low-stock thresholds combine the shop's minimum with a three-day projection from the last seven days of sales.

```bash
cd Munim && python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v     # tests
.venv/bin/python -m uvicorn app.main:app               # run without Docker
```

Live mode is a single-shop prototype with a shared shopkeeper token. Customers identify themselves by phone without verification. All seed data is fictional.
