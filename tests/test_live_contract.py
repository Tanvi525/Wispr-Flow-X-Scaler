import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.main import app


class LiveContract(unittest.TestCase):
    def test_provider_contract_and_upi_bill(self):
        calls = []
        responses = ["2 kilo aata", "haan"]

        def provider(req):
            payload = json.loads(req.content)
            calls.append(req.url.host)
            if req.url.host == "platform-api.wisprflow.ai":
                self.assertEqual(req.url.path, "/api/v1/dash/api")
                self.assertEqual(req.headers["Authorization"], "Bearer fake-wispr")
                self.assertEqual(base64.b64decode(payload["audio"]), b"normalized wav")
                self.assertIn("aata", payload["context"]["dictionary_context"])
                return httpx.Response(200, json={"text": responses.pop(0)})
            self.assertEqual(req.headers["x-goog-api-key"], "fake-gemini")
            self.assertIn("responseJsonSchema", payload["generationConfig"])
            extracted = {
                "intent": "order", "language": "hi", "customer": "", "amount": "",
                "vehicle": "", "complaint": "",
                "lines": [{"spoken": "aata", "quantity": "2", "unit": "kg", "confidence": 1}],
            }
            return httpx.Response(200, json={"candidates": [
                {"content": {"parts": [{"text": json.dumps(extracted)}]}}
            ]})

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "MUNIM_DB": str(Path(tmp) / "live.sqlite3"), "MUNIM_DEMO": "0",
            "WISPR_API_KEY": "fake-wispr", "GEMINI_API_KEY": "fake-gemini",
            "MUNIM_OWNER_TOKEN": "placeholder-32-character-token",
            "MUNIM_UPI_ID": "example@upi",
        }), patch("app.main.normalize", return_value=b"normalized wav"), TestClient(app) as client:
            self.assertEqual(client.get("/api/owner").status_code, 401)
            self.assertEqual(client.post("/api/sessions", json={"role": "owner"}).status_code, 401)
            session = client.post("/api/sessions", json={"customer": "sharma"}).json()["id"]
            self.assertEqual(client.post(f"/api/sessions/{session}/turn", json={
                "request_id": str(uuid4()), "text": "2 kilo aata",
            }).status_code, 403)
            original = app.state.http
            stub = httpx.AsyncClient(transport=httpx.MockTransport(provider))
            app.state.http = stub
            try:
                def send():
                    result = client.post(f"/api/sessions/{session}/audio/{uuid4()}", content=b"clip")
                    self.assertEqual(result.status_code, 200, result.text)
                    return result.json()

                self.assertEqual(send()["total"], 9200)
                bill = send()["bill"]
                self.assertEqual(bill["customer"], "Guest")
                self.assertTrue(bill["upi"].startswith("upi://pay?"))
                self.assertIn("am=92.00", bill["upi"])
                self.assertEqual(client.get(bill["qr"]).headers["content-type"], "image/svg+xml")
                self.assertEqual(calls, ["platform-api.wisprflow.ai",
                                        "generativelanguage.googleapis.com", "platform-api.wisprflow.ai"])
            finally:
                client.portal.call(stub.aclose)
                app.state.http = original
