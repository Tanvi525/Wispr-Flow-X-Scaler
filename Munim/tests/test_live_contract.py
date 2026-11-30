import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import httpx2
from fastapi.testclient import TestClient
from google import genai
from google.oauth2.credentials import Credentials

from app.db import catalog, connection
from app.main import app
from app.nlu import local_parse


class LiveContract(unittest.TestCase):
    def setUp(self):
        credentials = Credentials(token="fake-vertex-token")
        credentials.project_id = "fake-munim-project"
        self.enterContext(patch(
            "app.main.service_account.Credentials.from_service_account_file", return_value=credentials,
        ))

    def mock_vertex(self, provider):
        make_client = genai.Client

        def vertex_client(**kwargs):
            kwargs["http_options"].httpx_async_client = httpx2.AsyncClient(
                transport=httpx2.MockTransport(provider),
            )
            return make_client(**kwargs)

        return patch("app.main.genai.Client", side_effect=vertex_client)

    def test_desktop_mode_accepts_transcripts_without_wispr_api_key(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "MUNIM_DB": str(Path(tmp) / "desktop.sqlite3"), "MUNIM_DEMO": "0",
            "MUNIM_INPUT_MODE": "desktop", "WISPR_API_KEY": "",
            "GOOGLE_APPLICATION_CREDENTIALS": "fake-vertex.json",
            "MUNIM_OWNER_TOKEN": "placeholder-32-character-token",
        }), patch("app.main.gemini") as extract, TestClient(app) as client:
            with connection() as db:
                extract.return_value = local_parse("2 kilo aata", catalog(db))
            self.assertEqual(client.get("/api/config").json()["input_mode"], "desktop")
            self.assertEqual(client.get("/api/owner").status_code, 401)
            session = client.post("/api/sessions", json={}).json()["id"]
            route = f"/api/sessions/{session}"
            self.assertEqual(client.post(f"{route}/audio/{uuid4()}", content=b"clip").status_code, 403)
            self.assertEqual(client.post(f"{route}/turn", json={
                "request_id": str(uuid4()), "sample": "order",
            }).status_code, 403)

            def dictate(text):
                reply = client.post(f"{route}/turn", json={"request_id": str(uuid4()), "text": text})
                self.assertEqual(reply.status_code, 200, reply.text)
                return reply.json()

            self.assertEqual(dictate("2 kilo aata.")["total"], 9200)
            self.assertIn("request", dictate("Haan."))
            pending = client.get("/api/owner", headers={"X-Owner-Token": "placeholder-32-character-token"})
            request_id = pending.json()["inbox"][0]["id"]
            accepted = client.post(f"/api/owner/requests/{request_id}", json={"decision": "accept"},
                                   headers={"X-Owner-Token": "placeholder-32-character-token"})
            self.assertEqual(accepted.json()["bill"]["total"], 9200)
            extract.assert_awaited_once()
            self.assertEqual(extract.call_args.args[2], "2 kilo aata.")

    def test_shopkeeper_microphone_uses_one_vertex_request_per_recording(self):
        replies = [
            ("2 kilo aata.", "order", [{"spoken": "aata", "quantity": "2", "unit": "kg", "confidence": 1}]),
            ("That looks okay.", "confirm", []),
        ]

        def vertex(req):
            self.assertEqual(req.url.host, "aiplatform.googleapis.com")
            payload = json.loads(req.content)
            audio_part = payload["contents"][0]["parts"][1]["inlineData"]
            self.assertEqual(audio_part.get("mimeType", audio_part.get("mime_type")), "audio/wav")
            self.assertEqual(base64.b64decode(audio_part["data"]), b"normalized wav")
            self.assertIn("transcript", payload["generationConfig"]["responseJsonSchema"]["properties"])
            transcript, intent, lines = replies.pop(0)
            result = dict(transcript=transcript, intent=intent, lines=lines, language="hi",
                          customer="", amount="", vehicle="", complaint="")
            return httpx2.Response(200, json={"candidates": [
                {"content": {"parts": [{"text": json.dumps(result)}]}}
            ]})

        owner_token = "placeholder-32-character-token"
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "MUNIM_DB": str(Path(tmp) / "desktop-audio.sqlite3"), "MUNIM_DEMO": "0",
            "MUNIM_INPUT_MODE": "desktop", "WISPR_API_KEY": "",
            "GOOGLE_APPLICATION_CREDENTIALS": "fake-vertex.json", "MUNIM_OWNER_TOKEN": owner_token,
        }), patch("app.main.normalize", return_value=b"normalized wav"), self.mock_vertex(vertex), TestClient(app) as client:
            self.assertEqual(client.get("/api/config").json()["microphone_provider"], "Gemini")
            owner = client.post("/api/sessions", json={"role": "owner"},
                                headers={"X-Owner-Token": owner_token}).json()["id"]
            route = f"/api/sessions/{owner}"
            first_url = f"{route}/audio/{uuid4()}"
            draft = client.post(first_url, content=b"clip")
            self.assertEqual(draft.status_code, 200, draft.text)
            self.assertEqual(draft.json()["total"], 9200)
            self.assertEqual(client.post(first_url, content=b"clip").json(), draft.json())
            unconfirmed = client.post(f"{route}/audio/{uuid4()}", content=b"clip")
            self.assertEqual(unconfirmed.status_code, 200, unconfirmed.text)
            self.assertNotIn("bill", unconfirmed.json())
            bill = client.post(f"{route}/turn", json={"request_id": str(uuid4()), "action": "confirm"})
            self.assertEqual(bill.json()["bill"]["total"], 9200)
            self.assertEqual(replies, [])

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
            self.assertEqual(req.url.host, "aiplatform.googleapis.com")
            self.assertEqual(req.url.path, "/v1/projects/fake-munim-project/locations/global/"
                             "publishers/google/models/gemini-3.5-flash-lite:generateContent")
            self.assertEqual(req.headers.get("Authorization"), "Bearer fake-vertex-token")
            self.assertNotIn("x-goog-api-key", req.headers)
            self.assertIn("responseJsonSchema", payload["generationConfig"])
            extracted = {
                "intent": "order", "language": "hi", "customer": "", "amount": "",
                "vehicle": "", "complaint": "",
                "lines": [{"spoken": "aata", "quantity": "2", "unit": "kg", "confidence": 1}],
            }
            return httpx2.Response(200, json={"candidates": [
                {"content": {"parts": [{"text": json.dumps(extracted)}]}}
            ]})

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "MUNIM_DB": str(Path(tmp) / "live.sqlite3"), "MUNIM_DEMO": "0",
            "MUNIM_INPUT_MODE": "api",
            "WISPR_API_KEY": "fake-wispr",
            "GOOGLE_APPLICATION_CREDENTIALS": "fake-vertex.json",
            "GEMINI_MODEL": "gemini-3.5-flash-lite",
            "MUNIM_OWNER_TOKEN": "placeholder-32-character-token",
            "MUNIM_UPI_ID": "example@upi",
        }), patch("app.main.normalize", return_value=b"normalized wav"), self.mock_vertex(provider), TestClient(app) as client:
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
                self.assertIn("request", send())
                token = {"X-Owner-Token": "placeholder-32-character-token"}
                self.assertEqual(client.post("/api/owner/requests/1", json={"decision": "accept"}).status_code, 401)
                client.post("/api/owner/requests/1", json={"decision": "accept"}, headers=token)
                bill = client.get(f"/api/sessions/{session}/requests").json()[0]["bill"]
                self.assertEqual(bill["customer"], "Guest")
                self.assertTrue(bill["upi"].startswith("upi://pay?"))
                self.assertIn("am=92.00", bill["upi"])
                self.assertEqual(client.get(bill["qr"]).headers["content-type"], "image/svg+xml")
                self.assertEqual(calls, ["platform-api.wisprflow.ai",
                                        "aiplatform.googleapis.com", "platform-api.wisprflow.ai"])
            finally:
                client.portal.call(stub.aclose)
                app.state.http = original
