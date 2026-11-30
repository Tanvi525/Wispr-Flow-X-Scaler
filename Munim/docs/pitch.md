# Submission notes

Deck: [Munim-pitch-deck.pdf](Munim-pitch-deck.pdf) (source: `pitch-deck.html`; print it to PDF in Chrome or rebuild after edits). Fill in the team names on slide 1.

## Demo video script (under 3 minutes)

Run `docker compose down -v && docker compose up --build` for a fresh shop. Put the shopkeeper page (`localhost:8000`) on the left and the customer page (`localhost:8000/order`, phone-sized window) on the right. Dictate with Wispr Flow where you can; the sample buttons are the backup.

| Time | Show | Say |
| --- | --- | --- |
| 0:00 | Both pages | "Kirana orders arrive as voice notes. Munim turns them into bills, stock and udhaar, in the customer's language." |
| 0:15 | Customer page: register, dictate "Bhaiya 2 kilo aata aur ghee bhej do" with Wispr Flow | Munim asks "ghee 500 gram ya 1 kilo?" Answer "1 kilo", then "Haan". |
| 0:45 | Shopkeeper inbox | The exact words heard and a summary. Click **Accept & send bill**. Stock drops, and the bill appears on the customer's page. |
| 1:10 | Customer page: Tamil sample | Inbox reads "Selvi ne 2 kg chawal, 1 l doodh manga hai"; accept; the bill comes back in Tamil. |
| 1:35 | Shopkeeper: "Sharma ji ka 500 jama kar do", confirm | Ledger updated by voice, ₹1,700 becomes ₹1,200. |
| 1:55 | "Sharma ji ko payment reminder bhejo" | Reminder in Sharma ji's language: Send on WhatsApp, Play as voice note. |
| 2:15 | "Chawal kitna bacha hai", "Is hafte kya sabse zyada bika?" | Stock and sales by voice. Point at Stock alerts and the supplier restock link. |
| 2:35 | "200 kilo cheeni" | Unusual quantity caught; nothing is saved without confirmation. |
| 2:50 | Close | "Munim. Bolo, aur hisaab ho jaye." |

## Measurement sheet (to fill with real recordings)

| Measure | Record |
| --- | --- |
| Item extraction | Exact catalog items matched / items spoken, grouped by accent and language |
| Quantity accuracy | Correct quantities / quantities spoken |
| End-to-end time | Median seconds from voice note to confirmed bill, against the same orders entered manually |
| Repeat accuracy | Repeat orders accepted without edits / repeat attempts |
| Alert lead time | Time between a low-stock alert and stockout in a replayed sales sequence |
