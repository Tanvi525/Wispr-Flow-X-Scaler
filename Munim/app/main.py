import io
import json
import os
import re
import secrets
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID

import httpx
import httpx2
import qrcode
from apscheduler.schedulers.background import BackgroundScheduler
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from google import genai
from google.auth.exceptions import GoogleAuthError
from google.genai import errors, types
from google.oauth2 import service_account
from pydantic import BaseModel, Field
from qrcode.image.svg import SvgPathImage
from starlette.concurrency import run_in_threadpool

from .audio import normalize, transcribe
from .db import catalog, connection, initialize
from .logic import (LANGUAGES, advance, alerts, dues, order_bill, order_placed, order_summary, outcome, owner_language,
                    place_order, refresh_bill_qr, reminder, reprice, restock_message, sales)
from .nlu import aliases, gemini, local_parse

load_dotenv()
STATIC = Path(__file__).resolve().parents[1] / "static"
SAMPLES = {
    "order": "Bhaiya 2 kilo aata aur ghee bhej do",
    "size": "1 kilo",
    "yes": "Haan",
    "repeat": "Same as last time",
    "payment": "Sharma ji ka 500 jama kar do",
    "price": "Aata ka rate 45 ho gaya",
    "sales": "Is hafte kya sabse zyada bika?",
    "stock": "20 packet Maggi aaye",
    "large": "200 kilo cheeni",
    "job": "Job MH12AB1234 brake noise estimate 1200",
    "restock": "Show the restock list",
    "balance": "Sharma ji ka balance kitna hai",
    "check": "Chawal kitna bacha hai",
    "remind": "Sharma ji ko payment reminder bhejo",
    "tamil": "ரெண்டு கிலோ அரிசி, ஒரு லிட்டர் பால்",
}


def demo():
    return os.getenv("MUNIM_DEMO", "1") == "1"


def input_mode():
    return os.getenv("MUNIM_INPUT_MODE", "api").strip().lower()


def settings():
    return os.getenv("MUNIM_SHOP_NAME", "Munim General Store"), os.getenv("MUNIM_UPI_ID", "").strip()


def refresh_alerts(db):
    db.execute("DELETE FROM alerts")
    db.executemany("INSERT INTO alerts VALUES(?,?,?)",
                   [(row["item"], row["kind"], json.dumps(row)) for row in alerts(db)])


def maintenance():
    with connection(write=True) as db:
        db.execute("DELETE FROM sessions WHERE touched < datetime('now','-7 days')")
        refresh_alerts(db)


@asynccontextmanager
async def lifespan(app):
    mode = input_mode()
    if mode not in {"api", "desktop"}:
        raise RuntimeError("MUNIM_INPUT_MODE must be api or desktop.")
    live = not demo()
    if live:
        required = ("GOOGLE_APPLICATION_CREDENTIALS", "MUNIM_OWNER_TOKEN")
        if mode == "api":
            required += ("WISPR_API_KEY",)
        for key in required:
            if not os.getenv(key, "").strip():
                raise RuntimeError(f"{key} is required in live mode.")
        if len(os.environ["MUNIM_OWNER_TOKEN"]) < 24:
            raise RuntimeError("MUNIM_OWNER_TOKEN must be at least 24 characters.")
        try:
            credentials = service_account.Credentials.from_service_account_file(
                os.environ["GOOGLE_APPLICATION_CREDENTIALS"],
                scopes=["https://www.googleapis.com/auth/cloud-platform"],
            )
        except (OSError, ValueError, GoogleAuthError):
            raise RuntimeError("GOOGLE_APPLICATION_CREDENTIALS must point to a readable service-account JSON file.") from None
        if not credentials.project_id:
            raise RuntimeError("The service-account JSON must include its Google Cloud project ID.")
    initialize()
    maintenance()
    scheduler = BackgroundScheduler(timezone="Asia/Kolkata")
    scheduler.add_job(maintenance, "interval", minutes=5, coalesce=True, max_instances=1)
    scheduler.start()
    try:
        async with AsyncExitStack() as stack:
            app.state.http = await stack.enter_async_context(httpx.AsyncClient(timeout=25))
            if live:
                vertex = stack.enter_context(genai.Client(
                    vertexai=True, credentials=credentials, project=credentials.project_id,
                    location="global", http_options=types.HttpOptions(api_version="v1", timeout=25000),
                ))
                app.state.vertex = await stack.enter_async_context(vertex.aio)
            yield
    finally:
        scheduler.shutdown(wait=True)


app = FastAPI(title="Munim", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=STATIC, check_dir=False), name="assets")


class ContactInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    phone: str = Field(min_length=7, max_length=30)


