import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app


class Workflows(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(patch.dict(os.environ, {
            "MUNIM_DB": str(Path(self.temp.name) / "test.sqlite3"), "MUNIM_DEMO": "1",
        }))
        self.client = self.enterContext(TestClient(app))

    def session(self, role="owner"):
        """A shop-counter conversation for Sharma ji, or a remote customer when role="customer"."""
        result = self.client.post("/api/sessions", json={"role": role})
        self.assertEqual(result.status_code, 201)
        return result.json()["id"]

    def turn(self, session, *, request_id=None, **payload):
        result = self.client.post(f"/api/sessions/{session}/turn",
                                  json={"request_id": str(request_id or uuid4()), **payload})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def dashboard(self):
        return self.client.get("/api/owner").json()

    def item(self, key):
        return next(item for item in self.dashboard()["items"] if item["id"] == key)

    def test_app_and_health(self):
        self.assertIn("Order counter", self.client.get("/").text)
        self.assertEqual(self.client.get("/assets/app.js").status_code, 200)
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok"})

    def test_clarify_confirm_repeat_and_retry(self):
        session = self.session()
        reply = self.turn(session, sample="order")
        self.assertIn("500 g", reply["actions"])
        self.assertEqual(self.item("atta")["stock"], 25000)
        draft = self.turn(session, sample="size")
        self.assertEqual(draft["total"], 84200)
        key = uuid4()
        first = self.turn(session, sample="yes", request_id=key)
        self.assertEqual(first, self.turn(session, sample="yes", request_id=key))
        self.assertEqual(first["bill"]["total"], 84200)
        self.assertEqual(self.item("atta")["stock"], 23000)
        self.assertEqual(self.item("ghee")["stock"], 7000)
        self.assertEqual(self.turn(session, sample="repeat")["total"], 84200)

    def test_customer_cannot_post_ledger(self):
        result = self.turn(self.session("customer"), sample="payment")
        self.assertNotIn("actions", result)
        self.assertEqual(self.dashboard()["customers"][-1]["balance"], 170000)

    def test_register_customer_and_confirm_branded_order(self):
        def register(phone):
            response = self.client.post("/api/sessions", json={
                "role": "owner", "customer": None, "contact": {"name": "Anita Rao", "phone": phone},
            })
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.json()["contact"]["phone"], "+919876543210")
            return response.json()["id"]

        session = register("98765 43210")
        draft = self.turn(session, text="Two packets of Oreos")
        self.assertEqual(draft["draft"][0]["name"], "Oreo Original")
        bill = self.turn(session, action="confirm")["bill"]
        self.assertEqual((bill["customer"], bill["customer_phone"]), ("Anita Rao", "+919876543210"))
        self.assertEqual(self.item("oreo")["stock"], 18000)
        returning = register("+91 98765 43210")
        self.assertEqual(self.turn(returning, sample="repeat")["total"], bill["total"])
        self.assertEqual(sum(row["name"] == "Anita Rao" for row in self.dashboard()["customers"]), 1)

    def test_shop_tools_requires_customer_before_checkout(self):
        result = self.client.post("/api/sessions", json={"role": "owner", "customer": None})
        reply = self.turn(result.json()["id"], text="2 packets oreo")
        self.assertIn("customer’s name and phone", reply["reply"])
        self.assertNotIn("draft", reply)

    def test_formatted_desktop_dictation(self):
        self.assertEqual(self.client.get("/api/config").json()["input_mode"], "desktop")
        for order, size, confirmation in (
            ("Bhaiya, 2 kilo aata aur ghee bhej do.", "1 kilo.", "Haan."),
            ("भैया, दो किलो आटा और घी भेज दो।", "एक किलो।", "हाँ।"),
        ):
            with self.subTest(order=order):
                session = self.session()
                self.assertIn("500 g", self.turn(session, text=order)["actions"])
                self.assertEqual(self.turn(session, text=size)["total"], 84200)
                self.assertEqual(self.turn(session, text=confirmation)["bill"]["total"], 84200)

    def test_owner_payment_price_stock_and_job(self):
        session = self.session("owner")
        for sample in ("payment", "price", "stock", "job"):
            reply = self.turn(session, sample=sample)
            self.assertIn("confirm", reply["actions"])
            self.turn(session, action="confirm")
        report = self.dashboard()
        sharma = next(person for person in report["customers"] if person["id"] == "sharma")
        self.assertEqual(sharma["balance"], 120000)
        self.assertEqual(self.item("atta")["price"], 4500)
        self.assertEqual(self.item("maggi")["stock"], 24000)
        self.assertEqual(report["jobs"][0]["vehicle"], "MH12AB1234")
        self.assertNotIn("maggi", {row["item"] for row in report["alerts"]})
        self.assertIn("Top items", self.turn(session, sample="sales")["reply"])

    def test_price_change_requires_new_confirmation(self):
        buyer, seller = self.session(), self.session("owner")
        self.assertEqual(self.turn(buyer, text="2 kilo aata")["total"], 9200)
        self.turn(seller, sample="price")
        self.turn(seller, sample="yes")
        updated = self.turn(buyer, sample="yes")
        self.assertEqual(updated["total"], 9000)
        self.assertNotIn("bill", updated)
        self.assertEqual(self.turn(buyer, sample="yes")["bill"]["total"], 9000)

    def test_concurrent_drafts_cannot_oversell(self):
        a, b = self.session(), self.session()
        self.turn(a, text="4 kg ghee")
        self.turn(b, text="5 kg ghee")
        self.assertIn("bill", self.turn(a, sample="yes"))
        self.assertNotIn("bill", self.turn(b, sample="yes"))
        self.assertEqual(self.item("ghee")["stock"], 4000)

    def test_unclear_and_large_inputs_do_not_write(self):
        session = self.session()
        self.assertIn("didn't hear", self.turn(session)["reply"])
        self.turn(session, text="ghee de do")
        self.turn(session, text="not sure")
        self.assertIn("Tap a product", self.turn(session, text="still unsure")["reply"])
        self.turn(session, action="cancel")
        self.assertIn("double-check", self.turn(session, sample="large")["reply"])
        self.assertIn("sirf 70 kg bacha", self.turn(session, sample="yes")["reply"])
        self.assertEqual(self.item("sugar")["stock"], 70000)

    def test_two_blank_turns_offer_a_tappable_order(self):
        session = self.session("customer")
        self.assertNotIn("actions", self.turn(session))
        self.assertIn("ghee", self.turn(session)["actions"])
        self.assertIn("500 g", self.turn(session, action="ghee")["actions"])
        self.assertEqual(self.turn(session, action="500 g")["total"], 37500)

    def test_unknown_product_kept_in_draft(self):
        session = self.session()
        result = self.turn(session, text="2 kilo aata and mango")
        self.assertIn("mango", result["reply"])
        self.assertNotIn("total", result)
        result = self.turn(session, action="ghee")
        self.assertIn("1 kg", result["actions"])

    def test_units(self):
        for text, total in (("500 gram ghee", 37500), ("paav ghee", 18750),
                            ("dhai kilo aata", 11500), ("1 dozen eggs", 9600)):
            with self.subTest(text=text):
                self.assertEqual(self.turn(self.session(), text=text)["total"], total)


    def contact_session(self, name="Anita Rao", phone="9876543210"):
        result = self.client.post("/api/sessions", json={
            "role": "owner", "customer": None, "contact": {"name": name, "phone": phone}})
        return result.json()["id"]

    def test_natural_order_phrasings(self):
        for text, total in (("2 kilo aata 1 kilo chini", 14000), ("mujhe 3 anda chahiye please", 2400),
                            ("half kg ghee", 37500), ("do kilo chawal aur teen packet maggi", 17500),
                            ("2 kilo aata de do", 9200)):
            with self.subTest(text=text):
                self.assertEqual(self.turn(self.contact_session(), text=text)["total"], total)

    def test_payment_phrasings(self):
        session = self.session("owner")
        for text, reply in (("Sharma ji ne 200 diye", "₹200.00 payment for Sharma ji"),
                            ("Sharma ji paid 300", "₹300.00 payment for Sharma ji"),
                            ("Meena ka 300 udhaar likh do", "₹300.00 credit sale for Meena")):
            with self.subTest(text=text):
                self.assertIn(reply, self.turn(session, text=text)["reply"])
                self.turn(session, action="cancel")

    def test_balance_and_stock_queries_do_not_write(self):
        session = self.session("owner")
        self.assertIn("1700 rupaye", self.turn(session, text="Sharma ji ka balance kitna hai")["reply"])
        self.assertIn("₹1,700.00", self.turn(session, text="how much does Sharma ji owe")["reply"])
        self.assertIn("35 kg", self.turn(session, text="chawal kitna bacha hai")["reply"])
        self.assertIn("8 kg in stock", self.turn(session, text="how much ghee is left")["reply"])
        self.assertEqual(self.item("rice")["stock"], 35000)

    def test_query_keeps_open_draft(self):
        session = self.contact_session()
        self.assertEqual(self.turn(session, text="2 kilo aata")["total"], 9200)
        reply = self.turn(session, text="aata kitna bacha hai")
        self.assertIn("25 kg", reply["reply"])
        self.assertEqual(reply["actions"], ["confirm", "cancel"])
        self.assertEqual(self.turn(session, action="confirm")["bill"]["total"], 9200)

    def remote_customer(self, name="Kavya", phone="9123456780"):
        result = self.client.post("/api/sessions", json={
            "role": "customer", "contact": {"name": name, "phone": phone}})
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()["id"]

    def test_voice_note_waits_for_shopkeeper_then_bill_returns(self):
        customer = self.remote_customer()
        self.assertIn("500 g", self.turn(customer, sample="order")["actions"])
        self.assertEqual(self.turn(customer, sample="size")["total"], 84200)
        sent = self.turn(customer, sample="yes")
        self.assertIn("dukaan ko bhej diya", sent["reply"])
        self.assertNotIn("bill", sent)
        self.assertEqual(self.item("atta")["stock"], 25000)
        inbox = self.dashboard()["inbox"]
        self.assertEqual((inbox[0]["customer"], inbox[0]["status"], inbox[0]["total"]), ("Kavya", "pending", 84200))
        self.assertEqual(inbox[0]["heard"], ["Bhaiya 2 kilo aata aur ghee bhej do", "1 kilo"])
        self.assertEqual(self.client.get(f"/api/sessions/{customer}/requests").json()[0]["status"], "pending")
        accepted = self.client.post(f"/api/owner/requests/{inbox[0]['id']}", json={"decision": "accept"})
        self.assertEqual(accepted.json()["bill"]["total"], 84200)
        self.assertEqual(self.item("atta")["stock"], 23000)
        mine = self.client.get(f"/api/sessions/{customer}/requests").json()[0]
        self.assertEqual((mine["status"], mine["bill"]["total"], mine["bill"]["customer"]), ("accepted", 84200, "Kavya"))
        self.assertIn("ho gaya", mine["reply"])
        again = self.client.post(f"/api/owner/requests/{inbox[0]['id']}", json={"decision": "accept"})
        self.assertEqual(again.status_code, 409)
        self.assertEqual(self.item("atta")["stock"], 23000)

    def test_declined_or_short_requests_move_no_stock(self):
        customer = self.remote_customer()
        self.turn(customer, text="5 kilo ghee")
        self.turn(customer, action="confirm")
        request_id = self.dashboard()["inbox"][0]["id"]
        counter = self.session()
        self.turn(counter, text="4 kilo ghee")
        self.turn(counter, action="confirm")
        self.assertIn("only 4 kg of Ghee left", self.dashboard()["inbox"][0]["problems"])
        short = self.client.post(f"/api/owner/requests/{request_id}", json={"decision": "accept"})
        self.assertEqual(short.status_code, 409)
        self.assertEqual(self.item("ghee")["stock"], 4000)
        self.client.post(f"/api/owner/requests/{request_id}", json={"decision": "decline", "note": "Out of ghee"})
        mine = self.client.get(f"/api/sessions/{customer}/requests").json()[0]
        self.assertEqual((mine["status"], mine["note"]), ("declined", "Out of ghee"))

    def test_customer_can_only_ask_own_balance(self):
        customer = self.remote_customer()
        self.assertIn("Kavya ka koi baaki nahi", self.turn(customer, text="Sharma ji ka balance kitna hai")["reply"])

    def test_own_balance_at_counter(self):
        session = self.contact_session()
        self.assertIn("koi baaki nahi", self.turn(session, text="mera balance batao")["reply"])


    def test_tamil_note_reaches_hindi_owner_and_bill_returns_in_tamil(self):
        customer = self.remote_customer("Selvi", "9000000001")
        draft = self.turn(customer, text="ரெண்டு கிலோ அரிசி, ஒரு லிட்டர் பால்")
        self.assertEqual((draft["language"], draft["total"]), ("ta", 19000))
        self.assertIn("அரிசி", draft["reply"])
        self.assertIn("கடைக்கு", self.turn(customer, text="சரி")["reply"])
        request = self.dashboard()["inbox"][0]
        self.assertEqual(request["summary"], "Selvi ne 2 kg chawal, 1 l doodh manga hai. Kul 190 rupaye.")
        self.client.post(f"/api/owner/requests/{request['id']}", json={"decision": "accept"})
        mine = self.client.get(f"/api/sessions/{customer}/requests").json()[0]
        self.assertIn("உறுதியானது", mine["reply"])

    def test_marathi_order_and_clarifying_question(self):
        session = self.contact_session()
        self.assertEqual(self.turn(session, text="दोन किलो तांदूळ आणि एक किलो साखर")["total"], 17800)
        question = self.turn(self.contact_session(), text="तूप पाठवा")
        self.assertEqual(question["reply"], "तूप: अर्धा किलो की एक किलो?")

    def test_reminders_in_customer_language_and_supplier_list(self):
        session = self.session()
        reply = self.turn(session, text="Sharma ji ko payment reminder bhejo")
        self.assertIn("reminder taiyaar", reply["reply"])
        share = reply["shares"][0]
        self.assertIn("1700 rupaye baaki", share["text"])
        self.assertTrue(share["whatsapp"].startswith("https://wa.me/?text=Namaste%20Sharma"))
        self.assertIn("nothing due", self.turn(session, text="remind Meena")["reply"])
        ledger = {row["id"]: row for row in self.dashboard()["customers"]}
        self.assertIn("1700 rupaye", ledger["sharma"]["reminder"]["text"])
        self.assertIsNone(ledger["meena"]["reminder"])
        self.assertIn("Maggi: 6 packet", self.dashboard()["restock"]["text"])
        self.assertIn("wa.me", self.turn(session, sample="restock")["shares"][0]["whatsapp"])

    def test_mark_bill_paid(self):
        session = self.contact_session()
        self.turn(session, text="2 kilo aata")
        order = self.turn(session, action="confirm")["bill"]["id"]
        self.assertIsNone(self.dashboard()["orders"][0]["paid"])
        self.assertEqual(self.client.post(f"/api/owner/orders/{order}/paid").status_code, 200)
        self.assertIsNotNone(self.dashboard()["orders"][0]["paid"])
        self.assertEqual(self.client.post("/api/owner/orders/999/paid").status_code, 404)


if __name__ == "__main__":
    unittest.main()
