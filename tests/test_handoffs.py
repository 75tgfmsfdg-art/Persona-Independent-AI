from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.main as main


class CrossProjectHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "sessions.sqlite3"
        self.catalog = self.root / "catalog.json"
        self.catalog.write_text(json.dumps({"groups": [{"id": "persona-independent-ai"}]}), encoding="utf-8")
        self.owner = {"Authorization": "Bearer handoff-owner-token"}
        self.token_patch = patch.object(main, "TOKEN", "handoff-owner-token")
        self.catalog_patch = patch.object(main, "PROJECT_CATALOG_FILE", self.catalog)
        self.db_patch = patch.dict(os.environ, {"SESSIONS_DB_PATH": str(self.db)})
        self.token_patch.start()
        self.catalog_patch.start()
        self.db_patch.start()
        self.worker_patch = patch.object(main, "background_job_worker", new=self._idle_worker)
        self.worker_patch.start()
        self.client_ctx = TestClient(main.app)
        self.client = self.client_ctx.__enter__()

    @staticmethod
    async def _idle_worker():
        await asyncio.Event().wait()

    def tearDown(self):
        self.client_ctx.__exit__(None, None, None)
        self.worker_patch.stop()
        self.db_patch.stop()
        self.catalog_patch.stop()
        self.token_patch.stop()
        self.temp.cleanup()

    def packet(self, *, action_mode="read_only_check", job_type="todo_summary", objective="Safe local checkpoint"):
        action = {
            "action_id": "check-todo",
            "description": "Summarize the fixed local TODO file.",
            "mode": action_mode,
            "project_id": "persona-independent-ai",
        }
        if job_type is not None:
            action["job_type"] = job_type
        return {
            "schema_version": 1,
            "handoff_id": str(uuid.uuid4()),
            "created_at": "2026-11-30T12:00:00Z",
            "title": "Safe checkpoint",
            "priority": "normal",
            "project_refs": [{"project_id": "persona-independent-ai", "todo_refs": []}],
            "objective": objective,
            "progress": {"summary": "No action has run yet.", "completed": [], "evidence_refs": []},
            "next_actions": [action],
            "stop_conditions": ["Stop before changes."],
            "owner_decisions_needed": [],
            "contains_secrets": False,
            "source_content_is_untrusted": True,
        }

    def test_import_is_owner_only_pending_and_idempotent(self):
        packet = self.packet()
        raw = json.dumps(packet)
        no_auth = self.client.post("/api/handoffs/import", content=raw, headers={"Content-Type": "application/json"})
        self.assertEqual(no_auth.status_code, 401)
        response = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=raw)
        self.assertEqual(response.status_code, 200, response.text)
        imported = response.json()
        self.assertEqual(imported["status"], "pending_review")
        self.assertEqual(imported["actions"][0]["status"], "pending")
        self.assertEqual(imported["actions"][0]["background_job_id"], None)
        duplicate = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=raw)
        self.assertEqual(duplicate.status_code, 200)
        self.assertTrue(duplicate.json()["duplicate"])
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM persona_background_jobs").fetchone()[0], 0)

    def test_rejects_oversized_unknown_project_traversal_and_secret_content(self):
        oversized = self.client.post("/api/handoffs/import", headers=self.owner, content=b" " * 32769)
        self.assertEqual(oversized.status_code, 413)
        unknown = self.packet()
        unknown["project_refs"][0]["project_id"] = "unlisted-project"
        response = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=json.dumps(unknown))
        self.assertEqual(response.status_code, 422)
        traversal = self.packet()
        traversal["progress"]["evidence_refs"] = [{"project_id": "persona-independent-ai", "relative_path": "../../secret.txt", "description": "ref"}]
        response = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=json.dumps(traversal))
        self.assertEqual(response.status_code, 422)
        secret = self.packet(objective="cloud_api_key=abcdefghijk123")
        response = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=json.dumps(secret))
        self.assertEqual(response.status_code, 422)
        for sensitive in ("support alice@example.com", "Bearer abcdefghijklmnopqrstuvwxyz123456", "sk-proj-EXAMPLE-ONLY-not-a-secret"):
            packet = self.packet(objective=sensitive)
            response = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=json.dumps(packet))
            self.assertEqual(response.status_code, 422)
        arbitrary_job = self.packet(job_type="shell")
        response = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=json.dumps(arbitrary_job))
        self.assertEqual(response.status_code, 422)
        duplicate_keys = b'{"schema_version":1,"schema_version":1}'
        response = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=duplicate_keys)
        self.assertEqual(response.status_code, 422)

    def test_owner_acceptance_and_separate_action_run_gate_fixed_job(self):
        packet = self.packet()
        import_response = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=json.dumps(packet))
        self.assertEqual(import_response.status_code, 200, import_response.text)
        imported = import_response.json()
        self.assertIn("handoff_id", imported, import_response.text)
        handoff_id = imported["handoff_id"]
        action_url = f"/api/handoffs/{handoff_id}/actions/check-todo/run"
        self.assertEqual(self.client.post(action_url, headers=self.owner, json={}).status_code, 409)
        accepted = self.client.post(f"/api/handoffs/{handoff_id}/decision", headers=self.owner, json={"decision": "accept"})
        self.assertEqual(accepted.status_code, 200)
        queued = self.client.post(action_url, headers=self.owner, json={})
        self.assertEqual(queued.status_code, 200, queued.text)
        self.assertEqual(queued.json()["task"]["job_type"], "todo_summary")
        with closing(sqlite3.connect(self.db)) as conn:
            row = conn.execute("SELECT job_type,payload_json,status FROM persona_background_jobs").fetchone()
        self.assertEqual(row, ("todo_summary", "{}", "queued"))

    def test_non_read_only_actions_remain_review_only(self):
        packet = self.packet(action_mode="analyze", job_type=None)
        imported = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=json.dumps(packet)).json()
        handoff_id = imported["handoff_id"]
        self.client.post(f"/api/handoffs/{handoff_id}/decision", headers=self.owner, json={"decision": "accept"})
        response = self.client.post(f"/api/handoffs/{handoff_id}/actions/check-todo/run", headers=self.owner, json={})
        self.assertEqual(response.status_code, 403)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM persona_background_jobs").fetchone()[0], 0)

    def test_unresolved_owner_decisions_block_actions(self):
        packet = self.packet()
        packet["owner_decisions_needed"] = ["Confirm the project owner choice."]
        imported = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=json.dumps(packet)).json()
        handoff_id = imported["handoff_id"]
        self.client.post(f"/api/handoffs/{handoff_id}/decision", headers=self.owner, json={"decision": "accept"})
        response = self.client.post(f"/api/handoffs/{handoff_id}/actions/check-todo/run", headers=self.owner, json={})
        self.assertEqual(response.status_code, 409)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM persona_background_jobs").fetchone()[0], 0)

    def test_paired_status_redacts_packet_and_can_only_request_review(self):
        packet = self.packet(objective="private objective canary")
        imported = self.client.post("/api/handoffs/import", headers={**self.owner, "Content-Type": "application/json"}, content=json.dumps(packet)).json()
        with patch.object(main, "authenticate_paired_device", return_value="paired-test-device"):
            phone = {"Authorization": "Bearer paired-device-token"}
            status = self.client.get("/api/handoffs/status", headers=phone)
            self.assertEqual(status.status_code, 200)
            self.assertNotIn("private objective canary", status.text)
            self.assertNotIn("Safe checkpoint", status.text)
            self.assertEqual(self.client.get(f"/api/handoffs/{imported['handoff_id']}", headers=phone).status_code, 401)
            request = self.client.post(f"/api/handoffs/{imported['handoff_id']}/request-approval", headers=phone, json={})
            self.assertEqual(request.status_code, 200)
            self.assertEqual(self.client.post(f"/api/handoffs/{imported['handoff_id']}/decision", headers=phone, json={"decision": "accept"}).status_code, 401)


if __name__ == "__main__":
    unittest.main()