class SessionInput(BaseModel):
    role: Literal["customer", "owner"] = "customer"
    customer: Literal["sharma", "meena", "arun"] | None = "sharma"
    contact: ContactInput | None = None


class DecisionInput(BaseModel):
    decision: Literal["accept", "decline"]
    note: str = Field(default="", max_length=200)


class TurnInput(BaseModel):
    request_id: UUID
    text: str = Field(default="", max_length=800)
    sample: str = Field(default="", max_length=24)
    action: str = Field(default="", max_length=100)


def authorize_owner(token):
    expected = os.getenv("MUNIM_OWNER_TOKEN", "").encode()
    if not demo() and (not expected or not secrets.compare_digest((token or "").encode(), expected)):
        raise HTTPException(401, "Enter the owner access token.")


def get_session(db, session_id):
    session = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
    if session is None:
        raise HTTPException(404, "Start a new conversation.")
    return session


def previous_turn(db, session_id, request_id):
    cached = db.execute("SELECT response FROM turns WHERE session=? AND request=?",
                        (session_id, request_id)).fetchone()
    return json.loads(cached["response"]) if cached else None


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def health():
    with connection() as db:
        db.execute("SELECT 1 FROM items LIMIT 1").fetchone()
    return {"status": "ok"}


@app.get("/api/config")
def config():
    return {
        "demo": demo(), "input_mode": "desktop" if demo() else input_mode(),
        "microphone_provider": None if demo() else ("Wispr Flow" if input_mode() == "api" else "Gemini"),
        "gemini_model": None if demo() else os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "shop": settings()[0], "samples": SAMPLES if demo() else {},
        "owner_language": owner_language(), "languages": LANGUAGES,
    }


@app.post("/api/sessions", status_code=201)
def new_session(body: SessionInput, x_owner_token: str | None = Header(default=None)):
    if body.role == "owner":
        authorize_owner(x_owner_token)
    key = secrets.token_urlsafe(24)
    customer = body.customer
    contact = None
    if body.contact:
        name = " ".join(body.contact.name.split())
        phone = re.sub(r"[ ()\-]", "", body.contact.phone)
        if re.fullmatch(r"[0-9]{10}", phone):
            phone = "+91" + phone
        if not name or not re.fullmatch(r"\+[1-9][0-9]{6,14}", phone):
            raise HTTPException(422, "Enter a customer name and a 10-digit Indian phone or a number with its country code.")
        contact = {"name": name, "phone": phone}
    with connection(write=True) as db:
        if contact:
            known = db.execute("SELECT id FROM customers WHERE phone=?", (phone,)).fetchone()
            if known:
                customer = known["id"]
                db.execute("UPDATE customers SET name=? WHERE id=?", (name, customer))
            else:
                customer = "contact-" + secrets.token_hex(12)
                db.execute("INSERT INTO customers(id,name,phone) VALUES(?,?,?)", (customer, name, phone))
        elif not demo() and body.role == "customer":
            customer = "guest-" + secrets.token_hex(12)
            db.execute("INSERT INTO customers(id,name) VALUES(?, 'Guest')", (customer,))
        db.execute("INSERT INTO sessions(id,role,customer) VALUES(?,?,?)", (key, body.role, customer))
    return {"id": key, "contact": contact}


