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

    def session(self, role="customer"):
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
        self.assertIn("Your conversation", self.client.get("/").text)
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


if __name__ == "__main__":
    unittest.main()
