"""Live-mode behaviour against a mocked Vertex AI endpoint. No network or credentials needed."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx2
from fastapi.testclient import TestClient
from google import genai
from google.oauth2.credentials import Credentials

from app.main import app

TOKEN = "placeholder-32-character-token"


class LiveContract(unittest.TestCase):
    def setUp(self):
        credentials = Credentials(token="fake-vertex-token")
        credentials.project_id = "fake-munim-project"
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch(
            "app.main.service_account.Credentials.from_service_account_file", return_value=credentials,
        ))
        self.enterContext(patch.dict(os.environ, {
            "MUNIM_DB": str(Path(temp.name) / "live.sqlite3"), "MUNIM_DEMO": "0",
            "GOOGLE_APPLICATION_CREDENTIALS": "fake-vertex.json", "MUNIM_OWNER_TOKEN": TOKEN,
            "GEMINI_MODEL": "gemini-3.5-flash-lite", "MUNIM_UPI_ID": "example@upi",
        }))
        self.replies, self.calls = [], []
        make_client = genai.Client

        def vertex_client(**kwargs):
            kwargs["http_options"].httpx_async_client = httpx2.AsyncClient(
                transport=httpx2.MockTransport(self.vertex),
            )
            return make_client(**kwargs)

        self.enterContext(patch("app.main.genai.Client", side_effect=vertex_client))
        self.client = self.enterContext(TestClient(app))
        self.headers = {"X-Owner-Token": TOKEN}

    def vertex(self, request):
        self.assertEqual(request.url.host, "aiplatform.googleapis.com")
        self.assertEqual(request.url.path, "/v1/projects/fake-munim-project/locations/global/"
                         "publishers/google/models/gemini-3.5-flash-lite:generateContent")
        self.assertEqual(request.headers.get("Authorization"), "Bearer fake-vertex-token")
        payload = json.loads(request.content)
        self.assertIn("responseJsonSchema", payload["generationConfig"])
        self.calls.append(json.loads(payload["contents"][0]["parts"][0]["text"]))
        if not self.replies:
            return httpx2.Response(403, json={"error": {"code": 403, "message": "denied"}})
        parsed = dict(intent="unknown", language="hi", lines=[], customer="", amount="", vehicle="", complaint="")
        parsed.update(self.replies.pop(0))
        return httpx2.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(parsed)}]}}]})

    def session(self, **body):
        result = self.client.post("/api/sessions", json={"role": "owner", **body}, headers=self.headers)
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()["id"]

    def turn(self, session, **payload):
        return self.client.post(f"/api/sessions/{session}/turn", json={"request_id": str(uuid4()), **payload})

    def test_live_mode_needs_the_owner_token(self):
        for body in ({}, {"role": "customer"}, {"role": "owner"}):
            self.assertEqual(self.client.post("/api/sessions", json=body).status_code, 401)
        self.assertEqual(self.client.get("/api/owner").status_code, 401)
        self.assertEqual(self.client.post("/api/demo/reset").status_code, 403)
        self.assertEqual(self.turn(self.session(), sample="order").status_code, 403)
        self.assertNotIn("munim_sandbox", self.client.cookies)
        self.assertEqual(self.calls, [])

    def test_dictation_uses_gemini_while_confirmation_stays_local(self):
        session = self.session(customer="sharma")
        self.replies = [
            {"intent": "order", "lines": [{"spoken": "aata", "quantity": "2", "unit": "kg", "confidence": 1}]},
            {"intent": "confirm"},
        ]
        draft = self.turn(session, text="Do kilo aata bhijwa dijiye").json()
        self.assertEqual((draft["total"], draft["processed_by"]), (9200, "Gemini"))
        # A model's "confirm" must never write to the books.
        unsure = self.turn(session, text="Shayad baad mein dekhte hain").json()
        self.assertNotIn("bill", unsure)
        self.assertTrue(self.calls[-1]["draft_open"])
        confirmed = self.turn(session, text="Haan, confirm karo.").json()
        self.assertEqual(confirmed["processed_by"], "Munim")
        self.assertEqual(len(self.calls), 2)
        bill = confirmed["bill"]
        self.assertIn("am=92.00", bill["upi"])
        self.assertFalse(bill["sample_qr"])
        self.assertEqual(self.client.get(bill["qr"]).headers["content-type"], "image/svg+xml")

    def test_vertex_failure_is_reported_without_changes(self):
        response = self.turn(self.session(), text="2 kilo aata")
        self.assertEqual(response.status_code, 502)
        self.assertIn("Vertex AI", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
