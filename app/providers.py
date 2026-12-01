"""Typed boundaries for Persona's configured chat providers.

Provider adapters perform one HTTP completion only and do not retry. Routing,
consent, budget reservation, usage persistence, and local fallback remain in
``app.main``. A connection failure can fall back to the other provider once;
the same provider is never called again for that message.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Callable, Protocol

import httpx


class ProviderErrorCategory(StrEnum):
    CONNECTION_FAILED = "connection_failed"
    CONNECTION_TIMEOUT = "connection_timeout"
    RESPONSE_TIMEOUT = "response_timeout"
    RATE_LIMITED = "rate_limited"
    AUTHENTICATION_REJECTED = "authentication_rejected"
    REQUEST_REJECTED = "request_rejected"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    NETWORK_ERROR = "network_error"
    INVALID_RESPONSE = "invalid_response"
    UNEXPECTED = "unexpected_provider_error"


@dataclass(frozen=True)
class ProviderFailureInfo:
    category: ProviderErrorCategory
    release_budget_reservation: bool = False
    retry_safe: bool = False


def classify_provider_failure(error: BaseException) -> ProviderFailureInfo:
    """Return bounded diagnostics without echoing URLs, response bodies, or secrets."""
    if isinstance(error, httpx.ConnectError):
        return ProviderFailureInfo(
            ProviderErrorCategory.CONNECTION_FAILED,
            release_budget_reservation=True,
            retry_safe=True,
        )
    if isinstance(error, httpx.ConnectTimeout):
        return ProviderFailureInfo(
            ProviderErrorCategory.CONNECTION_TIMEOUT,
            retry_safe=True,
        )
    if isinstance(error, httpx.TimeoutException):
        return ProviderFailureInfo(ProviderErrorCategory.RESPONSE_TIMEOUT)
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status == 429:
            category = ProviderErrorCategory.RATE_LIMITED
        elif status in {401, 403}:
            category = ProviderErrorCategory.AUTHENTICATION_REJECTED
        elif 400 <= status < 500:
            category = ProviderErrorCategory.REQUEST_REJECTED
        else:
            category = ProviderErrorCategory.PROVIDER_UNAVAILABLE
        return ProviderFailureInfo(
            category,
            release_budget_reservation=400 <= status < 500,
        )
    if isinstance(error, (json.JSONDecodeError, KeyError, IndexError)):
        return ProviderFailureInfo(ProviderErrorCategory.INVALID_RESPONSE)
    if isinstance(error, httpx.RequestError):
        return ProviderFailureInfo(ProviderErrorCategory.NETWORK_ERROR)
    return ProviderFailureInfo(ProviderErrorCategory.UNEXPECTED)


@dataclass(frozen=True)
class ChatCompletionRequest:
    system: str
    message: str
    history: list[dict] | None = None
    max_completion_tokens: int | None = None


@dataclass(frozen=True)
class ChatCompletionResult:
    answer: str
    usage: dict | None = None


class ChatProvider(Protocol):
    provider_name: str
    model_name: str

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResult:
        """Return one completion from the configured provider."""


class OllamaProvider:
    provider_name = "ollama"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        keep_alive: str,
        build_messages: Callable[[str, str, list[dict] | None], list[dict]],
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_name = model
        self.keep_alive = keep_alive
        self.build_messages = build_messages

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResult:
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model_name,
                    "stream": False,
                    "keep_alive": self.keep_alive,
                    "messages": self.build_messages(
                        request.system, request.message, request.history
                    ),
                },
            )
            response.raise_for_status()
            data = response.json()
        return ChatCompletionResult(
            answer=data.get("message", {}).get("content", "")
        )


class OpenAICompatibleProvider:
    """Adapter for the configured OpenAI-compatible cloud endpoint."""

    provider_name = "cloud"

    def __init__(self, *, base_url: str, model: str, api_key: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_name = model
        self.api_key = api_key

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResult:
        if not (self.base_url and self.model_name and self.api_key):
            raise RuntimeError("Cloud endpoint is not configured.")
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model_name,
                    "max_completion_tokens": request.max_completion_tokens,
                    "messages": [
                        {"role": "system", "content": request.system},
                        {"role": "user", "content": request.message},
                    ],
                },
            )
            response.raise_for_status()
            data = response.json()
        raw = data.get("usage") or {}
        prompt = raw.get("prompt_tokens")
        completion = raw.get("completion_tokens")
        total = raw.get("total_tokens")
        if total is None and prompt is not None and completion is not None:
            total = prompt + completion
        return ChatCompletionResult(
            answer=data["choices"][0]["message"]["content"],
            usage={
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": total,
            },
        )
