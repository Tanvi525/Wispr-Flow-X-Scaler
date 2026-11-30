# Munim

**Bolo, aur hisaab ho jaye.** A voice-first shopbook prototype for the Scaler × Wispr Flow hackathon, Small Businesses track.

## Run the demo

From this repository, run `docker compose up --build` with Docker Desktop running and open [http://localhost:8000](http://localhost:8000). Demo mode starts with 21 products, three customer profiles, order history and a sample udhaar balance. SQLite persists in the `munim-data` Docker volume.

For a Python 3.12 run without Docker, use these PowerShell commands.

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m uvicorn app.main:app
```

On macOS or Linux, from the `Munim` folder:

```bash
uv venv --python 3.12 .venv   # or: python3.12 -m venv .venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python -m uvicorn app.main:app
```

Settings live in `.env`; copy `.env.example` to start. Recording audio in live mode needs FFmpeg (`brew install ffmpeg`).

At the order counter, enter a customer name and phone number and click **Start order**. In demo commands, choose **Start an order**, **Answer the size question**, and **Confirm the draft**. The bill totals ₹842 and shows the registered customer. Enter the same phone on a later visit to reuse their order history. The same workspace can record payments, check sales, and save garage job cards.

Demo samples use browser speech synthesis and fixed transcripts. Speak replies uses the voices available on your device.

## Dictate with the Wispr Flow desktop app

Keep `MUNIM_DEMO=1` to try actual dictation against the seeded shop with no API keys. Open the signed-in Wispr Flow desktop app, focus **Type or use Wispr Flow** in Munim, and hold your Flow shortcut while speaking. The Windows default is **Ctrl + Win**. Release the keys, review the inserted text, and click **Send**. Try “Bhaiya, 2 kilo aata aur ghee bhej do”, then “1 kilo” and “Haan” as separate turns. [Wispr Flow desktop dictation guide](https://docs.wisprflow.ai/articles/6409258247-starting-your-first-dictation)

## Live Gemini through Vertex AI

Copy `.env.example` to `.env` and set the following values. Use the absolute path to the original service-account JSON file. Keep that file outside the repo.

```dotenv
MUNIM_DEMO=0
MUNIM_INPUT_MODE=desktop
GOOGLE_APPLICATION_CREDENTIALS='C:/Users/your-name/path/to/service-account.json'
GEMINI_MODEL=gemini-3.5-flash-lite
MUNIM_OWNER_TOKEN=your_random_secret_at_least_24_characters
```

Run the Vertex configuration from the repo directory.

```powershell
docker compose -f docker-compose.yml -f compose.vertex.yml up --build -d
```

Compose mounts the JSON read-only. For a native Python run, use the same `.env` and run Uvicorn. Munim takes the billing project from the service-account file and calls the global Vertex AI endpoint.

Unlock the shop and start an order with the customer’s name and phone, or choose **Use shop tools** for commands like a stock check. Click **Start listening** and allow microphone access. Try “Two packets of Oreos.” Pause to submit automatically after speech, or click **Stop and send**. In desktop mode, Gemini transcribes and interprets the recording in one request. The conversation shows which processor handled each turn. You can also submit text from the Wispr Flow app through the text field. Each submitted recording or order transcript can incur a Vertex AI charge to that project.

## Direct audio integration

To use Wispr Flow’s API for the browser microphone and audio uploads, use the Vertex setup above with `MUNIM_INPUT_MODE=api` and add a provisioned `WISPR_API_KEY`. Browser recording requires localhost or HTTPS. Native audio runs also require FFmpeg on PATH. For either live input mode, set `MUNIM_UPI_ID` to enable the payment link and QR.

The app uses Wispr Flow REST for transcription, Gemini structured output for interpretation, deterministic catalog and stock checks, and browser TTS. Configure `GEMINI_MODEL` or optional comma-separated `WISPR_LANGUAGES` in the environment. Audio is processed in memory. External services receive audio or transcripts during live turns. The app issues UPI payment links and QR codes for payable bills. Payment verification is a future integration.

The Docker service binds to localhost. Live mode is a single-shop prototype with a shared shopkeeper token and anonymous customer sessions. The included seed data is fictional. Use a separate database for any live demonstration.

[Wispr Flow REST quickstart](https://api-docs.wisprflow.ai/rest_api_quickstart) · [Google Cloud credentials](https://cloud.google.com/docs/authentication/application-default-credentials) · [Vertex AI model versions](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/model-versions).

## Verify

```powershell
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v
docker compose config --quiet
```

Tests exercise confirmation, duplicate requests, price and inventory changes, quantity checks, repeat orders, the ledger, garage jobs, alerts, and blank input. Open the [10-slide pitch deck](docs/pitch-deck.html) in a browser or print it to PDF. The [judging notes](docs/pitch.md) include a timed demo and measurement plan.

Stock is held in thousandths of each catalog unit, and money in integer paise. A single SQLite transaction records the receipt, decrements stock, and persists the response used to deduplicate retries. APScheduler refreshes low-stock and expiry alerts every five minutes. Low-stock thresholds combine the shop’s minimum with a three-day projection from the previous seven days of sales.

The first build covers grocery operations and garage estimates. The proposal’s WhatsApp and Telegram integrations, GST invoices, language-specific billing, multi-shop setup, supplier automation, forecasting, and other business templates are roadmap items. Real voices, accent coverage, and demo timing require measured runs before submission.
