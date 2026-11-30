import re
import unicodedata
from difflib import SequenceMatcher
from urllib.parse import urlencode

from .nlu import QUANTITY, aliases, decimal, mentioned, quantity, stock_qty

# Only suggest a substitute a customer would plausibly accept.
SUBSTITUTES = [{"biscuits", "oreo", "parle-g", "good-day"}]
# Words that change an open draft.
REMOVE = r"\b(remove|delete|without|hata|hatao|hatado|nikal|nikalo|nikaal|cancel|mat)\b|हटा|निकाल|मत"
ADD = r"\b(add|also|extra|more|bhi)\b|^(aur|and)\b|^और|भी"
ONLY = r"\b(only|sirf|instead)\b|सिर्फ|केवल"
# A bare quantity such as "make it 3 kilo" may only be surrounded by these words.
CHANGE_WORDS = set("make it change to instead karo kar do kardo please no nahi nahin sirf only haan ok "
                   "करो कर दो नहीं".split())
QUESTIONS = {"stock_query", "price_query", "balance", "sales", "restock"}


def money(paise):
    return f"₹{paise / 100:,.2f}"


def show_qty(qty, unit):
    return f"{qty / 1000:g} {unit}"


def line_total(qty, price):
    return (qty * price + 500) // 1000


def say(language, english, hindi):
    return hindi if language == "hi" else english


def spoken_name(item):
    return item["aliases"].split("|")[0]


def product_key(value):
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold()
                   if unicodedata.category(char)[0] in "LMN")


def catalog_item(spoken, items):
    key = product_key(spoken)
    matches = [item for item in items.values() if key and any(key == product_key(alias) for alias in aliases(item))]
    return matches[0] if len(matches) == 1 else None


def plain_name(value):
    return re.sub(r"(['’]s|\s+ji)$", "", " ".join(value.casefold().split()))


def find_customers(db, name):
    wanted = plain_name(name or "")
    return [row for row in db.execute("SELECT * FROM customers WHERE id != 'walkin'")
            if wanted and wanted in {plain_name(row["name"]), row["id"]}]


def balance_of(db, customer):
    return db.execute("SELECT coalesce(sum(amount),0) FROM ledger WHERE customer=?", (customer,)).fetchone()[0]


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
    # The last seven calendar days in India time, including days without sales.
    days = [dict(row) for row in db.execute("""
        WITH RECURSIVE week(day, remaining) AS (
            SELECT date('now','+330 minutes','-6 days'), 6
            UNION ALL SELECT date(day,'+1 day'), remaining - 1 FROM week WHERE remaining > 0
        )
        SELECT day, coalesce(sum(total),0) AS total FROM week
        LEFT JOIN orders ON date(created,'+330 minutes')=day GROUP BY day ORDER BY day
    """)]
    return {**dict(totals), "top": top, "days": days}


def bill(order_id, customer, lines, shop, upi):
    total = sum(line["subtotal"] for line in lines)
    url = "upi://pay?" + urlencode({
        "pa": upi, "pn": shop, "am": f"{total / 100:.2f}", "cu": "INR", "tn": f"Munim {order_id}",
    }) if upi and total else None
    return dict(id=order_id, customer=customer, lines=lines, total=total, upi=url)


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
            group = next((group for group in SUBSTITUTES if key in group), set())
            alternatives = [other["name"] for other in items.values()
                            if other["id"] != key and other["id"] in group and other["stock"] >= qty][:2]
            suffix = f' We do have {" or ".join(alternatives)}.' if alternatives else ""
            return None, outcome(f'Only {show_qty(item["stock"], item["unit"])} of {item["name"]} available.'
                                 f'{suffix} Send your revised order.', language=language)
    summary = []
    for key, qty in unique.items():
        item = items[key]
        summary.append(dict(item=key, name=item["name"], quantity=show_qty(qty, item["unit"]),
                            qty=qty, price=item["price"], subtotal=line_total(qty, item["price"])))
    total = sum(row["subtotal"] for row in summary)
    readback = ", ".join(f'{row["quantity"]} {row["name"]}' for row in summary)
    reply = f"{readback}. Total {money(total)}. Confirm?"
    if language == "hi":
        readback = ", ".join(f'{row["quantity"]} {spoken_name(items[row["item"]])}' for row in summary)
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
        if item["unit"] == "kg":
            question = f'{item["name"]}: 500 gram or 1 kilo?'
            if language == "hi":
                question = f'{spoken_name(item)} 500 gram ya 1 kilo?'
            actions = ["500 g", "1 kg", "2 kg"]
        else:
            question = f'How many {item["unit"]} of {item["name"]}?'
            if language == "hi":
                question = f'{spoken_name(item)} kitne {item["unit"]}?'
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


