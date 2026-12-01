import asyncio
import httpx
import unittest
from unittest.mock import patch

from app.providers import (
    ChatCompletionRequest,
    OllamaProvider,
    OpenAICompatibleProvider,
    ProviderErrorCategory,
    classify_provider_failure,
)


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class FakeAsyncClient:
    requests = []
    response_data = {}

    def __init__(self, *, timeout):
        self.timeout = timeout

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def post(self, url, *, json, headers=None):
        self.requests.append((url, json, headers))
        return FakeResponse(self.response_data)


class ProviderAdapterTests(unittest.TestCase):
    def setUp(self):
        FakeAsyncClient.requests.clear()

    def test_ollama_adapter_preserves_model_context_and_keep_alive(self):
        FakeAsyncClient.response_data = {"message": {"content": "local reply"}}
        provider = OllamaProvider(
            base_url="http://127.0.0.1:11434/",
            model="qwen3:0.6b",
            keep_alive="75s",
            build_messages=lambda system, message, history: [
                {"role": "system", "content": system},
                *history,
                {"role": "user", "content": message},
            ],
        )
        request = ChatCompletionRequest(
            system="safe context", message="hello", history=[{"role": "user", "content": "earlier"}]
        )

        with patch("app.providers.httpx.AsyncClient", FakeAsyncClient):
            result = asyncio.run(provider.complete(request))

        self.assertEqual(result.answer, "local reply")
        url, payload, _ = FakeAsyncClient.requests[0]
        self.assertEqual(url, "http://127.0.0.1:11434/api/chat")
        self.assertEqual(payload["model"], "qwen3:0.6b")
        self.assertEqual(payload["keep_alive"], "75s")
        self.assertEqual(payload["messages"][1]["content"], "earlier")

    def test_cloud_adapter_returns_normalized_token_usage(self):
        FakeAsyncClient.response_data = {
            "choices": [{"message": {"content": "cloud reply"}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        }
        provider = OpenAICompatibleProvider(
            base_url="https://api.example.test/v1/",
            model="model-a",
            api_key="test-only-placeholder",
        )

        with patch("app.providers.httpx.AsyncClient", FakeAsyncClient):
            result = asyncio.run(
                provider.complete(
                    ChatCompletionRequest(
                        system="policy", message="question", max_completion_tokens=128
                    )
                )
            )

        self.assertEqual(result.answer, "cloud reply")
        self.assertEqual(
            result.usage,
            {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        )
        url, payload, headers = FakeAsyncClient.requests[0]
        self.assertEqual(url, "https://api.example.test/v1/chat/completions")
        self.assertEqual(payload["max_completion_tokens"], 128)
        self.assertEqual(headers["Authorization"], "Bearer test-only-placeholder")

    def test_cloud_adapter_fails_closed_when_not_configured(self):
        provider = OpenAICompatibleProvider(base_url="", model="", api_key="")
        with self.assertRaisesRegex(RuntimeError, "not configured"):
            asyncio.run(provider.complete(ChatCompletionRequest(system="s", message="m")))
        self.assertEqual(FakeAsyncClient.requests, [])

    def test_provider_failures_map_to_sanitized_categories_and_budget_policy(self):
        connect = classify_provider_failure(httpx.ConnectError("PRIVATE_ENDPOINT_SENTINEL"))
        self.assertEqual(connect.category, ProviderErrorCategory.CONNECTION_FAILED)
        self.assertTrue(connect.release_budget_reservation)
        self.assertTrue(connect.retry_safe)
        self.assertNotIn("PRIVATE_ENDPOINT_SENTINEL", repr(connect))

        timeout = classify_provider_failure(httpx.ReadTimeout("PRIVATE_TIMEOUT_SENTINEL"))
        self.assertEqual(timeout.category, ProviderErrorCategory.RESPONSE_TIMEOUT)
        self.assertFalse(timeout.release_budget_reservation)
        self.assertFalse(timeout.retry_safe)

        request = httpx.Request("POST", "https://provider.example.test/chat")
        for status, expected in (
            (401, ProviderErrorCategory.AUTHENTICATION_REJECTED),
            (429, ProviderErrorCategory.RATE_LIMITED),
            (503, ProviderErrorCategory.PROVIDER_UNAVAILABLE),
        ):
            response = httpx.Response(status, request=request)
            error = httpx.HTTPStatusError("PRIVATE_RESPONSE_SENTINEL", request=request, response=response)
            info = classify_provider_failure(error)
            self.assertEqual(info.category, expected)
            self.assertEqual(info.release_budget_reservation, status < 500)
            self.assertFalse(info.retry_safe)
            self.assertNotIn("PRIVATE_RESPONSE_SENTINEL", repr(info))


if __name__ == "__main__":
    unittest.main()
