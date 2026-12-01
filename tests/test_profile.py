import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app.main as main


class AssistantProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {"SESSIONS_DB_PATH": str(self.root / "sessions.sqlite3")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_profile_persists_and_rejects_stale_updates(self):
        with TestClient(main.app) as client:
            self.assertEqual(client.get("/api/profile").status_code, 401)
            owner = {"Authorization": f"Bearer {main.TOKEN}"}
            profile = client.get("/api/profile", headers=owner).json()
            self.assertEqual(profile["name"], "Persona")
            payload = {**profile, "name": "Persona", "memory": "Prefer concise replies."}
            saved = client.put("/api/profile", headers=owner, json=payload)
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(main.read_assistant_profile()["memory"], payload["memory"])
            self.assertEqual(client.put("/api/profile", headers=owner, json=payload).status_code, 409)
            payload["name"] = "   "
            self.assertEqual(client.put("/api/profile", headers=owner, json=payload).status_code, 422)

    def test_explicit_memory_save_appends_once_and_requires_owner(self):
        owner = {"Authorization": f"Bearer {main.TOKEN}"}
        with TestClient(main.app) as client:
            saved = client.post("/api/profile/memory", headers=owner,
                                json={"content": "Prefers concise project updates."})
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json()["memory"], "Prefers concise project updates.")
            duplicate = client.post("/api/profile/memory", headers=owner,
                                    json={"content": "Prefers concise project updates."})
            self.assertEqual(duplicate.json()["revision"], saved.json()["revision"])
            with patch.object(main, "authenticate_paired_device", return_value="phone"):
                denied = client.post("/api/profile/memory",
                                     headers={"Authorization": "Bearer paired-token"},
                                     json={"content": "Phone should not update memory."})
            self.assertEqual(denied.status_code, 401)

    def test_phone_can_read_profile_but_cannot_modify_it(self):
        with TestClient(main.app) as client, patch.object(main, "authenticate_paired_device", return_value="phone"):
            headers = {"Authorization": "Bearer paired-device-test"}
            profile = client.get("/api/profile", headers=headers)
            self.assertEqual(profile.status_code, 200)
            self.assertEqual(client.put("/api/profile", headers=headers, json=profile.json()).status_code, 401)

    def test_sensitive_saved_context_blocks_cloud_without_second_approval(self):
        profile = main.read_assistant_profile()
        asyncio.run(main.update_assistant_profile(main.AssistantProfileUpdate(
            **{**profile, "memory": "Contact owner@example.com"}
        ), None))
        local = AsyncMock(return_value="Local reply")
        cloud = AsyncMock(return_value=("Cloud reply", {}))
        with patch.object(main, "MODE", "hybrid"), patch.object(main, "CLOUD_BASE_URL", "https://test.invalid"), \
             patch.object(main, "CLOUD_MODEL", "test"), patch.object(main, "CLOUD_API_KEY", "test"), \
             patch.object(main, "ask_ollama", local), patch.object(main, "ask_cloud", cloud):
            result = asyncio.run(main.chat(main.ChatRequest(
                message="Design a system", allow_cloud=True, allow_sensitive_cloud=False
            ), None))
        self.assertEqual(result["provider"], "ollama")
        cloud.assert_not_awaited()
        self.assertIn("owner@example.com", local.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
