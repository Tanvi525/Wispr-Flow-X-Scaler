import io
import json
import os
import re
import secrets
import threading
import time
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

from .db import catalog, connection, database_path, initialize, sandbox, sandbox_folder
from .logic import advance, alerts, bill, outcome, sales
from .nlu import CONTROL, gemini, local_parse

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
SANDBOX_COOKIE = "munim_sandbox"
SANDBOX_HOURS = 24
SANDBOX_LIMIT = 300
sandbox_lock = threading.RLock()
ready_sandboxes = set()


def demo():
    return os.getenv("MUNIM_DEMO", "1") == "1"


def settings():
    return (os.getenv("MUNIM_SHOP_NAME", "Munim General Store"),
            "" if demo() else os.getenv("MUNIM_UPI_ID", "").strip())


def refresh_alerts(db):
    db.execute("DELETE FROM alerts")
    db.executemany("INSERT INTO alerts VALUES(?,?,?)",
                   [(row["item"], row["kind"], json.dumps(row)) for row in alerts(db)])


def remove_database(path):
    ready_sandboxes.discard(path)
    for suffix in ("", "-wal", "-shm"):
        try:
            path.with_name(path.name + suffix).unlink(missing_ok=True)
        except OSError:
            pass  # Still open; the next sweep removes it.


def prune_sandboxes(keep=SANDBOX_LIMIT):
    """Delete idle demo shops, and the oldest ones beyond the cap."""
    files = []
    for path in sandbox_folder().glob("*.sqlite3"):
        try:
            files.append((path.stat().st_mtime, path))
        except OSError:
            pass
    cutoff = time.time() - SANDBOX_HOURS * 3600
    for position, (touched, path) in enumerate(sorted(files, reverse=True)):
        if position >= keep or touched < cutoff:
            remove_database(path)


def open_sandbox():
    """Create this demo visitor's private shop on first use, and keep it alive while used."""
    path = database_path()
    with sandbox_lock:
        if path not in ready_sandboxes or not path.exists():
            if not path.exists():
                prune_sandboxes(SANDBOX_LIMIT - 1)
            initialize()
            with connection(write=True) as db:
                refresh_alerts(db)
            ready_sandboxes.add(path)
        os.utime(path)


def maintenance():
    with connection(write=True) as db:
        db.execute("DELETE FROM sessions WHERE touched < datetime('now','-7 days')")
        refresh_alerts(db)
    with sandbox_lock:
        prune_sandboxes()


@asynccontextmanager
async def lifespan(app):
    live = not demo()
    if live:
        for key in ("GOOGLE_APPLICATION_CREDENTIALS", "MUNIM_OWNER_TOKEN"):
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


@app.middleware("http")
async def demo_sandbox(request: Request, call_next):
    path = request.url.path
    if not demo() or not path.startswith("/api/") or path == "/api/health":
        return await call_next(request)
    key = request.cookies.get(SANDBOX_COOKIE, "")
    fresh = not re.fullmatch(r"[0-9a-f]{32}", key)
    if fresh:
        key = secrets.token_hex(16)
    token = sandbox.set(key)
    try:
        await run_in_threadpool(open_sandbox)
        response = await call_next(request)
    finally:
        sandbox.reset(token)
    if fresh:
        secure = "https" in {request.url.scheme, request.headers.get("x-forwarded-proto")}
        response.set_cookie(SANDBOX_COOKIE, key, max_age=SANDBOX_HOURS * 3600,
                            httponly=True, samesite="lax", secure=secure)
    return response


class ContactInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    phone: str = Field(min_length=7, max_length=30)


class SessionInput(BaseModel):
    role: Literal["customer", "owner"] = "customer"
    customer: str | None = Field(default="walkin", max_length=64)
    contact: ContactInput | None = None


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
        "demo": demo(),
        "gemini_model": None if demo() else os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "shop": settings()[0], "samples": SAMPLES if demo() else {},
    }


@app.post("/api/demo/reset")
def reset_demo():
    if not demo():
        raise HTTPException(403, "Reset is available in demo mode only.")
    with sandbox_lock:
        remove_database(database_path())
        open_sandbox()
    return {"status": "reset"}


