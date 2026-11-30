import json
import os
import re
import unicodedata
from difflib import SequenceMatcher
from urllib.parse import urlencode

from urllib.parse import quote

from .db import LOCAL_NAMES
from .nlu import aliases, decimal, quantity, stock_qty

LANGUAGES = {"en": "English", "hi": "Hindi", "ta": "Tamil", "mr": "Marathi"}
PHRASES = {
    "cancelled": {"en": "Draft cancelled. Send a new voice note when ready.",
                  "hi": "Order cancel kar diya. Jab chahein naya voice note bhejiye.",
                  "ta": "ஆர்டர் ரத்து செய்யப்பட்டது. தயாரானதும் புதிய குரல் செய்தி அனுப்புங்கள்.",
                  "mr": "ऑर्डर रद्द केली. तयार झाल्यावर नवीन व्हॉइस नोट पाठवा."},
    "finish": {"en": "Say confirm or cancel to finish this draft.",
               "hi": "Is order ke liye haan ya cancel boliye.",
               "ta": "இந்த ஆர்டருக்கு ஆம் அல்லது வேண்டாம் என்று சொல்லுங்கள்.",
               "mr": "या ऑर्डरसाठी होय किंवा नको सांगा."},
    "unclear": {"en": "I didn't catch a command. Try a product and quantity.",
                "hi": "Samajh nahi aaya. Saaman aur maatra boliye, jaise “2 kilo aata”.",
                "ta": "புரியவில்லை. பொருளும் அளவும் சொல்லுங்கள், உதா. “ரெண்டு கிலோ அரிசி”.",
                "mr": "समजले नाही. वस्तू आणि प्रमाण सांगा, उदा. “दोन किलो तांदूळ”."},
    "no_previous": {"en": "No previous order found. What would you like?",
                    "hi": "Pichhla order nahi mila. Kya chahiye?",
                    "ta": "முந்தைய ஆர்டர் இல்லை. என்ன வேண்டும்?",
                    "mr": "मागची ऑर्डर सापडली नाही. काय हवे?"},
    "short": {"en": "Only {left} of {name} available.{alt} Send your revised order.",
              "hi": "{name} sirf {left} bacha hai.{alt} Naya order bhejiye.",
              "ta": "{name} {left} மட்டுமே உள்ளது.{alt} திருத்திய ஆர்டரை அனுப்புங்கள்.",
              "mr": "{name} फक्त {left} शिल्लक आहे.{alt} सुधारित ऑर्डर पाठवा."},
    "alt": {"en": " Available in the same unit: {names}.", "hi": " Iski jagah le sakte hain: {names}.",
            "ta": " இவை கிடைக்கும்: {names}.", "mr": " हे उपलब्ध आहे: {names}."},
    "summary": {"en": "{customer} ordered {goods}. Total {total}.",
                "hi": "{customer} ne {goods} manga hai. Kul {rupees} rupaye.",
                "ta": "{customer} {goods} ஆர்டர் செய்தார். மொத்தம் {total}.",
                "mr": "{customer} यांनी {goods} मागवले. एकूण {total}."},
    "reminder": {"en": "Hello {name}, a gentle reminder from {shop}: {total} is pending on your account. "
                       "Please pay when convenient. Thank you!",
                 "hi": "Namaste {name}, {shop} se yaad dilana tha ki aapke khate mein {rupees} rupaye baaki hain. "
                       "Suvidha anusaar bhugtan kar dijiye. Dhanyavaad!",
                 "ta": "வணக்கம் {name}, {shop} இலிருந்து ஒரு நினைவூட்டல்: உங்கள் கணக்கில் {total} நிலுவையில் உள்ளது. "
                       "வசதியான நேரத்தில் செலுத்தவும். நன்றி!",
                 "mr": "नमस्कार {name}, {shop} कडून आठवण: तुमच्या खात्यावर {total} बाकी आहे. "
                       "सोयीनुसार भरणा करा. धन्यवाद!"},
}


def owner_language():
    return os.getenv("MUNIM_OWNER_LANGUAGE", "hi").strip() or "hi"


