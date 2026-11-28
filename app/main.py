import io
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID

import httpx
import qrcode
from apscheduler.schedulers.background import BackgroundScheduler
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from qrcode.image.svg import SvgPathImage
from starlette.concurrency import run_in_threadpool

from .audio import normalize, transcribe
from .db import catalog, connection, initialize
from .logic import advance, alerts, outcome, sales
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
}


def demo():
    return os.getenv("MUNIM_DEMO", "1") == "1"


def settings():
    return (os.getenv("MUNIM_SHOP_NAME", "Munim General Store"),
            "" if demo() else os.getenv("MUNIM_UPI_ID", "").strip())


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
    if not demo():
        for key in ("WISPR_API_KEY", "GEMINI_API_KEY", "MUNIM_OWNER_TOKEN"):
            if not os.getenv(key, "").strip():
                raise RuntimeError(f"{key} is required in live mode.")
        if len(os.environ["MUNIM_OWNER_TOKEN"]) < 24:
            raise RuntimeError("MUNIM_OWNER_TOKEN must be at least 24 characters.")
    initialize()
    maintenance()
    scheduler = BackgroundScheduler(timezone="Asia/Kolkata")
    scheduler.add_job(maintenance, "interval", minutes=5, coalesce=True, max_instances=1)
    scheduler.start()
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            app.state.http = client
            yield
    finally:
        scheduler.shutdown(wait=True)


app = FastAPI(title="Munim", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=STATIC, check_dir=False), name="assets")


class SessionInput(BaseModel):
    role: Literal["customer", "owner"] = "customer"
    customer: Literal["sharma", "meena", "arun"] = "sharma"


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
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    with connection() as db:
        db.execute("SELECT 1 FROM items LIMIT 1").fetchone()
    return {"status": "ok"}


@app.get("/api/config")
def config():
    return {"demo": demo(), "shop": settings()[0], "samples": SAMPLES if demo() else {}}


@app.post("/api/sessions", status_code=201)
def new_session(body: SessionInput, x_owner_token: str | None = Header(default=None)):
    if body.role == "owner":
        authorize_owner(x_owner_token)
    key = secrets.token_urlsafe(24)
    customer = body.customer
    with connection(write=True) as db:
        if not demo() and body.role == "customer":
            customer = "guest-" + secrets.token_hex(12)
            db.execute("INSERT INTO customers VALUES(?, 'Guest')", (customer,))
        db.execute("INSERT INTO sessions(id,role,customer) VALUES(?,?,?)", (key, body.role, customer))
    return {"id": key}


async def handle_turn(request, session_id, request_id, text, *, action=False):
    with connection() as db:
        session = get_session(db, session_id)
        if cached := previous_turn(db, session_id, request_id):
            return cached
        pending_at_parse = session["pending"]
        pending = json.loads(pending_at_parse) if pending_at_parse else None
        items = catalog(db)
    text = text.strip()[:800]
    parsed = local_parse(text, items)
    if not demo() and text and not action and parsed.intent not in {"confirm", "reject"}:
        try:
            parsed = await gemini(request.app.state.http, os.environ["GEMINI_API_KEY"],
                                  os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"), text, items, pending)
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError, ValidationError):
            raise HTTPException(502, "Understanding service unavailable. Try the voice note again.") from None
        if parsed.intent in {"confirm", "reject"}:
            parsed.intent = "unknown"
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
        if result.get("bill") and result["bill"]["upi"]:
            result["bill"]["qr"] = f'/api/sessions/{session_id}/bills/{result["bill"]["id"]}/qr'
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
    if not demo():
        raise HTTPException(403, "Use a voice note in live mode.")
    if body.sample and body.sample not in SAMPLES:
        raise HTTPException(404, "Unknown sample.")
    return await handle_turn(request, session_id, str(body.request_id),
                             SAMPLES.get(body.sample, body.text))


@app.post("/api/sessions/{session_id}/audio/{request_id}")
async def audio(session_id: str, request_id: UUID, request: Request):
    if demo():
        raise HTTPException(403, "Choose a sample in demo mode.")
    with connection() as db:
        get_session(db, session_id)
        if cached := previous_turn(db, session_id, str(request_id)):
            return cached
        glossary = sorted({term for item in catalog(db).values() for term in aliases(item)})[:120]
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 8 * 1024 * 1024:
            raise HTTPException(413, "Keep the recording below 8 MB.")
        raw.extend(chunk)
    try:
        wav = await run_in_threadpool(normalize, raw)
        text = await transcribe(request.app.state.http, os.environ["WISPR_API_KEY"], wav, glossary)
    except ValueError:
        text = ""
    except (httpx.HTTPError, KeyError, TypeError, RuntimeError):
        raise HTTPException(502, "Transcription unavailable. Try again shortly.") from None
    return await handle_turn(request, session_id, str(request_id), text)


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
            SELECT customers.id, customers.name,
              (SELECT count(*) FROM orders WHERE customer=customers.id) AS orders,
              (SELECT coalesce(sum(amount),0) FROM ledger WHERE customer=customers.id) AS balance
            FROM customers ORDER BY name LIMIT 100""")]
        orders = [dict(row) for row in db.execute("""
            SELECT orders.id, name AS customer,total,created FROM orders JOIN customers ON customer=customers.id
            ORDER BY orders.id DESC LIMIT 15""")]
        jobs = [dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 15")]
        stored_alerts = [json.loads(row["detail"]) for row in db.execute("SELECT detail FROM alerts ORDER BY kind,item")]
        return {"items": items, "customers": customers, "orders": orders, "jobs": jobs,
                "alerts": stored_alerts, "sales": sales(db)}
