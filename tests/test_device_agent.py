import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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
        mib = 1024**2
        home = Path("synthetic-home")
        memory = SimpleNamespace(total=8192 * mib, available=4096 * mib)
        disk = SimpleNamespace(total=102400 * mib, free=51200 * mib)
        with patch.object(device_agent.Path, "home", return_value=home), \
                patch.object(device_agent.psutil, "virtual_memory", return_value=memory) as memory_call, \
                patch.object(device_agent.psutil, "disk_usage", return_value=disk) as disk_call, \
                patch.object(device_agent.platform, "system", return_value="SyntheticOS"), \
                patch.object(device_agent.platform, "version", return_value="synthetic-build"), \
                patch.object(device_agent.platform, "machine", return_value="synthetic-arch"), \
                patch.object(device_agent.httpx, "Client") as http_client:
            client = http_client.return_value.__enter__.return_value
            client.get.return_value = SimpleNamespace(status_code=200)
            report = device_agent.build_health_report()

        memory_call.assert_called_once_with()
        disk_call.assert_called_once_with(str(home))
        http_client.assert_called_once_with(trust_env=False, timeout=1.5)
        client.get.assert_called_once_with("http://127.0.0.1:8000/api/health")
        self.assertEqual(report, {
            "os_name": "SyntheticOS", "os_build": "synthetic-build",
            "architecture": "synthetic-arch", "agent_version": device_agent.AGENT_VERSION,
            "service_status": "ok", "memory_total_mb": 8192, "memory_available_mb": 4096,
            "disk_total_mb": 102400, "disk_free_mb": 51200,
        })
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