def say(key, language, **values):
    return PHRASES[key].get(language, PHRASES[key]["en"]).format(**values)


def local_name(item, language):
    return LOCAL_NAMES.get(language, {}).get(item["id"], item["name"])


def whatsapp(text, phone=None):
    digits = "".join(char for char in phone or "" if char.isdigit())
    return f"https://wa.me/{digits}?text={quote(text)}"


def money(paise):
    return f"₹{paise / 100:,.2f}"


def show_qty(qty, unit):
    return f"{qty / 1000:g} {unit}"


def line_total(qty, price):
    return (qty * price + 500) // 1000


def product_key(value):
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold()
                   if unicodedata.category(char)[0] in "LMN")


def catalog_item(spoken, items):
    key = product_key(spoken)
    matches = [item for item in items.values() if key and any(key == product_key(alias) for alias in aliases(item))]
    return matches[0] if len(matches) == 1 else None


def alerts(db):
    sql = """
    WITH moving AS (
        SELECT item, SUM(qty) AS sold FROM order_items JOIN orders ON orders.id=order_id
        WHERE orders.created >= datetime('now','-7 days') GROUP BY item
    )
    SELECT items.*, max(floor, coalesce((sold * 3 + 6) / 7, 0)) AS threshold
    FROM items LEFT JOIN moving ON item=id
    ORDER BY name
    """
    result = []
    for item in db.execute(sql):
        if item["stock"] <= item["threshold"]:
            suggested = max(1000, item["threshold"] * 2 - item["stock"])
            suggested = (suggested + 999) // 1000 * 1000
            result.append(dict(item=item["id"], name=item["name"], kind="Low stock",
                               detail=f'{show_qty(item["stock"], item["unit"])} left',
                               reorder=show_qty(suggested, item["unit"])))
        if item["expiry"] and item["expiry"] <= db.execute("SELECT date('now','+7 days')").fetchone()[0]:
            result.append(dict(item=item["id"], name=item["name"], kind="Expiry",
                               detail=f'Expiry {item["expiry"]}'))
    return result


def sales(db):
    totals = db.execute("""
        SELECT coalesce(sum(CASE WHEN created >= datetime('now','-7 days') THEN total END),0) AS current,
               coalesce(sum(CASE WHEN created < datetime('now','-7 days') THEN total END),0) AS previous,
               count(CASE WHEN created >= datetime('now','-7 days') THEN 1 END) AS orders
        FROM orders WHERE created >= datetime('now','-14 days')
    """).fetchone()
    top = [dict(row) for row in db.execute("""
        SELECT items.name, count(*) AS orders, sum((qty * order_items.price + 500) / 1000) AS revenue
        FROM order_items JOIN items ON items.id=item JOIN orders ON orders.id=order_id
        WHERE orders.created >= datetime('now','-7 days')
        GROUP BY item ORDER BY orders DESC, revenue DESC, items.name LIMIT 3
    """)]
    return {**dict(totals), "top": top}


def bill(order_id, customer, lines, shop, upi):
    total = sum(line["subtotal"] for line in lines)
    url = "upi://pay?" + urlencode({
        "pa": upi, "pn": shop, "am": f"{total / 100:.2f}", "cu": "INR", "tn": f"Munim {order_id}",
    }) if upi and total else None
    return dict(id=order_id, customer=customer, lines=lines, total=total, upi=url)


def refresh_bill_qr(receipt, session_id):
    if receipt.get("upi"):
        receipt["qr"] = f'/api/sessions/{session_id}/bills/{receipt["id"]}/qr'


def outcome(text, language="en", **extra):
    return {"reply": text, "language": language, **extra}


