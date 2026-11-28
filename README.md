# Munim

**Bolo, aur hisaab ho jaye.** A voice-first shopbook prototype for the Scaler × Wispr Flow hackathon, Small Businesses track.

## Run the demo

From this repository, run `docker compose up --build` with Docker Desktop running and open [http://localhost:8000](http://localhost:8000). Demo mode starts with 15 products, three customer profiles, order history and a sample udhaar balance. SQLite persists in the `munim-data` Docker volume.

For a Python 3.12 run without Docker, from PowerShell:

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m uvicorn app.main:app
```

Choose **Start an order**, **Answer the size question**, and **Confirm the draft**. The bill totals ₹842. Choose **Repeat the last order** to rebuild the purchase at current prices. Under **Shopkeeper**, record Sharma ji’s ₹500 payment and confirm it, then ask for weekly sales. The same shopkeeper conversation can save a garage job card with a vehicle, complaint, and estimate.

Demo samples use browser speech synthesis and fixed transcripts. Demo transcript input supports the included shop vocabulary and commands. Speak replies uses the voices available on your device.

## Live voice

Copy `.env.example` to `.env`, set `MUNIM_DEMO=0`, add a provisioned `WISPR_API_KEY`, `GEMINI_API_KEY`, and a random `MUNIM_OWNER_TOKEN` of at least 24 characters. Set `MUNIM_UPI_ID` to enable the payment link and QR. Browser recording requires localhost or HTTPS. Native live runs also require FFmpeg on PATH.

The app uses Wispr Flow REST for transcription, Gemini structured output for interpretation, deterministic catalog and stock checks, and browser TTS. Configure `GEMINI_MODEL` or optional comma-separated `WISPR_LANGUAGES` in the environment. Audio is processed in memory. External services receive audio or transcripts during live turns. The app issues UPI payment links and QR codes for payable bills. Payment verification is a future integration.

The Docker service binds to localhost. Live mode is a single-shop prototype with a shared shopkeeper token and anonymous customer sessions. The included seed data is fictional. Use a separate database for any live demonstration.

Provider references: [Wispr Flow developer documentation](https://api-docs.wisprflow.ai/rest_api_quickstart) · [Gemini structured output](https://ai.google.dev/gemini-api/docs/structured-output) · [Gemini model catalog](https://ai.google.dev/gemini-api/docs/models).

## Verify

```powershell
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v
docker compose config --quiet
```

Tests exercise confirmation, duplicate requests, price and inventory changes, quantity checks, repeat orders, the ledger, garage jobs, alerts, and blank input. Open the [10-slide pitch deck](docs/pitch-deck.html) in a browser or print it to PDF. The [judging notes](docs/pitch.md) include a timed demo and measurement plan.

Stock is held in thousandths of each catalog unit, and money in integer paise. A single SQLite transaction records the receipt, decrements stock, and persists the response used to deduplicate retries. APScheduler refreshes low-stock and expiry alerts every five minutes. Low-stock thresholds combine the shop’s minimum with a three-day projection from the previous seven days of sales.

The first build covers grocery operations and garage estimates. The proposal’s WhatsApp and Telegram integrations, GST invoices, language-specific billing, multi-shop setup, supplier automation, forecasting, and other business templates are roadmap items. Real voices, accent coverage, and demo timing require measured runs before submission.
