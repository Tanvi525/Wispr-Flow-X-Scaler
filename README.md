# Munim

**Bolo, aur hisaab ho jaye.** A voice-first shopbook for neighbourhood businesses, built for the Scaler × Wispr Flow hackathon, Small Businesses track.

Speak an order with Wispr Flow. Munim checks it against the catalog and stock, asks about anything missing, reads the total back, and writes to the books only after you confirm.

## Run it

You need Docker Desktop. No keys are needed.

```bash
git clone https://github.com/Tanvi525/Wispr-Flow-X-Scaler.git
cd Wispr-Flow-X-Scaler
docker compose up
```

Open [http://localhost:8000](http://localhost:8000). The app starts in demo mode with 21 products, sample customers, two weeks of sales and an udhaar balance. Press **Play demo** to watch an order, a payment and a sales summary.

Every browser gets its own private copy of the demo shop, so visitors cannot see or change each other's data. **Reset** restores it. Idle copies are deleted after 24 hours.

| Problem | Fix |
| --- | --- |
| `port is already allocated` | Set `MUNIM_PORT=8001` in `.env`, or stop the other container. |
| `additional privileges requested` on Windows | Your terminal path starts with a lowercase drive letter. Run `cd C:\path\to\Munim` with a capital letter and try again. |
| The page still shows old behaviour | Rebuild with `docker compose up --build`. |

## Two sides of the shop

| Side | What happens there |
| --- | --- |
| **Orders** (coral awning) | Pick or add a customer, speak the order, check the slip, confirm it or put it on udhaar, and share the bill. |
| **Shop** (teal awning) | A voice desk for payments, stock, prices and questions, plus Stock, Udhaar, Sales and Job cards. |

Each side keeps its own conversation, so an open order waits while you check the shop. If you say shop work at the Orders counter, or an order at the Shop desk, Munim takes it to the right place.

## Speak with Wispr Flow

Voice input comes from the [Wispr Flow app](https://docs.wisprflow.ai/articles/6409258247-starting-your-first-dictation) on your computer. Munim needs no Wispr API key and never records audio itself.

1. Install Wispr Flow and sign in.
2. Open Munim and click the message box. Pressing the shortcut keys on either desk also moves the cursor there.
3. Hold **Ctrl + Win** on Windows (**Fn** on Mac), speak, and release.
4. The text appears and Munim sends it automatically. Press **Esc** to discard it, or untick **Send after dictation** to review first. If your setup types text in without pasting it, press **Enter**.
5. Replies are read aloud by your browser. Untick **Speak replies** to silence them.

For better spellings, add your product names to the Wispr Flow dictionary, for example: aata, ghee, chawal, cheeni, Maggi, Parle-G, Good Day, udhaar.

## What you can say

| You want to | Say |
| --- | --- |
| Take an order | "Bhaiya, 2 kilo aata aur ghee bhej do" |
| Answer a question | "1 kilo" |
| Change the order | "Add 2 packet Oreo", "Ghee hata do", "Chawal 3 kilo kar do" |
| Finish it | "Haan, confirm karo", "Udhaar me likh do", "Cancel" |
| Repeat an order | "Same as last time" (pick the customer first) |
| Record money | "Sharma ji ka 500 jama kar do", "Add 200 to Meena's udhaar" |
| Manage stock | "20 packet Maggi aaye", "Aata ka rate 45 ho gaya" |
| Ask the books | "Maggi ka stock kitna hai", "Sharma ji ka baaki kitna hai", "Is hafte kya sabse zyada bika?", "Show the restock list" |
| Open a job card | "Job MH12AB1234 brake noise estimate 1200" |

Demo mode understands these with built-in rules, so it works offline but only with phrasing close to the above. Live mode uses Gemini and handles freer speech.

## Live mode with Gemini

Live mode sends each message's text to Google Gemini through Vertex AI. Each request can incur a charge on your Google Cloud project. Confirm, cancel and udhaar replies are matched locally and never sent to the model.

1. In Google Cloud, enable the Vertex AI API and create a service account that may use it. Download its JSON key and keep it outside this repository.
2. Copy `.env.example` to `.env` and set:

   ```dotenv
   MUNIM_DEMO=0
   GOOGLE_APPLICATION_CREDENTIALS=C:/Users/your-name/keys/service-account.json
   MUNIM_OWNER_TOKEN=a_random_secret_of_at_least_24_characters
   MUNIM_UPI_ID=yourname@bank
   ```

3. Run `docker compose up --build`. Compose mounts the key file read-only.
4. Open the page and enter your owner token.

## Environment variables and API keys

All are read from `.env`. Demo mode needs none of them.

| Variable | Needed | Default | Purpose |
| --- | --- | --- | --- |
| `MUNIM_DEMO` | No | `1` | `1` demo mode, `0` live mode |
| `GOOGLE_APPLICATION_CREDENTIALS` | Live | empty | Path to the Google service-account JSON key used for Gemini |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Vertex AI Gemini model ID |
| `MUNIM_OWNER_TOKEN` | Live | empty | Secret of 24 or more characters that unlocks the shop |
| `MUNIM_UPI_ID` | No | empty | UPI ID for payment links and QR codes in live mode |
| `MUNIM_SHOP_NAME` | No | `Munim General Store` | Name shown on screen and on bills |
| `MUNIM_DB` | No | `data/munim.sqlite3` | SQLite database location |
| `MUNIM_BIND` | No | `127.0.0.1` | Docker only. `0.0.0.0` exposes the app to other machines |
| `MUNIM_PORT` | No | `8000` | Docker only. Port on your machine |
| `PORT` | No | `8000` | Port inside the container, set by hosting platforms |

The only external key is the Google service account. Wispr Flow runs as a desktop app with your own sign-in.

## Put the demo online

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/Tanvi525/Wispr-Flow-X-Scaler)

[render.yaml](render.yaml) describes a demo-mode web service. In Render, choose **New → Blueprint** and select this repository. Render supplies HTTPS. Free instances sleep when idle, so open the link shortly before a demo, and data resets when the instance restarts.

Any other host that builds a Dockerfile also works. Serve it over HTTPS and leave `MUNIM_DEMO=1` for a public link. Live mode is a single-shop prototype with one shared token, so do not publish that token.

## How it works

```text
Wispr Flow (speech → text) → Gemini or local rules (text → command)
  → catalog, stock and price checks → your confirmation → SQLite transaction → bill, udhaar, alerts
```

- The model only proposes a command. Code checks it, and only your confirmation writes to the database.
- Money is stored in whole paise and stock in thousandths of a unit.
- One transaction records a receipt, reduces stock and saves the reply, so a retried request cannot bill twice.
- Low-stock alerts combine each item's minimum with a three-day projection from the last week of sales.

Built with Python, FastAPI, SQLite, APScheduler and plain HTML, CSS and JavaScript. The artwork in [static/art](static/art) was drawn for Munim. Kalam and Mukta are served locally under the [SIL Open Font License](static/fonts/OFL.txt).

## Tests

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The tests mock Gemini and need no keys. To run without Docker, use `.\.venv\Scripts\python.exe -m uvicorn app.main:app`.

## Not built yet

WhatsApp and Telegram bots, a customer-facing ordering screen, payment verification, GST invoices, other business types, multiple shops and supplier automation. WhatsApp buttons open a prefilled message that you send yourself. Spoken accuracy across accents and noisy shops is not yet measured.

See the [pitch deck](docs/pitch-deck.html) and [judging notes](docs/pitch.md).
