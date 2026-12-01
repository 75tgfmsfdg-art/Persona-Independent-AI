import asyncio
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app.main as main


class SessionPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.session_db = self.root / "sessions.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_messages_survive_database_reopen_and_local_context_is_bounded(self):
        with patch.dict(os.environ, {"SESSIONS_DB_PATH": str(self.session_db)}):
            session = main.create_chat_session()
            session_id = session["id"]
            main.save_chat_message(session_id, "user", "Remember the blue bicycle.")
            main.save_chat_message(session_id, "assistant", "I will remember it in this local session.",
                                   provider="ollama", model="test-local", route_reason="local_mode")

            # A new connection models an application restart.
            saved = main.get_chat_session(session_id)
            self.assertEqual(saved["title"], "Remember the blue bicycle.")
            self.assertEqual([m["role"] for m in saved["messages"]], ["user", "assistant"])
            context = main.local_context_messages(
                "system prompt", "What color was it?", saved["messages"]
            )
            self.assertEqual([m["role"] for m in context], ["system", "user", "assistant", "user"])
            self.assertEqual(context[-1]["content"], "What color was it?")

    def test_chat_response_and_turns_are_saved_to_selected_session(self):
        with patch.dict(os.environ, {
            "SESSIONS_DB_PATH": str(self.session_db),
        }):
            session = main.create_chat_session()
            model = AsyncMock(return_value="The local answer.")
            request = main.ChatRequest(message="Give me a short local answer.", session_id=session["id"])
            with patch.object(main, "MODE", "local"), patch.object(main, "ask_ollama", model):
                result = asyncio.run(main.chat(request, None))

            self.assertEqual(result["session_id"], session["id"])
            self.assertEqual(result["answer"], "The local answer.")
            saved = main.get_chat_session(session["id"])
            self.assertEqual([m["role"] for m in saved["messages"]], ["user", "assistant"])

    def test_authenticated_session_api_create_read_delete(self):
        with patch.dict(os.environ, {
            "SESSIONS_DB_PATH": str(self.session_db),
        }):
            with TestClient(main.app) as client:
                headers = {"Authorization": f"Bearer {main.TOKEN}"}
                created = client.post("/api/sessions", headers=headers,
                                      json={"title": "Desktop test session"})
                self.assertEqual(created.status_code, 200)
                session_id = created.json()["id"]
                listed = client.get("/api/sessions", headers=headers)
                self.assertEqual(listed.status_code, 200)
                self.assertEqual(listed.json()[0]["id"], session_id)
                read = client.get(f"/api/sessions/{session_id}", headers=headers)
                self.assertEqual(read.json()["title"], "Desktop test session")
                deleted = client.delete(f"/api/sessions/{session_id}", headers=headers)
                self.assertEqual(deleted.status_code, 200)
                self.assertEqual(client.get(f"/api/sessions/{session_id}", headers=headers).status_code, 404)

    def test_proposals_and_audit_events_survive_database_reopen(self):
        with patch.dict(os.environ, {"SESSIONS_DB_PATH": str(self.session_db)}):
            owner = {"Authorization": f"Bearer {main.TOKEN}"}
            payload = {
                "title": "Review a safe configuration change",
                "description": "Prepare a proposal for owner review.",
                "target_device": "local", "risk": "low",
            }
            with TestClient(main.app) as client:
                created = client.post("/api/proposals", headers=owner, json=payload)
                self.assertEqual(created.status_code, 200)
                proposal_id = created.json()["id"]
                approved = client.post(f"/api/proposals/{proposal_id}/approve", headers=owner)
                self.assertEqual(approved.status_code, 200)
                self.assertIn("No computer changes were executed", approved.json()["message"])

            # A fresh client reads persisted state through new SQLite connections.
            with TestClient(main.app) as client:
                saved = client.get("/api/proposals", headers=owner)
                self.assertEqual(saved.status_code, 200)
                proposal = next(item for item in saved.json() if item["id"] == proposal_id)
                self.assertEqual(proposal["status"], "approved")
                self.assertIn("updated_at", proposal)

            with closing(sqlite3.connect(self.session_db)) as conn, conn:
                events = conn.execute(
                    "SELECT event, details_json FROM audit_events ORDER BY id"
                ).fetchall()
            self.assertEqual([row[0] for row in events], ["proposal_created", "proposal_approved_no_execution"])
            self.assertIn(proposal_id, events[0][1])

    def test_mobile_companion_page_loads_and_does_not_persist_api_token(self):
        with TestClient(main.app) as client:
            response = client.get("/mobile")
        self.assertEqual(response.status_code, 200)
        self.assertIn('name="viewport"', response.text)
        self.assertIn("PHONE COMPANION", response.text)
        self.assertIn('"Authorization":"Bearer "+apiToken', response.text)
        self.assertIn("qrAutoStart=true;connect()", response.text)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertNotIn("localStorage.setItem", response.text)

    def test_phone_pairing_is_one_time_scoped_and_revocable_and_remote_http_is_blocked(self):
        with patch.dict(os.environ, {"SESSIONS_DB_PATH": str(self.session_db)}):
            local_client = TestClient(main.app)
            secure_phone = TestClient(main.app, base_url="https://testserver",
                                      client=("192.168.1.44", 54321))
            plain_phone = TestClient(main.app, base_url="http://testserver",
                                     client=("192.168.1.44", 54321))
            owner = {"Authorization": f"Bearer {main.TOKEN}"}
            code_response = local_client.post("/api/devices/pairing-code", headers=owner, json={})
            self.assertEqual(code_response.status_code, 200)
            code = code_response.json()["code"]

            plain = plain_phone.get("/mobile")
            self.assertEqual(plain.status_code, 426)
            paired_response = secure_phone.post("/api/devices/pair", json={"code": code, "device_name": "Test iPhone"})
            self.assertEqual(paired_response.status_code, 200)
            pairing_request = paired_response.json()
            self.assertEqual(pairing_request["status"], "pending")
            self.assertEqual(secure_phone.get("/api/sessions").status_code, 401)
            owner_requests = local_client.get("/api/devices/pair-requests", headers=owner)
            self.assertEqual(owner_requests.status_code, 200)
            self.assertEqual(owner_requests.json()[0]["name"], "Test iPhone")
            approved = local_client.post(
                f"/api/devices/pair-requests/{pairing_request['request_id']}/approve", headers=owner,
            )
            self.assertEqual(approved.status_code, 200)
            delivery = secure_phone.get(
                f"/api/devices/pair-status/{pairing_request['request_id']}"
            ).json()
            self.assertEqual(delivery["status"], "approved")
            paired = {"device_id": approved.json()["device_id"], "device_token": delivery["device_token"]}
            self.assertEqual(secure_phone.post(
                f"/api/devices/pair-status/{pairing_request['request_id']}/received",
                headers={"Authorization": "Bearer " + delivery["device_token"]},
            ).status_code, 200)
            device_auth = {"Authorization": f"Bearer {paired['device_token']}"}

            self.assertEqual(secure_phone.get("/api/health", headers=device_auth).status_code, 200)
            self.assertEqual(secure_phone.get("/api/sessions", headers=device_auth).status_code, 200)
            created = secure_phone.post("/api/sessions", headers=device_auth, json={"title": "Phone session"})
            self.assertEqual(created.status_code, 200)
            self.assertEqual(secure_phone.get("/api/system", headers=device_auth).status_code, 401)
            self.assertEqual(secure_phone.get("/api/ip/internal", headers=device_auth).status_code, 401)
            self.assertEqual(secure_phone.get("/api/usage", headers=device_auth).status_code, 401)
            self.assertEqual(secure_phone.get("/api/devices", headers=device_auth).status_code, 401)

            listed = local_client.get("/api/devices", headers=owner)
            self.assertEqual(listed.status_code, 200)
            self.assertEqual(listed.json()[0]["name"], "Test iPhone")
            self.assertNotIn("device_token", listed.text)
            self.assertEqual(secure_phone.post("/api/devices/pair", json={"code": code}).status_code, 401)

            revoked = local_client.delete(f"/api/devices/{paired['device_id']}", headers=owner)
            self.assertEqual(revoked.status_code, 200)
            self.assertEqual(secure_phone.get("/api/sessions", headers=device_auth).status_code, 401)


if __name__ == "__main__":
    unittest.main()