def with_draft(pending, reply):
    """Attach the open draft to a reply so the counter keeps showing it."""
    if pending and pending["stage"] == "order":
        reply.update(draft=pending["lines"], total=sum(row["subtotal"] for row in pending["lines"]),
                     actions=["confirm", "cancel"])
    elif pending and pending["stage"] != "clarify":
        reply["actions"] = ["confirm", "cancel"]
    return pending, reply


def edit_draft(pending, parsed, text, items):
    """Add to, change or trim the open draft. Items are only dropped when asked."""
    language = pending["language"]
    value = text.strip().casefold()
    current = {row["item"]: dict(row) for row in pending["lines"]}
    named = mentioned(value, items)
    if named and re.search(REMOVE, value):
        removed = [key for key in named if current.pop(key, None)]
        if not removed:
            return with_draft(pending, outcome("That item isn’t in this order.", language))
        if not current:
            return None, outcome(say(language, "Order cancelled.", "Order cancel kar diya."), language)
        return draft_order(list(current.values()), items, language, large_ack=True)
    # Payments, prices and other shop commands must never be read as changes to the order.
    changing = parsed.intent in {"order", "unknown"}
    lines = [line for line in order_lines(parsed, items) if line["spoken"].strip()] if changing else []
    match = QUANTITY.search(value)
    around = set(filter(None, re.split(r"[\s,.!?।]+", QUANTITY.sub(" ", value))))
    # A lone "do" can mean "two" or "give", so a number needs a unit or a few change words.
    if changing and match and not named and around <= CHANGE_WORDS and (match[2] or around):
        if len(current) != 1:
            return with_draft(pending, outcome(
                "Which item? Say the product with its new quantity, like “ghee 2 kilo”.", language))
        key = next(iter(current))
        qty = stock_qty(match[1], match[2] or "", items[key]["unit"])
        lines = [dict(item=key, qty=qty)] if qty else []
    if not lines:
        return with_draft(pending, outcome(
            say(language, "Say confirm or cancel, or tell me what to change.",
                "Confirm ya cancel boliye, ya badlav bataiye."), language))
    merged = {} if re.search(ONLY, value) else dict(current)
    adding = re.search(ADD, value)
    unknown = []
    for line in lines:
        key = line["item"]
        if not key:
            unknown.append(line)
        elif adding and key in merged and line["qty"]:
            merged[key] = dict(item=key, qty=merged[key]["qty"] + line["qty"])
        else:
            merged[key] = line
    updated, reply = clarify([*merged.values(), *unknown], items, language)
    # If the change cannot be fulfilled, keep the draft the customer already had.
    return (updated, reply) if updated else with_draft(pending, reply)


def apply_order(db, session, pending, items, shop, upi, credit=False):
    lines = pending["lines"]
    language = pending["language"]
    if any(row["price"] != items[row["item"]]["price"] or row["qty"] > items[row["item"]]["stock"] for row in lines):
        return draft_order(lines, items, language, large_ack=True)
    total = sum(row["subtotal"] for row in lines)
    customer = db.execute("SELECT name,phone FROM customers WHERE id=?", (session["customer"],)).fetchone()
    order_id = db.execute("INSERT INTO orders(customer,total) VALUES(?,?)", (session["customer"], total)).lastrowid
    for row in lines:
        db.execute("UPDATE items SET stock=stock-? WHERE id=?", (row["qty"], row["item"]))
        db.execute("INSERT INTO order_items VALUES(?,?,?,?)", (order_id, row["item"], row["qty"], row["price"]))
    reply = {
        "hi": f"Order {order_id} ho gaya. Kul {total / 100:g} rupaye.",
        "ta": f"ஆர்டர் {order_id} உறுதியானது. மொத்தம் {money(total)}.",
        "mr": f"ऑर्डर {order_id} निश्चित झाली. एकूण {money(total)}.",
    }.get(language, f"Order #{order_id} confirmed. Total {money(total)}.")
    if credit:
        db.execute("INSERT INTO ledger(customer,amount,note) VALUES(?,?,?)",
                   (session["customer"], total, f"Order #{order_id}"))
        due = money(balance_of(db, session["customer"]))
        reply += say(language, f" Added to udhaar. Balance {due}.", f" Udhaar mein likh diya. Kul baaki {due}.")
    receipt = bill(order_id, customer["name"], lines, shop, "" if credit else upi)
    receipt.update(customer_phone=customer["phone"], credit=credit)
    return None, outcome(reply, language, bill=receipt)


