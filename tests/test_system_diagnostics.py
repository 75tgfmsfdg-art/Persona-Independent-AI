from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.main as main


class FakeOllamaResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"models": [{"name": main.LOCAL_MODEL}]}


class FakeOllamaClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def get(self, url):
        self.url = url
        return FakeOllamaResponse()


class SystemDiagnosticsTests(unittest.TestCase):
    def test_diagnostics_are_owner_only_and_read_only(self):
        memory = SimpleNamespace(total=8 * 1024**3, available=2 * 1024**3, percent=75.0)
        disk = SimpleNamespace(total=500 * 1024**3, free=100 * 1024**3, percent=80.0)
        processes = [
            SimpleNamespace(info={"name": "small.exe", "memory_info": SimpleNamespace(rss=10 * 1024**2)}),
            SimpleNamespace(info={"name": "large.exe", "memory_info": SimpleNamespace(rss=200 * 1024**2)}),
        ]
        ollama_client = FakeOllamaClient()

        with TestClient(main.app) as client:
            self.assertEqual(client.get("/api/system").status_code, 401)
            owner = {"Authorization": f"Bearer {main.TOKEN}"}
            with patch.object(main.psutil, "virtual_memory", return_value=memory), \
                 patch.object(main.psutil, "disk_usage", return_value=disk), \
                 patch.object(main.psutil, "process_iter", return_value=processes), \
                 patch.object(main.psutil, "cpu_count", return_value=4), \
                 patch.object(main.psutil, "cpu_percent", return_value=35.0), \
                 patch.object(main.httpx, "AsyncClient", return_value=ollama_client), \
                 patch.object(main, "audit"):
                response = client.get("/api/system", headers=owner)

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertTrue(result["read_only"])
        self.assertEqual(result["cpu_usage_percent"], 35.0)
        self.assertEqual(result["memory_usage_percent"], 75.0)
        self.assertEqual(result["top_memory_processes"][0]["name"], "large.exe")
        self.assertNotIn("command_line", result["top_memory_processes"][0])
        self.assertTrue(result["ollama"]["reachable"])
        self.assertTrue(result["ollama"]["model_installed"])
        self.assertEqual(ollama_client.url, f"{main.OLLAMA_BASE_URL}/api/tags")


if __name__ == "__main__":
    unittest.main()
