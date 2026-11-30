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

    def session(self, role="customer", customer="sharma"):
        result = self.client.post("/api/sessions", json={"role": role, "customer": customer})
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
        result = self.turn(self.session(), sample="payment")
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
        self.assertIn("walk-in", reply["reply"])
        self.assertNotIn("draft", reply)

    def test_formatted_desktop_dictation(self):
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
        self.assertIn("Sabse zyada", self.turn(session, sample="sales")["reply"])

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
        self.assertIn("available", self.turn(session, sample="yes")["reply"])
        self.assertEqual(self.item("sugar")["stock"], 70000)

    def test_two_blank_turns_offer_a_tappable_order(self):
        session = self.session()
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

    def person(self, key):
        return next(row for row in self.dashboard()["customers"] if row["id"] == key)

    def test_natural_confirmations(self):
        for phrase in ("Yes, confirm.", "haan ji", "OK", "Yes please", "Haan confirm karo", "Theek hai.", "हाँ जी"):
            with self.subTest(phrase=phrase):
                session = self.session()
                self.turn(session, text="1 kilo aata")
                self.assertIn("bill", self.turn(session, text=phrase))

    def test_unsure_replies_never_confirm(self):
        session = self.session()
        self.turn(session, text="1 kilo aata")
        for phrase in ("not sure", "ek minute", "ok wait", "don't cancel", "do"):
            with self.subTest(phrase=phrase):
                reply = self.turn(session, text=phrase)
                self.assertNotIn("bill", reply)
                self.assertEqual(reply["total"], 4600)
        self.assertNotIn("draft", self.turn(session, text="nahi, cancel karo"))

    def test_draft_can_be_changed_without_losing_items(self):
        session = self.session()

        def lines(text=None, **payload):
            reply = self.turn(session, **({"text": text} if text else payload))
            return {row["item"]: row["qty"] for row in reply["draft"]}

        self.assertEqual(lines("2 kilo aata"), {"atta": 2000})
        self.assertEqual(lines("add 1 kilo rice"), {"atta": 2000, "rice": 1000})
        self.assertEqual(lines("aur 1 kilo chawal"), {"atta": 2000, "rice": 2000})
        self.assertEqual(lines("aata 3 kilo kar do"), {"atta": 3000, "rice": 2000})
        self.assertEqual(lines("chawal hata do"), {"atta": 3000})
        self.assertEqual(lines("make it 4 kilo"), {"atta": 4000})
        self.assertEqual(lines("2 packet oreo"), {"atta": 4000, "oreo": 2000})
        self.assertEqual(lines(action="remove:oreo"), {"atta": 4000})
        self.assertEqual(lines("20 kilo ghee"), {"atta": 4000})
        self.assertNotIn("draft", self.turn(session, text="aata cancel karo"))

    def test_other_speech_never_changes_quantities(self):
        for text in ("Sharma ji ka 10 jama kar do", "aata ka rate 5 ho gaya", "wait karo ek minute",
                     "add 3 kilo mango", "20 packet Maggi aaye"):
            with self.subTest(text=text):
                session = self.session("owner")
                self.turn(session, text="2 kilo aata")
                reply = self.turn(session, text=text)
                self.assertNotIn("bill", reply)
                atta = {row["item"]: row["qty"] for row in reply.get("draft", [])}.get("atta", 2000)
                self.assertEqual(atta, 2000)
        session = self.session("owner")
        self.turn(session, text="2 kilo aata")
        self.assertEqual(self.turn(session, text="no, make it 3")["total"], 13800)

    def test_replies_name_the_open_stage(self):
        session = self.session("owner")
        self.assertEqual(self.turn(session, sample="payment")["stage"], "owner")
        self.assertIsNone(self.turn(session, action="cancel")["stage"])
        self.assertEqual(self.turn(session, text="ghee de do")["stage"], "clarify")
        self.assertEqual(self.turn(session, text="1 kilo")["stage"], "order")

    def test_questions_answer_and_keep_the_draft(self):
        session = self.session("owner")
        self.turn(session, text="1 kilo aata")
        for text, expected in (("Maggi ka stock kitna hai", "4 packet"), ("kitna chawal bacha hai", "35 kg"),
                               ("Ghee ka rate kya hai", "750.00"), ("Sharma ji ka baaki kitna hai", "1,700.00"),
                               ("How much does Meena owe?", "0.00"), ("What sold the most this week?", "Top items")):
            with self.subTest(text=text):
                reply = self.turn(session, text=text)
                self.assertIn(expected, reply["reply"])
                self.assertEqual(reply["total"], 4600)
        self.assertNotIn("1,700", self.turn(self.session(), text="Sharma ji ka baaki kitna hai")["reply"])

    def test_half_kilo_and_substitutes(self):
        self.assertEqual(self.turn(self.session(), text="half kilo ghee")["total"], 37500)
        self.assertNotIn("We do have", self.turn(self.session(), text="9 kg ghee")["reply"])
        self.assertIn("We do have", self.turn(self.session(), text="25 packet oreo")["reply"])

    def test_udhaar_checkout(self):
        session = self.session("owner", "meena")
        self.assertIn("udhaar", self.turn(session, text="2 kilo aata")["actions"])
        reply = self.turn(session, text="Udhaar me likh do")
        self.assertTrue(reply["bill"]["credit"])
        self.assertNotIn("qr", reply["bill"])
        self.assertEqual(self.person("meena")["balance"], 9200)
        self.turn(session, text="1 kilo aata")
        self.turn(session, action="udhaar")
        self.assertEqual(self.person("meena")["balance"], 13800)

    def test_udhaar_needs_the_shopkeeper_and_a_named_customer(self):
        for session in (self.session("owner", "walkin"), self.session("customer", "meena")):
            draft = self.turn(session, text="2 kilo aata")
            self.assertNotIn("udhaar", draft["actions"])
            self.assertNotIn("bill", self.turn(session, text="udhaar"))
        self.assertEqual(self.person("meena")["balance"], 0)

    def test_visitors_get_private_shops_and_can_reset(self):
        session = self.session("owner")
        self.turn(session, text="20 packet Maggi aaye")
        self.turn(session, text="haan")
        self.assertEqual(self.item("maggi")["stock"], 24000)
        stranger = TestClient(app)
        items = stranger.get("/api/owner").json()["items"]
        self.assertEqual(next(row["stock"] for row in items if row["id"] == "maggi"), 4000)
        self.assertEqual(stranger.post(f"/api/sessions/{session}/turn",
                                       json={"request_id": str(uuid4()), "text": "haan"}).status_code, 404)
        self.assertEqual(self.client.post("/api/demo/reset").status_code, 200)
        self.assertEqual(self.item("maggi")["stock"], 4000)

    def test_demo_qr_cannot_take_money(self):
        session = self.session()
        self.turn(session, text="1 kilo aata")
        bill = self.turn(session, text="haan")["bill"]
        self.assertIsNone(bill["upi"])
        self.assertTrue(bill["sample_qr"])
        self.assertEqual(self.client.get(bill["qr"]).headers["content-type"], "image/svg+xml")

    def test_dashboard_has_a_full_week_and_hides_walk_in(self):
        report = self.dashboard()
        self.assertEqual(len(report["sales"]["days"]), 7)
        self.assertGreater(report["sales"]["previous"], 0)
        self.assertNotIn("walkin", {row["id"] for row in report["customers"]})
        self.assertEqual(self.client.post("/api/sessions", json={"customer": "nobody"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
