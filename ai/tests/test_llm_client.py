"""Unit tests for OpenAICompatibleLLMClient retries, backoff, and JSON validation."""

import json
from types import SimpleNamespace

import pytest

from app.config import load_settings
from app.services.llm_client import (
    LLMOutputValidationError,
    LLMUpstreamError,
    OpenAICompatibleLLMClient,
)


class _HTTPStatusError(Exception):
    def __init__(self, status_code: int, message: str = "err") -> None:
        super().__init__(message)
        self.status_code = status_code


class _FlakyCompletions:
    def __init__(self, outcomes: list) -> None:
        self._outcomes = list(outcomes)
        self.attempts = 0

    def create(self, **kwargs):
        self.attempts += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=outcome))]
        )


class _FakeSDK:
    def __init__(self, outcomes: list) -> None:
        self.completions = _FlakyCompletions(outcomes)
        self.chat = SimpleNamespace(completions=self.completions)


def _settings():
    return load_settings({"APP_ENV": "test", "LLM_API_KEY": "synthetic-key", "LLM_TIMEOUT_SECONDS": "30"})


def test_complete_json_retries_transient_errors_with_exponential_backoff():
    sleeps: list[float] = []
    sdk = _FakeSDK(
        [
            TimeoutError("timeout 1"),
            _HTTPStatusError(429, "rate limited"),
            '```json\n{"ok": true}\n```',
        ]
    )
    client = OpenAICompatibleLLMClient(
        _settings(),
        sdk_client=sdk,
        max_retries=2,
        base_backoff_seconds=0.5,
        sleep_fn=sleeps.append,
    )

    result = client.complete_json("sys", "usr", json.loads)
    assert result == {"ok": True}
    assert sdk.completions.attempts == 3
    assert sleeps == [0.5, 1.0]


def test_complete_json_does_not_retry_non_retryable_4xx():
    sleeps: list[float] = []
    sdk = _FakeSDK([_HTTPStatusError(401, "invalid api key")])
    client = OpenAICompatibleLLMClient(
        _settings(),
        sdk_client=sdk,
        max_retries=2,
        sleep_fn=sleeps.append,
    )

    with pytest.raises(LLMUpstreamError):
        client.complete_json("sys", "usr", json.loads)
    assert sdk.completions.attempts == 1
    assert sleeps == []


def test_complete_json_raises_validation_error_on_dirty_output():
    sdk = _FakeSDK(["not json at all"])
    client = OpenAICompatibleLLMClient(_settings(), sdk_client=sdk, sleep_fn=lambda _: None)

    with pytest.raises(LLMOutputValidationError):
        client.complete_json("sys", "usr", json.loads)