def draft_order(lines, items, language, large_ack=False):
    unique = {}
    for line in lines:
        key, qty = line["item"], line["qty"]
        unique[key] = unique.get(key, 0) + qty
    normalized = [{"item": key, "qty": qty} for key, qty in unique.items()]
    for key, qty in unique.items():
        item = items[key]
        if qty > 50_000 and not large_ack:
            pending = dict(stage="large", lines=normalized, language=language)
            return pending, outcome(f'Please double-check {show_qty(qty, item["unit"])} of {item["name"]}. Is that right?',
                                    actions=["confirm", "cancel"], language=language)
        if qty > item["stock"]:
            alternatives = [local_name(other, language) for other in items.values()
                            if other["id"] != key and other["unit"] == item["unit"] and other["stock"] >= qty][:2]
            suffix = say("alt", language, names=", ".join(alternatives)) if alternatives else ""
            return None, outcome(say("short", language, left=show_qty(item["stock"], item["unit"]),
                                     name=local_name(item, language), alt=suffix), language=language)
    summary = []
    for key, qty in unique.items():
        item = items[key]
        summary.append(dict(item=key, name=item["name"], quantity=show_qty(qty, item["unit"]),
                            qty=qty, price=item["price"], subtotal=line_total(qty, item["price"])))
    total = sum(row["subtotal"] for row in summary)
    readback = ", ".join(f'{row["quantity"]} {local_name(items[row["item"]], language)}' for row in summary)
    reply = f"{readback}. Total {money(total)}. Confirm?"
    if language == "hi":
        reply = f"{readback}. Kul {total / 100:g} rupaye. Confirm karein?"
    elif language == "ta":
        reply = f"{readback}. மொத்தம் {money(total)}. உறுதிப்படுத்தவா?"
    elif language == "mr":
        reply = f"{readback}. एकूण {money(total)}. पुष्टी करायची?"
    return dict(stage="order", lines=summary, language=language), outcome(
        reply, language, draft=summary, total=total, actions=["confirm", "cancel"])


def clarify(lines, items, language):
    index = next((i for i, line in enumerate(lines) if not line["item"] or not line["qty"]), None)
    if index is None:
        return draft_order(lines, items, language)
    line = lines[index]
    if not line["item"]:
        key = product_key(line["spoken"])
        ranked = sorted(
            [(max(SequenceMatcher(None, key, product_key(alias)).ratio() for alias in aliases(item)), item["id"])
             for item in items.values()], reverse=True
        )
        actions = [item_id for score, item_id in ranked if score >= .65][:4]
        question = f'I couldn’t match “{line["spoken"]}”.'
        if actions:
            question += f' Did you mean {" or ".join(items[item_id]["name"] for item_id in actions)}?'
        else:
            question += " Which product did you mean?"
            actions = list(items)
    else:
        item = items[line["item"]]
        name = local_name(item, language)
        if item["unit"] == "kg":
            question = {"hi": f"{name} 500 gram ya 1 kilo?", "ta": f"{name}: அரை கிலோவா, ஒரு கிலோவா?",
                        "mr": f"{name}: अर्धा किलो की एक किलो?"}.get(language, f"{name}: 500 gram or 1 kilo?")
            actions = ["500 g", "1 kg", "2 kg"]
        else:
            question = {"hi": f'{name} kitne {item["unit"]}?', "ta": f'{name} எத்தனை {item["unit"]}?',
                        "mr": f'{name} किती {item["unit"]}?'}.get(language, f'How many {item["unit"]} of {name}?')
            actions = [f'{n} {item["unit"]}' for n in (1, 2, 3)]
    return dict(stage="clarify", lines=lines, index=index, language=language, attempts=0), outcome(
        question, language, actions=[*actions, "cancel"],
        action_labels={key: items[key]["name"] for key in actions if key in items})


def order_lines(parsed, items):
    result = []
    for line in parsed.lines:
        item = catalog_item(line.spoken, items) if line.confidence >= .65 else None
        result.append(dict(item=item["id"] if item else None, spoken=line.spoken,
                           value=line.quantity, unit=line.unit,
                           qty=stock_qty(line.quantity, line.unit, item["unit"]) if item else None))
    return result


def order_placed(order_id, total, language):
    return {
        "hi": f"Order {order_id} ho gaya. Kul {total / 100:g} rupaye.",
        "ta": f"ஆர்டர் {order_id} உறுதியானது. மொத்தம் {money(total)}.",
        "mr": f"ऑर्डर {order_id} निश्चित झाली. एकूण {money(total)}.",
    }.get(language, f"Order #{order_id} confirmed. Total {money(total)}.")


