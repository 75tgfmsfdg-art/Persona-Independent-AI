import asyncio
import unittest
from unittest.mock import patch

from app import main


class FakeResponse:
    def raise_for_status(self):
        pass

    @staticmethod
    def json():
        return {"message": {"content": "local reply"}}


class FakeAsyncClient:
    requests = []

    def __init__(self, *, timeout):
        self.timeout = timeout

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def post(self, url, *, json):
        self.requests.append((url, json))
        return FakeResponse()


class OllamaRetentionTests(unittest.TestCase):
    def test_configured_keep_alive_is_sent_to_ollama(self):
        FakeAsyncClient.requests.clear()
        with patch.object(main, "OLLAMA_KEEP_ALIVE", "75s"), \
             patch.object(main.httpx, "AsyncClient", FakeAsyncClient):
            answer = asyncio.run(main.ask_ollama("system", "hello"))

        self.assertEqual(answer, "local reply")
        self.assertEqual(FakeAsyncClient.requests[0][1]["keep_alive"], "75s")
