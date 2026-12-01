import asyncio
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app.main as main


class PersonaKnowledgeBaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env_patch = patch.dict(os.environ, {
            "SESSIONS_DB_PATH": str(self.root / "sessions.sqlite3"),
            "USAGE_DB_PATH": str(self.root / "usage.sqlite3"),
        })
        self.env_patch.start()
        self.token_patch = patch.object(main, "TOKEN", "owner-knowledge-test-token")
        self.token_patch.start()
        self.owner = {"Authorization": "Bearer owner-knowledge-test-token"}

    def tearDown(self):
        self.token_patch.stop()
        self.env_patch.stop()
        self.temp.cleanup()

    def create_approved_note(self, client, *, title="Private network setup", content="Keep router changes local."):
        response = client.post("/api/knowledge/notes", headers=self.owner, json={
            "title": title, "content": content, "source": "Verified project setup",
            "verification_status": "verified",
        })
        self.assertEqual(response.status_code, 200, response.text)
        note = response.json()
        self.assertEqual(note["status"], "draft")
        approved = client.post(f"/api/knowledge/notes/{note['id']}/approve", headers=self.owner)
        self.assertEqual(approved.status_code, 200, approved.text)
        return note

    def test_notes_are_owner_only_and_require_approval_for_retrieval(self):
        with TestClient(main.app) as client:
            self.assertEqual(client.get("/api/knowledge/notes").status_code, 401)
            draft = client.post("/api/knowledge/notes", headers=self.owner, json={
                "title": "Network setup", "content": "Use the Private profile only after owner confirmation.",
                "source": "Network runbook", "verification_status": "verified",
            })
            self.assertEqual(draft.status_code, 200, draft.text)
            note = draft.json()
            self.assertEqual(note["status"], "draft")
            self.assertEqual(main.retrieve_local_knowledge("How should I check network setup?"), ("", []))

            with patch.object(main, "authenticate_paired_device", return_value="paired-phone"):
                phone = client.get("/api/knowledge/notes", headers={"Authorization": "Bearer paired-token"})
            self.assertEqual(phone.status_code, 401)

            approved = client.post(f"/api/knowledge/notes/{note['id']}/approve", headers=self.owner)
            self.assertEqual(approved.status_code, 200)
            context, used_ids = main.retrieve_local_knowledge("How should I check network setup?")
            self.assertEqual(used_ids, [note["id"]])
            self.assertIn("Private profile", context)
            self.assertIn("Network runbook", context)

            archive = client.post(f"/api/knowledge/notes/{note['id']}/archive", headers=self.owner)
            self.assertEqual(archive.status_code, 200)
            self.assertEqual(main.retrieve_local_knowledge("How should I check network setup?"), ("", []))

    def test_edit_requires_reapproval_and_audit_does_not_store_note_content(self):
        private_marker = "LOCAL_NOTE_CONTENT_MARKER_DO_NOT_AUDIT"
        with TestClient(main.app) as client:
            note = self.create_approved_note(client, content=private_marker)
            updated = client.put(f"/api/knowledge/notes/{note['id']}", headers=self.owner, json={
                "title": "Edited setup", "content": private_marker, "source": "Updated source",
                "verification_status": "verified",
            })
            self.assertEqual(updated.status_code, 200, updated.text)
            self.assertEqual(updated.json()["status"], "draft")
            self.assertEqual(main.retrieve_local_knowledge("How does setup work?"), ("", []))
            with closing(__import__("sqlite3").connect(self.root / "sessions.sqlite3")) as conn:
                events = " ".join(row[0] for row in conn.execute("SELECT details_json FROM audit_events"))
            self.assertNotIn(private_marker, events)
            self.assertIn(note["id"], events)

    def test_local_chat_gets_notes_but_cloud_chat_does_not(self):
        local_marker = "LOCAL_CONTEXT_MARKER"
        cloud_marker = "CLOUD_CONTEXT_MUST_NOT_BE_SENT"
        with TestClient(main.app) as client:
            self.create_approved_note(client, title="Local project network", content=local_marker)
            local_model = AsyncMock(return_value="Local response")
            with patch.object(main, "MODE", "local"), patch.object(main, "ask_ollama", local_model):
                local_result = asyncio.run(main.chat(main.ChatRequest(
                    message="How do I check the project network notes?",
                ), None))
            self.assertEqual(local_result["provider"], "ollama")
            self.assertIn(local_marker, local_model.await_args.args[0])

            self.create_approved_note(client, title="Architecture decisions", content=cloud_marker)
            cloud_model = AsyncMock(return_value=("Cloud response", {
                "prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9,
            }))
            local_model.reset_mock()
            with patch.object(main, "MODE", "hybrid"), \
                 patch.object(main, "CLOUD_BASE_URL", "https://cloud.test"), \
                 patch.object(main, "CLOUD_MODEL", "test-model"), \
                 patch.object(main, "CLOUD_API_KEY", "test-key"), \
                 patch.object(main, "ask_cloud", cloud_model), \
                 patch.object(main, "ask_ollama", local_model), \
                 patch.object(main, "reserve_cloud_budget", return_value=("reservation", 100, 0.01)), \
                 patch.object(main, "record_cloud_usage"), \
                 patch.object(main, "cloud_cost", return_value=0.01):
                cloud_result = asyncio.run(main.chat(main.ChatRequest(
                    message="Design a system for architecture decisions.",
                    allow_cloud=True, allow_sensitive_cloud=True,
                ), None))
            self.assertEqual(cloud_result["provider"], "cloud")
            self.assertNotIn(cloud_marker, cloud_model.await_args.args[0])
            self.assertNotIn("Owner-approved local knowledge notes", cloud_model.await_args.args[0])
            local_model.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