def place_order(db, customer_id, lines, shop, upi):
    """Write the order and decrement stock. Callers must have checked stock and prices."""
    total = sum(row["subtotal"] for row in lines)
    customer = db.execute("SELECT name,phone FROM customers WHERE id=?", (customer_id,)).fetchone()
    order_id = db.execute("INSERT INTO orders(customer,total) VALUES(?,?)", (customer_id, total)).lastrowid
    for row in lines:
        db.execute("UPDATE items SET stock=stock-? WHERE id=?", (row["qty"], row["item"]))
        db.execute("INSERT INTO order_items VALUES(?,?,?,?)", (order_id, row["item"], row["qty"], row["price"]))
    receipt = bill(order_id, customer["name"], lines, shop, upi)
    receipt["customer_phone"] = customer["phone"]
    return receipt


def order_summary(customer, lines, items, language):
    goods = ", ".join(f'{show_qty(row["qty"], items[row["item"]]["unit"])} {local_name(items[row["item"]], language)}'
                      for row in lines if row["item"] in items)
    total = sum(row["subtotal"] for row in lines)
    return say("summary", language, customer=customer, goods=goods, total=money(total), rupees=f"{total / 100:g}")


def dues(db):
    return [dict(row) for row in db.execute("""
        SELECT customers.id, name, phone, coalesce(language,'hi') AS language, sum(amount) AS due
        FROM customers JOIN ledger ON ledger.customer=customers.id GROUP BY customers.id HAVING due > 0
        ORDER BY due DESC""")]


def reminder(person, shop, upi):
    text = say("reminder", person["language"], name=person["name"], shop=shop, total=money(person["due"]),
               rupees=f'{person["due"] / 100:g}')
    if upi:
        text += "\n" + bill(0, "", [{"subtotal": person["due"]}], shop, upi)["upi"].replace("Munim+0", "Udhaar")
    return dict(label=f'{person["name"]} · {money(person["due"])} · {LANGUAGES.get(person["language"], "")}',
                text=text, language=person["language"], whatsapp=whatsapp(text, person["phone"]))


def restock_message(db, shop):
    rows = [row for row in alerts(db) if row["kind"] == "Low stock"]
    if not rows:
        return None
    text = f"Namaste, {shop} ke liye yeh maal bhej dijiye:\n" + "\n".join(
        f'• {row["name"]}: {row["reorder"]}' for row in rows)
    return dict(label="Restock list for supplier", text=text, language="hi",
                whatsapp=whatsapp(text, os.getenv("MUNIM_SUPPLIER_PHONE")))


def order_bill(db, order_id, shop, upi):
    """Rebuild the receipt for a saved order."""
    order = db.execute("""SELECT orders.total, orders.paid, name, phone FROM orders JOIN customers ON customers.id=customer
                          WHERE orders.id=?""", (order_id,)).fetchone()
    lines = [dict(item=row["item"], name=row["name"], qty=row["qty"], price=row["price"],
                  quantity=show_qty(row["qty"], row["unit"]), subtotal=line_total(row["qty"], row["price"]))
             for row in db.execute("""SELECT item, name, unit, qty, order_items.price FROM order_items
                                      JOIN items ON items.id=item WHERE order_id=?""", (order_id,))]
    receipt = bill(order_id, order["name"], lines, shop, upi)
    receipt.update(customer_phone=order["phone"], paid=order["paid"])
    return receipt


def reprice(lines, items):
    """Current prices and stock for requested lines, plus anything the shop must resolve first."""
    current, problems = [], []
    for row in lines:
        item = items.get(row["item"])
        if item is None:
            problems.append(f'{row["name"]} is no longer sold')
            continue
        current.append({**row, "price": item["price"], "subtotal": line_total(row["qty"], item["price"])})
        if row["qty"] > item["stock"]:
            problems.append(f'only {show_qty(item["stock"], item["unit"])} of {item["name"]} left')
        elif item["price"] != row["price"]:
            problems.append(f'{item["name"]} price changed to {money(item["price"])}')
    return current, problems


