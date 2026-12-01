import os
import unittest

import device_agent
import app.main as main


class DeviceAgentClientTests(unittest.TestCase):
    def test_control_plane_url_requires_https_except_loopback_development(self):
        self.assertEqual(
            device_agent.normalize_server_url("https://ai.example.test/"),
            "https://ai.example.test",
        )
        self.assertEqual(
            device_agent.normalize_server_url("http://127.0.0.1:8000"),
            "http://127.0.0.1:8000",
        )
        for value in (
            "http://ai.example.test",
            "https://user:password@ai.example.test",
            "https://ai.example.test/api",
            "https://ai.example.test/?token=secret",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                device_agent.normalize_server_url(value)

    def test_client_signature_format_matches_control_plane(self):
        body = b'{"service_status":"ok"}'
        values = ("POST", "/api/agents/abc/heartbeat", body, "1795200000", "a" * 32, "abc")
        self.assertEqual(device_agent.signature_message(*values), main.agent_signature_message(*values))

    def test_report_has_only_the_allowlisted_health_fields(self):
        report = device_agent.build_health_report()
        self.assertEqual(
            set(report),
            {
                "os_name", "os_build", "architecture", "agent_version", "service_status",
                "memory_total_mb", "memory_available_mb", "disk_total_mb", "disk_free_mb",
            },
        )
        self.assertNotIn("hostname", report)
        self.assertNotIn("file_contents", report)

    @unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
    def test_private_key_is_protected_for_current_windows_user(self):
        secret = bytes(range(32))
        encrypted = device_agent.protect_private_key(secret)
        self.assertNotEqual(encrypted, secret)
        self.assertEqual(device_agent.unprotect_private_key(encrypted), secret)


if __name__ == "__main__":
    unittest.main()