def owner_draft(db, session, parsed, items):
    intent = parsed.intent
    language = parsed.language
    pending = dict(stage="owner", intent=intent, language=language)
    amount = decimal(parsed.amount)
    ready = ["confirm", "cancel"]
    if intent in {"payment", "credit"} and amount is not None and amount * 100 == int(amount * 100):
        people = find_customers(db, parsed.customer)
        person = next((row for row in people if row["id"] == session["customer"]), None)
        if person or len(people) == 1:
            person = person or people[0]
            pending.update(customer=person["id"], amount=int(amount * 100))
            value, name = money(pending["amount"]), person["name"]
            action, hindi = ("payment", "jama") if intent == "payment" else ("credit sale", "udhaar")
            return pending, outcome(say(language, f"Record a {value} {action} for {name}?",
                                        f"{name} ka {value} {hindi} likhun?"), language, actions=ready)
    if intent in {"stock", "price"} and len(parsed.lines) == 1:
        line = parsed.lines[0]
        item = catalog_item(line.spoken, items) if line.confidence >= .65 else None
        if item and intent == "stock" and (qty := stock_qty(line.quantity, line.unit, item["unit"])):
            pending.update(item=item["id"], amount=qty)
            added = show_qty(qty, item["unit"])
            return pending, outcome(say(language, f'Add {added} to {item["name"]} stock?',
                                        f"{spoken_name(item)} ke stock mein {added} jodun?"), language, actions=ready)
        price = decimal(line.quantity) or amount
        if item and intent == "price" and price and price * 100 == int(price * 100):
            pending.update(item=item["id"], amount=int(price * 100))
            rate = f'{money(pending["amount"])} per {item["unit"]}'
            return pending, outcome(say(language, f'Set {item["name"]} to {rate}?',
                                        f"{spoken_name(item)} ka rate {rate} karun?"), language, actions=ready)
    if intent == "job" and amount and amount * 100 == int(amount * 100):
        if re.fullmatch(r"[A-Z0-9-]{4,16}", parsed.vehicle.upper()) and parsed.complaint.strip():
            pending.update(customer=session["customer"], vehicle=parsed.vehicle.upper(),
                           complaint=parsed.complaint, amount=int(amount * 100))
            return pending, outcome(
                f'{pending["vehicle"]}: {pending["complaint"]}. Estimate {money(pending["amount"])}. Save job card?',
                language, actions=ready)
    return None, outcome("Please repeat the customer or product and the exact amount.", language)


def apply_owner(db, pending):
    intent, amount, language = pending["intent"], pending["amount"], pending["language"]
    if intent in {"payment", "credit"}:
        customer = pending["customer"]
        balance = balance_of(db, customer)
        if intent == "payment" and amount > balance:
            return outcome(f"The payment exceeds the current balance of {money(balance)}.", language)
        delta = -amount if intent == "payment" else amount
        db.execute("INSERT INTO ledger(customer,amount,note) VALUES(?,?,?)", (customer, delta, intent))
        name = db.execute("SELECT name FROM customers WHERE id=?", (customer,)).fetchone()["name"]
        due = money(balance + delta)
        return outcome(say(language, f"Saved. {name} now owes {due}.", f"Likh diya. {name} ka baaki {due} hai."),
                       language)
    if intent == "stock":
        db.execute("UPDATE items SET stock=stock+? WHERE id=?", (amount, pending["item"]))
        return outcome(say(language, "Stock updated.", "Stock update ho gaya."), language)
    if intent == "price":
        db.execute("UPDATE items SET price=? WHERE id=?", (amount, pending["item"]))
        return outcome(say(language, "Price updated.", "Naya rate lag gaya."), language)
    job_id = db.execute("INSERT INTO jobs(customer,vehicle,complaint,estimate) VALUES(?,?,?,?)",
                        (pending["customer"], pending["vehicle"], pending["complaint"], amount)).lastrowid
    return outcome(f"Job card #{job_id} saved.", language)