def heard(db, session_id):
    """What the customer said in this conversation, for the shopkeeper's inbox."""
    said = [json.loads(row["response"]).get("transcript", "") for row in db.execute(
        "SELECT response FROM turns WHERE session=? ORDER BY rowid DESC LIMIT 8", (session_id,))]
    return [text for text in reversed(said) if text and text.casefold() not in {"confirm", "cancel"}]


def apply_order(db, session, pending, items, shop, upi):
    lines = pending["lines"]
    language = pending["language"]
    if any(row["price"] != items[row["item"]]["price"] or row["qty"] > items[row["item"]]["stock"] for row in lines):
        return draft_order(lines, items, language, large_ack=True)
    total = sum(row["subtotal"] for row in lines)
    db.execute("UPDATE customers SET language=? WHERE id=?", (language, session["customer"]))
    if session["role"] == "customer":
        # Remote voice notes wait for the shopkeeper's one-tap acceptance before any stock moves.
        request_id = db.execute(
            "INSERT INTO requests(session,customer,lines,total,language,heard) VALUES(?,?,?,?,?,?)",
            (session["id"], session["customer"], json.dumps(lines), total, language,
             json.dumps(heard(db, session["id"]), ensure_ascii=False))).lastrowid
        reply = {
            "hi": f"Order dukaan ko bhej diya. Kul {total / 100:g} rupaye. Confirm hote hi bill yahin aa jayega.",
            "ta": f"ஆர்டர் கடைக்கு அனுப்பப்பட்டது. மொத்தம் {money(total)}. உறுதியானதும் பில் இங்கே வரும்.",
            "mr": f"ऑर्डर दुकानाला पाठवली. एकूण {money(total)}. निश्चित होताच बिल इथे येईल.",
        }.get(language, f"Order sent to the shop. Total {money(total)}. Your bill appears here once they accept it.")
        return None, outcome(reply, language, request=request_id)
    receipt = place_order(db, session["customer"], lines, shop, upi)
    return None, outcome(order_placed(receipt["id"], total, language), language, bill=receipt)


def owner_draft(db, session, parsed, items):
    intent = parsed.intent
    language = parsed.language
    pending = dict(stage="owner", intent=intent, language=language)
    amount = decimal(parsed.amount)
    if intent in {"payment", "credit"} and amount is not None and amount * 100 == int(amount * 100):
        people = [row for row in db.execute("SELECT * FROM customers")
                  if parsed.customer.strip().casefold() in {row["name"].casefold(), row["id"]}]
        person = next((row for row in people if row["id"] == session["customer"]), None)
        if person or len(people) == 1:
            person = person or people[0]
            pending.update(customer=person["id"], amount=int(amount * 100))
            action = "payment" if intent == "payment" else "credit sale"
            return pending, outcome(f'Record a {money(pending["amount"])} {action} for {person["name"]}?',
                                    language, actions=["confirm", "cancel"])
    if intent in {"stock", "price"} and len(parsed.lines) == 1:
        line = parsed.lines[0]
        item = catalog_item(line.spoken, items) if line.confidence >= .65 else None
        if item and intent == "stock" and (qty := stock_qty(line.quantity, line.unit, item["unit"])):
            pending.update(item=item["id"], amount=qty)
            return pending, outcome(f'Add {show_qty(qty, item["unit"])} to {item["name"]} stock?',
                                    language, actions=["confirm", "cancel"])
        price = decimal(line.quantity) or amount
        if item and intent == "price" and price and price * 100 == int(price * 100):
            pending.update(item=item["id"], amount=int(price * 100))
            return pending, outcome(f'Set {item["name"]} to {money(pending["amount"])} per {item["unit"]}?',
                                    language, actions=["confirm", "cancel"])
    if intent == "job" and amount and amount * 100 == int(amount * 100):
        if re.fullmatch(r"[A-Z0-9-]{4,16}", parsed.vehicle.upper()) and parsed.complaint.strip():
            pending.update(customer=session["customer"], vehicle=parsed.vehicle.upper(),
                           complaint=parsed.complaint, amount=int(amount * 100))
            return pending, outcome(
                f'{pending["vehicle"]}: {pending["complaint"]}. Estimate {money(pending["amount"])}. Save job card?',
                language, actions=["confirm", "cancel"])
    return None, outcome("Please repeat the customer or product and the exact amount.", language)


