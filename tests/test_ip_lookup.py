import asyncio
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

import app.main as main


class FakeIpifyResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeAsyncClient:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def get(self, url, params):
        self.url = url
        self.params = params
        return self.response


class IpLookupTests(unittest.TestCase):
    def test_internal_lookup_keeps_only_private_ipv4_and_does_not_log_values(self):
        entries = {
            "Wi-Fi": [
                SimpleNamespace(family=socket.AF_INET, address="192.168.1.28"),
                SimpleNamespace(family=socket.AF_INET, address="8.8.8.8"),
                SimpleNamespace(family=socket.AF_INET, address="127.0.0.1"),
            ],
            "Ethernet": [SimpleNamespace(family=socket.AF_INET, address="10.0.0.5")],
        }
        with patch.object(main.psutil, "net_if_addrs", return_value=entries), \
             patch.object(main, "audit") as audit:
            result = main.local_ipv4_addresses()
            response = asyncio.run(main.internal_ip_lookup(None))

        self.assertEqual(result, [
            {"interface": "Wi-Fi", "address": "192.168.1.28"},
            {"interface": "Ethernet", "address": "10.0.0.5"},
        ])
        self.assertEqual(response["addresses"], result)
        self.assertFalse(response["external_request"])
        audit.assert_called_once_with("internal_ip_lookup", {"address_count": 2})

    def test_external_lookup_validates_response_and_does_not_log_ip(self):
        client = FakeAsyncClient(FakeIpifyResponse({"ip": "203.0.113.15"}))
        with patch.object(main.httpx, "AsyncClient", return_value=client), \
             patch.object(main, "audit") as audit:
            result = asyncio.run(main.external_ip_lookup(None))

        self.assertEqual(result["address"], "203.0.113.15")
        self.assertEqual(client.url, "https://api.ipify.org")
        self.assertEqual(client.params, {"format": "json"})
        self.assertTrue(result["external_request"])
        audit.assert_called_once_with("external_ip_lookup", {"provider": "api.ipify.org"})
        self.assertNotIn(result["address"], str(audit.call_args))

    def test_external_lookup_rejects_invalid_response(self):
        client = FakeAsyncClient(FakeIpifyResponse({"ip": "not-an-ip"}))
        with patch.object(main.httpx, "AsyncClient", return_value=client), \
             self.assertRaises(main.HTTPException) as caught:
            asyncio.run(main.external_ip_lookup(None))
        self.assertEqual(caught.exception.status_code, 502)

    def test_gui_has_separate_explicit_lookup_buttons(self):
        gui = (main.APP_DIR / "desktop_gui.py").read_text(encoding="utf-8")
        self.assertIn('text="Local IP"', gui)
        self.assertIn('text="Public IP · external"', gui)
        self.assertIn("askyesno", gui)
        self.assertIn("api.ipify.org", gui)
        self.assertIn("queue.SimpleQueue", gui)
        self.assertIn("def _process_ui_queue", gui)

    def test_desktop_message_shutdown_and_opt_in_memory_controls_are_present(self):
        gui = (main.APP_DIR / "desktop_gui.py").read_text(encoding="utf-8")
        self.assertIn('text="WRITE A MESSAGE"', gui)
        self.assertIn('text="Send message  ➤"', gui)
        self.assertIn('text="Stop server"', gui)
        self.assertIn('askyesno("Stop Independent AI"', gui)
        self.assertIn("psutil.process_iter", gui)
        self.assertIn("project_root in command_text", gui)
        self.assertIn('text="Remember selected text"', gui)
        self.assertIn('"Save to Persona memory?"', gui)


if __name__ == "__main__":
    unittest.main()
