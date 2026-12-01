import json
import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

import app.main as main


class DeviceAgentApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "sessions.sqlite3"
        self.db_env = patch.dict(os.environ, {"SESSIONS_DB_PATH": str(self.db)})
        self.db_env.start()
        self.token_patch = patch.object(main, "TOKEN", "test-owner-token")
        self.token_patch.start()
        self.owner = {"Authorization": "Bearer test-owner-token"}

    def tearDown(self):
        self.token_patch.stop()
        self.db_env.stop()
        self.temp.cleanup()

    def pair_agent(self, client):
        private_key = Ed25519PrivateKey.generate()
        code_response = client.post("/api/agents/pairing-code", headers=self.owner)
        self.assertEqual(code_response.status_code, 200)
        paired = client.post("/api/agents/pair", json={
            "code": code_response.json()["code"],
            "device_name": "Test Windows PC",
            "public_key_hex": private_key.public_key().public_bytes_raw().hex(),
        })
        self.assertEqual(paired.status_code, 200)
        return private_key, paired.json()["agent_id"]

    def signed_heartbeat(self, client, private_key, agent_id, report=None, nonce=None,
                         timestamp=None, signature_override=None):
        payload = report or {
            "os_name": "Windows 11",
            "os_build": "test-build",
            "architecture": "AMD64",
            "agent_version": "0.1.0",
            "service_status": "ok",
            "memory_total_mb": 8192,
            "memory_available_mb": 4096,
            "disk_total_mb": 250000,
            "disk_free_mb": 100000,
        }
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        timestamp = timestamp or str(int(time.time()))
        nonce = nonce or uuid.uuid4().hex
        path = f"/api/agents/{agent_id}/heartbeat"
        message = main.agent_signature_message("POST", path, body, timestamp, nonce, agent_id)
        signature = signature_override or private_key.sign(message).hex()
        response = client.post(path, content=body, headers={
            "Content-Type": "application/json",
            "X-Agent-Timestamp": timestamp,
            "X-Agent-Nonce": nonce,
            "X-Agent-Signature": signature,
        })
        return response, nonce

    def test_pairing_is_owner_gated_single_use_and_public_key_is_not_listed(self):
        with TestClient(main.app) as client:
            self.assertEqual(client.post("/api/agents/pairing-code").status_code, 401)
            private_key = Ed25519PrivateKey.generate()
            code = client.post("/api/agents/pairing-code", headers=self.owner).json()["code"]
            request = {
                "code": code,
                "device_name": "Test Windows PC",
                "public_key_hex": private_key.public_key().public_bytes_raw().hex(),
            }
            paired = client.post("/api/agents/pair", json=request)
            self.assertEqual(paired.status_code, 200)
            self.assertEqual(client.post("/api/agents/pair", json=request).status_code, 401)
            self.assertEqual(client.get("/api/agents").status_code, 401)
            listed = client.get("/api/agents", headers=self.owner).json()
            self.assertEqual(len(listed), 1)
            self.assertNotIn("public_key_hex", listed[0])
            self.assertFalse(listed[0]["online"])

    def test_signed_heartbeat_saves_only_allowed_health_fields_and_rejects_replay(self):
        with TestClient(main.app) as client:
            private_key, agent_id = self.pair_agent(client)
            response, nonce = self.signed_heartbeat(client, private_key, agent_id)
            self.assertEqual(response.status_code, 200, response.text)
            listed = client.get("/api/agents", headers=self.owner).json()
            self.assertTrue(listed[0]["online"])
            self.assertEqual(listed[0]["health"]["service_status"], "ok")
            self.assertNotIn("hostname", listed[0]["health"])
            replay, _ = self.signed_heartbeat(client, private_key, agent_id, nonce=nonce)
            self.assertEqual(replay.status_code, 409)

    def test_invalid_signature_stale_timestamp_extra_fields_and_inconsistent_values_fail(self):
        with TestClient(main.app) as client:
            private_key, agent_id = self.pair_agent(client)
            bad, _ = self.signed_heartbeat(client, private_key, agent_id, timestamp="1000000000")
            self.assertEqual(bad.status_code, 401)
            bad_signature, _ = self.signed_heartbeat(
                client, private_key, agent_id, signature_override="00" * 64
            )
            self.assertEqual(bad_signature.status_code, 401)

            extra = {
                "os_name": "Windows 11", "os_build": "test-build", "architecture": "AMD64",
                "agent_version": "0.1.0", "service_status": "ok", "memory_total_mb": 8192,
                "memory_available_mb": 4096, "disk_total_mb": 250000, "disk_free_mb": 100000,
                "file_contents": "must be rejected",
            }
            response, _ = self.signed_heartbeat(client, private_key, agent_id, report=extra)
            self.assertEqual(response.status_code, 422)

            inconsistent = {
                "os_name": "Windows 11", "os_build": "test-build", "architecture": "AMD64",
                "agent_version": "0.1.0", "service_status": "ok", "memory_total_mb": 1024,
                "memory_available_mb": 2048, "disk_total_mb": 250000, "disk_free_mb": 100000,
            }
            response, _ = self.signed_heartbeat(client, private_key, agent_id, report=inconsistent)
            self.assertEqual(response.status_code, 422)

    def test_rate_limit_and_revocation(self):
        with TestClient(main.app) as client:
            private_key, agent_id = self.pair_agent(client)
            first, _ = self.signed_heartbeat(client, private_key, agent_id)
            self.assertEqual(first.status_code, 200)
            limited, _ = self.signed_heartbeat(client, private_key, agent_id)
            self.assertEqual(limited.status_code, 429)
            self.assertEqual(client.delete(f"/api/agents/{agent_id}", headers=self.owner).status_code, 200)
            revoked, _ = self.signed_heartbeat(client, private_key, agent_id)
            self.assertEqual(revoked.status_code, 401)


if __name__ == "__main__":
    unittest.main()