async def handle_turn(request, session_id, request_id, text, *, action=False, wav=None):
    with connection() as db:
        session = get_session(db, session_id)
        if cached := previous_turn(db, session_id, request_id):
            return cached
        pending_at_parse = session["pending"]
        pending = json.loads(pending_at_parse) if pending_at_parse else None
        items = catalog(db)
    text = text.strip()[:800]
    parsed = local_parse(text, items)
    processed_by = "Munim"
    if wav is not None or (not demo() and text and not action and parsed.intent not in {"confirm", "reject"}):
        try:
            parsed = await gemini(request.app.state.vertex,
                                  os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"), text, items, pending, wav=wav)
            processed_by = "Gemini"
        except (errors.APIError, GoogleAuthError, httpx.HTTPError, httpx2.HTTPError, TypeError, ValueError):
            raise HTTPException(502, "Vertex AI couldn't process this turn. Check the project access and model ID.") from None
        if parsed.intent in {"confirm", "reject"}:
            parsed.intent = "unknown"
        if wav is not None:
            text = parsed.transcript.strip()
            local = local_parse(text, items)
            if not text or local.intent in {"confirm", "reject"}:
                parsed = local
    with connection(write=True) as db:
        session = get_session(db, session_id)
        if cached := previous_turn(db, session_id, request_id):
            return cached
        if session["pending"] != pending_at_parse:
            raise HTTPException(409, "The draft changed. Please try again.")
        fresh_items = catalog(db)
        if not text and (not pending or pending["stage"] == "retry"):
            attempts = min(2, (pending or {}).get("attempts", 0) + 1)
            new_pending = {"stage": "retry", "attempts": attempts}
            result = outcome("I didn't hear anything. Try again.")
            if attempts == 2 and session["role"] == "customer":
                result = outcome("Tap a product below, or try another voice note.",
                                 actions=[*fresh_items, "cancel"])
        else:
            active = pending if pending and pending["stage"] != "retry" else None
            new_pending, result = advance(db, session, active, parsed, text, fresh_items, *settings())
        result["transcript"] = text
        result["processed_by"] = processed_by
        if result.get("bill"):
            refresh_bill_qr(result["bill"], session_id)
        db.execute("UPDATE sessions SET pending=?,touched=CURRENT_TIMESTAMP WHERE id=?",
                   (json.dumps(new_pending) if new_pending else None, session_id))
        db.execute("INSERT INTO turns VALUES(?,?,?)", (session_id, request_id, json.dumps(result)))
        if result.get("bill") or pending and pending["stage"] == "owner" and parsed.intent == "confirm":
            refresh_alerts(db)
    return result


@app.post("/api/sessions/{session_id}/turn")
async def turn(session_id: str, body: TurnInput, request: Request):
    if sum(bool(field) for field in (body.sample, body.text, body.action)) > 1:
        raise HTTPException(422, "Send a single sample, transcript, or action.")
    if body.action:
        with connection() as db:
            session = get_session(db, session_id)
            if cached := previous_turn(db, session_id, str(body.request_id)):
                return cached
            if not session["pending"]:
                raise HTTPException(409, "There is no open draft.")
            pending = json.loads(session["pending"])
            retry_product = (pending["stage"] == "retry" and session["role"] == "customer"
                             and pending["attempts"] == 2 and body.action in catalog(db))
            if pending["stage"] != "clarify" and not retry_product and body.action not in ("confirm", "cancel"):
                raise HTTPException(422, "Choose confirm or cancel.")
        return await handle_turn(request, session_id, str(body.request_id), body.action, action=True)
    if not demo() and (body.sample or input_mode() != "desktop"):
        raise HTTPException(403, "Use the input method shown in the conversation.")
    if body.sample and body.sample not in SAMPLES:
        raise HTTPException(404, "Unknown sample.")
    return await handle_turn(request, session_id, str(body.request_id),
                             SAMPLES.get(body.sample, body.text))


@app.post("/api/sessions/{session_id}/audio/{request_id}")
async def audio(session_id: str, request_id: UUID, request: Request):
    if demo():
        raise HTTPException(403, "Microphone recording is available in live mode.")
    desktop = input_mode() == "desktop"
    with connection() as db:
        session = get_session(db, session_id)
        if desktop and session["role"] != "owner":
            raise HTTPException(403, "Unlock the shop to use the microphone.")
        if cached := previous_turn(db, session_id, str(request_id)):
            return cached
        if not desktop:
            glossary = sorted({term for item in catalog(db).values() for term in aliases(item)})[:120]
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 8 * 1024 * 1024:
            raise HTTPException(413, "Keep the recording below 8 MB.")
        raw.extend(chunk)
    try:
        wav = await run_in_threadpool(normalize, raw)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except RuntimeError:
        raise HTTPException(502, "Transcription unavailable. Try again shortly.") from None
    if desktop:
        return await handle_turn(request, session_id, str(request_id), "", wav=wav)
    try:
        text = await transcribe(request.app.state.http, os.environ["WISPR_API_KEY"], wav, glossary)
    except ValueError:
        text = ""
    except (httpx.HTTPError, KeyError, TypeError, RuntimeError):
        raise HTTPException(502, "Transcription unavailable. Try again shortly.") from None
    return await handle_turn(request, session_id, str(request_id), text)


def request_view(row, items):
    lines, problems = reprice(json.loads(row["lines"]), items)
    view = {key: row[key] for key in ("id", "status", "language", "note", "created", "order_id")}
    view.update(lines=lines, total=sum(line["subtotal"] for line in lines), problems=problems,
                heard=json.loads(row["heard"] or "[]"))
    return view


@app.get("/api/sessions/{session_id}/requests")
def my_requests(session_id: str):
    shop, upi = settings()
    with connection() as db:
        get_session(db, session_id)
        items = catalog(db)
        rows = db.execute("SELECT * FROM requests WHERE session=? ORDER BY id DESC LIMIT 10", (session_id,)).fetchall()
        result = []
        for row in rows:
            view = request_view(row, items)
            if row["order_id"]:
                view["bill"] = order_bill(db, row["order_id"], shop, upi)
                refresh_bill_qr(view["bill"], session_id)
                view["reply"] = order_placed(row["order_id"], view["bill"]["total"], row["language"])
            result.append(view)
    return result


@app.post("/api/owner/requests/{request_id}")
def decide(request_id: int, body: DecisionInput, x_owner_token: str | None = Header(default=None)):
    authorize_owner(x_owner_token)
    shop, upi = settings()
    with connection(write=True) as db:
        row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Order request not found.")
        if row["status"] != "pending":
            raise HTTPException(409, f"This order was already {row['status']}.")
        if body.decision == "decline":
            db.execute("UPDATE requests SET status='declined', note=?, decided=CURRENT_TIMESTAMP WHERE id=?",
                       (body.note.strip() or None, request_id))
            return {"status": "declined"}
        lines, problems = reprice(json.loads(row["lines"]), catalog(db))
        if any("left" in problem or "no longer" in problem for problem in problems):
            raise HTTPException(409, "Can't accept: " + "; ".join(problems) + ". Decline it or call the customer.")
        receipt = place_order(db, row["customer"], lines, shop, upi)
        db.execute("UPDATE requests SET status='accepted', order_id=?, decided=CURRENT_TIMESTAMP WHERE id=?",
                   (receipt["id"], request_id))
        refresh_alerts(db)
    return {"status": "accepted", "bill": receipt}


@app.get("/order", include_in_schema=False)
def customer_page():
    return FileResponse(STATIC / "customer.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/sessions/{session_id}/bills/{order_id}/qr")
def qr(session_id: str, order_id: int):
    from .logic import bill

    shop, upi = settings()
    with connection() as db:
        session = get_session(db, session_id)
        order = db.execute("SELECT total FROM orders WHERE id=? AND customer=?",
                           (order_id, session["customer"])).fetchone()
    if not order or not upi or not order["total"]:
        raise HTTPException(404, "Payment QR is unavailable.")
    link = bill(order_id, "", [{"subtotal": order["total"]}], shop, upi)["upi"]
    output = io.BytesIO()
    qrcode.make(link, image_factory=SvgPathImage, box_size=6).save(output)
    return Response(output.getvalue(), media_type="image/svg+xml")


@app.get("/api/owner")
def owner(x_owner_token: str | None = Header(default=None)):
    authorize_owner(x_owner_token)
    with connection() as db:
        items = [{key: item[key] for key in ("id", "name", "unit", "price", "stock", "floor", "expiry")}
                 for item in catalog(db).values()]
        customers = [dict(row) for row in db.execute("""
            SELECT customers.id, customers.name, customers.phone,
              (SELECT count(*) FROM orders WHERE customer=customers.id) AS orders,
              (SELECT coalesce(sum(amount),0) FROM ledger WHERE customer=customers.id) AS balance
            FROM customers ORDER BY name LIMIT 100""")]
        orders = [dict(row) for row in db.execute("""
            SELECT orders.id, name AS customer,total,created,paid FROM orders JOIN customers ON customer=customers.id
            ORDER BY orders.id DESC LIMIT 15""")]
        jobs = [dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 15")]
        stored_alerts = [json.loads(row["detail"]) for row in db.execute("SELECT detail FROM alerts ORDER BY kind,item")]
        shop_items = catalog(db)
        inbox = []
        for row in db.execute("""SELECT requests.*, customers.name, customers.phone FROM requests
                                 JOIN customers ON customers.id=customer
                                 WHERE status='pending' OR decided >= datetime('now','-1 day')
                                 ORDER BY status='pending' DESC, requests.id DESC LIMIT 20"""):
            view = request_view(row, shop_items)
            view.update(customer=row["name"], phone=row["phone"],
                        summary=order_summary(row["name"], view["lines"], shop_items, owner_language()))
            inbox.append(view)
        shop, upi = settings()
        reminders = {person["id"]: reminder(person, shop, upi) for person in dues(db)}
        for customer in customers:
            customer["reminder"] = reminders.get(customer["id"])
        return {"items": items, "customers": customers, "orders": orders, "jobs": jobs,
                "alerts": stored_alerts, "sales": sales(db), "inbox": inbox, "restock": restock_message(db, shop)}


@app.post("/api/owner/orders/{order_id}/paid")
def mark_paid(order_id: int, x_owner_token: str | None = Header(default=None)):
    authorize_owner(x_owner_token)
    with connection(write=True) as db:
        if not db.execute("UPDATE orders SET paid=coalesce(paid, CURRENT_TIMESTAMP) WHERE id=?", (order_id,)).rowcount:
            raise HTTPException(404, "Order not found.")
    return {"status": "paid"}