def apply_owner(db, pending):
    intent, amount, language = pending["intent"], pending["amount"], pending["language"]
    if intent in {"payment", "credit"}:
        customer = pending["customer"]
        balance = db.execute("SELECT coalesce(sum(amount),0) FROM ledger WHERE customer=?", (customer,)).fetchone()[0]
        if intent == "payment" and amount > balance:
            return outcome(f"The payment exceeds the current balance of {money(balance)}.", language)
        delta = -amount if intent == "payment" else amount
        db.execute("INSERT INTO ledger(customer,amount,note) VALUES(?,?,?)", (customer, delta, intent))
        return outcome(f"Entry saved. Outstanding balance {money(balance + delta)}.", language)
    if intent == "stock":
        db.execute("UPDATE items SET stock=stock+? WHERE id=?", (amount, pending["item"]))
        return outcome("Stock updated.", language)
    if intent == "price":
        db.execute("UPDATE items SET price=? WHERE id=?", (amount, pending["item"]))
        return outcome("Price updated.", language)
    job_id = db.execute("INSERT INTO jobs(customer,vehicle,complaint,estimate) VALUES(?,?,?,?)",
                        (pending["customer"], pending["vehicle"], pending["complaint"], amount)).lastrowid
    return outcome(f"Job card #{job_id} saved.", language)


QUERIES = {"sales", "restock", "balance", "stockcheck", "remind"}


def answer_query(db, session, parsed, items, shop="", upi=""):
    intent, lang = parsed.intent, parsed.language
    if intent == "remind":
        name = " ".join(parsed.customer.casefold().split())
        owing = dues(db)
        chosen = owing if name in {"", "*"} else [row for row in owing if name in {row["name"].casefold(), row["id"]}]
        if not chosen:
            person = next((row for row in db.execute("SELECT name FROM customers") if name == row["name"].casefold()), None)
            return outcome(f'{person["name"]} has nothing due.' if person else
                           "No customer with dues matched. Say the name, or “sabko reminder bhejo”.", lang)
        shares = [reminder(person, shop, upi) for person in chosen]
        names = ", ".join(person["name"] for person in chosen)
        if lang == "hi":
            return outcome(f"{names} ke liye reminder taiyaar hai, unki bhasha mein. WhatsApp par bhejne ke liye tap "
                           "kijiye.", lang, shares=shares)
        return outcome(f"Reminder ready for {names}, written in each customer’s language. Tap to send it on WhatsApp "
                       "or play it aloud.", lang, shares=shares)
    if intent == "sales":
        report = sales(db)
        top = ", ".join(row["name"] for row in report["top"]) or "no items yet"
        return outcome(f'{report["orders"]} orders this week, {money(report["current"])} in sales. '
                       f'Top items: {top}. Last week: {money(report["previous"])}.', lang)
    if intent == "restock":
        rows = [f'{row["name"]}: {row["reorder"]}' for row in alerts(db) if row["kind"] == "Low stock"]
        share = restock_message(db, shop)
        return outcome("Restock " + ", ".join(rows) if rows else "No items need restocking.", lang,
                       **({"shares": [share]} if share else {}))
    if intent == "balance":
        name = " ".join(parsed.customer.casefold().split())
        people = [row for row in db.execute("SELECT * FROM customers")
                  if name and name in {row["name"].casefold(), row["id"]}]
        if not name and session["customer"]:
            people = db.execute("SELECT * FROM customers WHERE id=?", (session["customer"],)).fetchall()
        if len(people) != 1:
            return outcome("Which customer? Say their name, for example “Sharma ji ka balance”.", lang)
        person = people[0]
        due = db.execute("SELECT coalesce(sum(amount),0) FROM ledger WHERE customer=?", (person["id"],)).fetchone()[0]
        if lang == "hi":
            return outcome(f'{person["name"]} ka baaki {due / 100:g} rupaye hai.' if due > 0
                           else f'{person["name"]} ka koi baaki nahi hai.', lang)
        return outcome(f'{person["name"]} owes {money(due)}.' if due > 0
                       else f'{person["name"]} has no dues.', lang)
    found = [item for line in parsed.lines if (item := catalog_item(line.spoken, items))]
    if not found:
        return outcome("Which product? For example “chawal kitna bacha hai”.", lang)
    if lang == "hi":
        return outcome(" ".join(f'{item["aliases"].split("|")[0]} {show_qty(item["stock"], item["unit"])} bacha hai, '
                                f'{item["price"] / 100:g} rupaye per {item["unit"]}.' for item in found), lang)
    return outcome(" ".join(f'{item["name"]}: {show_qty(item["stock"], item["unit"])} in stock at '
                            f'{money(item["price"])} per {item["unit"]}.' for item in found), lang)