@app.post("/api/sessions", status_code=201)
def new_session(body: SessionInput, x_owner_token: str | None = Header(default=None)):
    # Every session can spend Gemini credits and change stock, so live mode always needs the token.
    authorize_owner(x_owner_token)
    key = secrets.token_urlsafe(24)
    customer = body.customer
    contact = None
    if body.contact:
        if body.role != "owner":
            raise HTTPException(403, "Unlock the shop to register a customer.")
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
        elif customer is not None and not db.execute("SELECT 1 FROM customers WHERE id=?", (customer,)).fetchone():
            raise HTTPException(404, "Unknown customer.")
        db.execute("INSERT INTO sessions(id,role,customer) VALUES(?,?,?)", (key, body.role, customer))
    return {"id": key, "customer": customer, "contact": contact}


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
    processed_by = "Munim"
    if not demo() and text and not action and parsed.intent not in CONTROL:
        try:
            parsed = await gemini(request.app.state.vertex,
                                  os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"), text, items, pending)
            processed_by = "Gemini"
        except (errors.APIError, GoogleAuthError, httpx.HTTPError, httpx2.HTTPError, TypeError, ValueError):
            raise HTTPException(502, "Vertex AI couldn't process this turn. Check the project access and model ID.") from None
        if parsed.intent in CONTROL:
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
            if attempts == 2:
                result = outcome("Tap a product below, or try again.", actions=[*fresh_items, "cancel"],
                                 action_labels={key: item["name"] for key, item in fresh_items.items()})
        else:
            active = pending if pending and pending["stage"] != "retry" else None
            new_pending, result = advance(db, session, active, parsed, text, fresh_items, *settings())
        if (new_pending and new_pending["stage"] == "order" and session["role"] == "owner"
                and session["customer"] not in {None, "walkin"}):
            result["actions"] = ["confirm", "udhaar", "cancel"]
        # The counter uses the stage to move a conversation to the desk it belongs on.
        result["stage"] = new_pending["stage"] if new_pending else None
        result["transcript"] = text
        result["processed_by"] = processed_by
        receipt = result.get("bill")
        if receipt and not receipt["credit"] and (receipt["upi"] or demo()):
            receipt["qr"] = f'/api/sessions/{session_id}/bills/{receipt["id"]}/qr'
            receipt["sample_qr"] = demo()
        db.execute("UPDATE sessions SET pending=?,touched=CURRENT_TIMESTAMP WHERE id=?",
                   (json.dumps(new_pending) if new_pending else None, session_id))
        db.execute("INSERT INTO turns VALUES(?,?,?)", (session_id, request_id, json.dumps(result)))
        if receipt or pending and pending["stage"] == "owner" and parsed.intent == "confirm":
            refresh_alerts(db)
    return result


def allowed_action(action, pending, session, items):
    stage = pending["stage"]
    if action in {"confirm", "cancel"} or stage == "clarify":
        return True
    if stage == "retry":
        return pending["attempts"] == 2 and action in items
    if action == "udhaar":
        return stage == "order" and session["role"] == "owner"
    verb, _, key = action.partition(":")
    return verb == "remove" and stage == "order" and key in items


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
            if not allowed_action(body.action, json.loads(session["pending"]), session, catalog(db)):
                raise HTTPException(422, "Choose one of the offered actions.")
        return await handle_turn(request, session_id, str(body.request_id),
                                 body.action.replace(":", " "), action=True)
    if body.sample:
        if not demo():
            raise HTTPException(403, "Samples are available in demo mode only.")
        if body.sample not in SAMPLES:
            raise HTTPException(404, "Unknown sample.")
    return await handle_turn(request, session_id, str(body.request_id),
                             SAMPLES.get(body.sample, body.text))


@app.get("/api/sessions/{session_id}/bills/{order_id}/qr")
def qr(session_id: str, order_id: int):
    shop, upi = settings()
    with connection() as db:
        session = get_session(db, session_id)
        order = db.execute("SELECT total FROM orders WHERE id=? AND customer=?",
                           (order_id, session["customer"])).fetchone()
    if not order or not order["total"] or not (upi or demo()):
        raise HTTPException(404, "Payment QR is unavailable.")
    # The demo code is deliberately plain text, so scanning it can never move money.
    content = (f"MUNIM DEMO - not a payment code. Bill {order_id}, Rs {order['total'] / 100:.2f}" if demo()
               else bill(order_id, "", [{"subtotal": order["total"]}], shop, upi)["upi"])
    output = io.BytesIO()
    qrcode.make(content, image_factory=SvgPathImage, box_size=6).save(output)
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
            FROM customers WHERE customers.id != 'walkin' ORDER BY name LIMIT 100""")]
        orders = [dict(row) for row in db.execute("""
            SELECT orders.id, name AS customer,total,created FROM orders JOIN customers ON customer=customers.id
            ORDER BY orders.id DESC LIMIT 15""")]
        jobs = [dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 15")]
        stored_alerts = [json.loads(row["detail"]) for row in db.execute("SELECT detail FROM alerts ORDER BY kind,item")]
        return {"items": items, "customers": customers, "orders": orders, "jobs": jobs,
                "alerts": stored_alerts, "sales": sales(db)}