def answer(db, session, parsed, text, items):
    """Read-only questions. They never change the books or the open draft."""
    intent, lang = parsed.intent, parsed.language
    if intent in {"stock_query", "price_query"}:
        item = next((found for line in parsed.lines if (found := catalog_item(line.spoken, items))), None)
        named = mentioned(text, items)
        item = item or (items[named[0]] if len(named) == 1 else None)
        if not item:
            return outcome(say(lang, "Which product?", "Kaunsa saaman?"), lang)
        if intent == "price_query":
            rate = f'{money(item["price"])} per {item["unit"]}'
            return outcome(say(lang, f'{item["name"]} is {rate}.', f"{spoken_name(item)} ka rate {rate} hai."), lang)
        left = show_qty(item["stock"], item["unit"])
        return outcome(say(lang, f'{item["name"]}: {left} in stock.', f"{spoken_name(item)} {left} bacha hai."), lang)
    if session["role"] != "owner":
        return outcome("Only the shopkeeper can see that.", lang)
    if intent == "balance":
        people = find_customers(db, parsed.customer)
        if not people:
            people = [row for row in db.execute("SELECT * FROM customers WHERE id != 'walkin'")
                      if re.search(r"(?<!\w)" + re.escape(plain_name(row["name"])) + r"(?!\w)", text.casefold())]
        if len(people) == 1:
            name, due = people[0]["name"], money(balance_of(db, people[0]["id"]))
            return outcome(say(lang, f"{name} owes {due}.", f"{name} ka baaki {due} hai."), lang)
        owing = db.execute("""
            SELECT name, sum(amount) AS due FROM ledger JOIN customers ON customers.id=customer
            GROUP BY customer HAVING sum(amount) > 0 ORDER BY due DESC""").fetchall()
        total = money(sum(row["due"] for row in owing))
        names = ", ".join(f'{row["name"]} {money(row["due"])}' for row in owing[:5]) or "—"
        return outcome(say(lang, f"Total udhaar {total}. {names}.", f"Kul udhaar {total}. {names}."), lang)
    if intent == "sales":
        report = sales(db)
        top = ", ".join(row["name"] for row in report["top"]) or "—"
        now, before = money(report["current"]), money(report["previous"])
        up = report["current"] >= report["previous"]
        return outcome(say(
            lang,
            f'{report["orders"]} orders this week, {now} in sales, {"up" if up else "down"} from {before} '
            f"last week. Top items: {top}.",
            f'Is hafte {report["orders"]} order, {now} ki bikri. Pichle hafte {before} thi, bikri '
            f'{"badhi" if up else "ghati"} hai. Sabse zyada: {top}.'), lang)
    rows = [f'{row["name"]}: {row["reorder"]}' for row in alerts(db) if row["kind"] == "Low stock"]
    return outcome("Restock " + ", ".join(rows) if rows else
                   say(lang, "No items need restocking.", "Abhi kuch mangwane ki zaroorat nahi."), lang)


def advance(db, session, pending, parsed, text, items, shop, upi):
    intent, lang = parsed.intent, parsed.language
    if session["customer"] is None and intent in {"order", "repeat", "job"}:
        return pending, outcome("Pick a customer or start a walk-in order first.", lang)
    if intent in QUESTIONS:
        reply = answer(db, session, parsed, text, items)
        return with_draft(pending, reply) if pending else (None, reply)
    drafting = pending and pending["stage"] in {"order", "large"}
    # "Cancel the ghee" removes one item; a bare "cancel" drops the whole draft.
    if drafting and re.search(REMOVE, text.casefold()) and mentioned(text, items):
        return edit_draft(pending, parsed, text, items)
    if intent == "reject":
        return None, outcome(say(lang, "Cancelled. Say your next order.", "Cancel kar diya. Agla order boliye."), lang)
    if pending:
        lang = pending["language"]
        stage = pending["stage"]
        if intent == "confirm_credit" and stage == "order":
            if session["role"] != "owner" or session["customer"] in {None, "walkin"}:
                return with_draft(pending, outcome(
                    "Udhaar needs a named customer. Confirm the order, or cancel and pick a customer.", lang))
            return apply_order(db, session, pending, items, shop, upi, credit=True)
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
        if drafting:
            return edit_draft(pending, parsed, text, items)
        return pending, outcome("Say confirm or cancel to finish this draft.", lang, actions=["confirm", "cancel"])
    if intent == "order" and parsed.lines:
        return clarify(order_lines(parsed, items), items, lang)
    if intent == "repeat":
        if session["customer"] == "walkin":
            return None, outcome("Pick a customer to repeat their last order.", lang)
        rows = [dict(row) for row in db.execute("""
            SELECT item, qty FROM order_items WHERE order_id =
            (SELECT id FROM orders WHERE customer=? ORDER BY id DESC LIMIT 1)""", (session["customer"],))]
        if rows:
            return draft_order(rows, items, lang)
        return None, outcome("No previous order found. What would you like?", lang)
    if session["role"] == "owner" and intent in {"payment", "credit", "stock", "price", "job"}:
        return owner_draft(db, session, parsed, items)
    return None, outcome(say(lang, "I didn’t catch that. Try a product and quantity.",
                             "Samajh nahi aaya. Saaman aur matra boliye."), lang)