def advance(db, session, pending, parsed, text, items, shop, upi):
    intent, lang = parsed.intent, parsed.language
    if session["customer"] is None and intent in {"order", "repeat", "job"}:
        return pending, outcome("Start a new order and enter the customer’s name and phone first.", lang)
    if intent == "reject":
        return None, outcome(say("cancelled", pending["language"] if pending else lang), lang)
    if intent == "balance" and session["role"] == "customer" and session["customer"]:
        parsed.customer = ""  # customers may only ask about their own account
    if intent in QUERIES and (session["role"] == "owner" or intent == "balance" and session["customer"]) and (
            not pending or pending["stage"] != "clarify"):
        # Answer without discarding an open draft; keep its buttons on screen.
        result = answer_query(db, session, parsed, items, shop, upi)
        if pending:
            result["actions"] = ["confirm", "cancel"]
        return pending, result
    if pending:
        lang = pending["language"]
        stage = pending["stage"]
        if intent == "confirm":
            if stage == "order":
                return apply_order(db, session, pending, items, shop, upi)
            if stage == "owner":
                return None, apply_owner(db, pending)
            if stage == "large":
                return draft_order(pending["lines"], items, lang, large_ack=True)
        if stage == "clarify":
            index = pending["index"]
            line = pending["lines"][index]
            if line["item"]:
                item = items[line["item"]]
                value, unit = quantity(text)
                if not value and len(parsed.lines) == 1 and parsed.lines[0].confidence >= .65:
                    candidate = parsed.lines[0]
                    if candidate.spoken.strip().casefold() in aliases(item):
                        value, unit = candidate.quantity, candidate.unit
                line["qty"] = stock_qty(value, unit, item["unit"])
            elif item := catalog_item(text, items):
                line["item"] = item["id"]
                line["qty"] = stock_qty(line["value"], line["unit"], item["unit"])
                return clarify(pending["lines"], items, lang)
            if line["qty"]:
                return clarify(pending["lines"], items, lang)
            attempts = pending["attempts"] + 1
            pending, reply = clarify(pending["lines"], items, lang)
            pending["attempts"] = attempts
            if attempts >= 2:
                reply["reply"] = "Tap a product or quantity below, or cancel and start again."
            return pending, reply
        if stage == "order" and intent == "order":
            return clarify(order_lines(parsed, items), items, parsed.language) if parsed.lines else (
                pending, outcome("Please give the complete corrected order.", lang, actions=["confirm", "cancel"]))
        return pending, outcome(say("finish", lang), lang, actions=["confirm", "cancel"])
    if intent == "order" and parsed.lines:
        return clarify(order_lines(parsed, items), items, lang)
    if intent == "repeat":
        rows = [dict(row) for row in db.execute("""
            SELECT item, qty FROM order_items WHERE order_id =
            (SELECT id FROM orders WHERE customer=? ORDER BY id DESC LIMIT 1)""", (session["customer"],))]
        if rows:
            return draft_order(rows, items, lang)
        return None, outcome(say("no_previous", lang), lang)
    if session["role"] == "owner" and intent in {"payment", "credit", "stock", "price", "job"}:
        return owner_draft(db, session, parsed, items)
    return None, outcome(say("unclear", lang), lang)
