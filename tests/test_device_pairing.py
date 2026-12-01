import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.main as main


class OwnerApprovedDevicePairingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "sessions.sqlite3"
        self.db_patch = patch.dict(os.environ, {"SESSIONS_DB_PATH": str(self.db)})
        self.db_patch.start()
        self.token_patch = patch.object(main, "TOKEN", "owner-test-token")
        self.token_patch.start()
        self.owner = {"Authorization": "Bearer owner-test-token"}
        main.DEVICE_PAIRING_DELIVERY_TOKENS.clear()

    def tearDown(self):
        main.DEVICE_PAIRING_DELIVERY_TOKENS.clear()
        self.token_patch.stop()
        self.db_patch.stop()
        self.temp.cleanup()

    def test_code_creates_pending_request_and_owner_approval_is_required(self):
        with TestClient(main.app) as client:
            code_response = client.post("/api/devices/pairing-code", headers=self.owner)
            self.assertEqual(code_response.status_code, 200)
            code = code_response.json()["code"]
            request_response = client.post("/api/devices/pair", json={
                "code": code, "device_name": "My iPhone",
            })
            self.assertEqual(request_response.status_code, 200, request_response.text)
            request_id = request_response.json()["request_id"]
            self.assertEqual(request_response.json()["status"], "pending")
            self.assertEqual(client.get("/api/devices/pair-status/" + request_id).json(), {"status": "pending"})
            self.assertEqual(client.get("/api/devices", headers=self.owner).json(), [])

            requests = client.get("/api/devices/pair-requests", headers=self.owner)
            self.assertEqual(requests.status_code, 200)
            self.assertEqual(requests.json()[0]["name"], "My iPhone")
            self.assertEqual(client.post(f"/api/devices/pair-requests/{request_id}/approve").status_code, 401)

            approved = client.post(f"/api/devices/pair-requests/{request_id}/approve", headers=self.owner)
            self.assertEqual(approved.status_code, 200, approved.text)
            first_delivery = client.get("/api/devices/pair-status/" + request_id).json()
            self.assertEqual(first_delivery["status"], "approved")
            self.assertEqual(len(first_delivery["device_token"]), 43)
            self.assertEqual(client.get("/api/devices/pair-status/" + request_id).json(), first_delivery)
            self.assertEqual(client.post("/api/devices/pair-status/" + request_id + "/received",
                                         headers={"Authorization": "Bearer " + first_delivery["device_token"]}).status_code, 200)
            self.assertEqual(client.post("/api/devices/pair-status/" + request_id + "/received").status_code, 401)
            self.assertEqual(client.get("/api/devices/pair-status/" + request_id).json(), {"status": "delivered"})
            self.assertEqual(len(client.get("/api/devices", headers=self.owner).json()), 1)

    def test_rejected_or_reused_code_never_creates_device_access(self):
        with TestClient(main.app) as client:
            code = client.post("/api/devices/pairing-code", headers=self.owner).json()["code"]
            response = client.post("/api/devices/pair", json={"code": code, "device_name": "Unknown phone"})
            self.assertEqual(response.status_code, 200)
            request_id = response.json()["request_id"]
            second_use = client.post("/api/devices/pair", json={"code": code, "device_name": "Other phone"})
            self.assertEqual(second_use.status_code, 401)
            rejected = client.post(f"/api/devices/pair-requests/{request_id}/reject", headers=self.owner)
            self.assertEqual(rejected.status_code, 200)
            self.assertEqual(client.get("/api/devices/pair-status/" + request_id).json(), {"status": "rejected"})
            self.assertEqual(client.get("/api/devices", headers=self.owner).json(), [])

    def test_undelivered_approved_token_expires_and_revokes_the_new_identity(self):
        with TestClient(main.app) as client:
            code = client.post("/api/devices/pairing-code", headers=self.owner).json()["code"]
            request = client.post("/api/devices/pair", json={"code": code, "device_name": "My tablet"}).json()
            approved = client.post(
                f"/api/devices/pair-requests/{request['request_id']}/approve", headers=self.owner,
            )
            self.assertEqual(approved.status_code, 200)
            main.DEVICE_PAIRING_DELIVERY_TOKENS[request["request_id"]] = ("unavailable-token", time.monotonic() - 1)
            status = client.get(f"/api/devices/pair-status/{request['request_id']}")
            self.assertEqual(status.json(), {"status": "expired"})
            self.assertEqual(client.get("/api/devices", headers=self.owner).json(), [])


if __name__ == "__main__":
    unittest.main()
