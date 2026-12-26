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


def test_embed_texts_splits_large_batches_and_preserves_input_order():
    batch_sizes = []

    def create(*, input, **kwargs):
        batch_sizes.append(len(input))
        if len(input) > 20:
            raise _HTTPStatusError(400, "embedding batch limit exceeded")
        return SimpleNamespace(data=[
            SimpleNamespace(index=index, embedding=[float(value)])
            for index, value in reversed(list(enumerate(input)))
        ])

    sdk = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    client = OpenAICompatibleLLMClient(_settings(), embed_sdk_client=sdk)

    assert client.embed_texts([str(index) for index in range(64)]) == [
        [float(index)] for index in range(64)
    ]
    assert batch_sizes == [20, 20, 20, 4]


def test_separate_chat_and_embedding_providers_use_distinct_urls_keys_and_models():
    created_clients: list[dict] = []
    chat_models_used: list[str] = []
    embed_models_used: list[str] = []

    def _sdk_factory(**kwargs):
        created_clients.append(kwargs)

        class _ChatComp:
            def create(self, **ckwargs):
                chat_models_used.append(ckwargs["model"])
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))]
                )

        class _Embeds:
            def create(self, **ekwargs):
                embed_models_used.append(ekwargs["model"])
                return SimpleNamespace(
                    data=[SimpleNamespace(index=0, embedding=[0.1, 0.2, 0.3])]
                )

        return SimpleNamespace(chat=SimpleNamespace(completions=_ChatComp()), embeddings=_Embeds())

    cfg = load_settings(
        {
            "APP_ENV": "test",
            "LLM_API_BASE_URL": "https://api.deepseek.com/v1",
            "LLM_API_KEY": "ds-chat-key",
            "LLM_CHAT_MODEL": "deepseek-chat",
            "EMBEDDING_API_BASE_URL": "https://api.siliconflow.cn/v1",
            "EMBEDDING_API_KEY": "sf-embed-key",
            "EMBEDDING_MODEL": "BAAI/bge-m3",
        }
    )
    assert cfg.embedding_configured is True

    client = OpenAICompatibleLLMClient(cfg, sdk_factory=_sdk_factory, sleep_fn=lambda _: None)
    assert client.complete_json("sys", "usr", json.loads) == {"ok": True}
    assert client.embed_texts(["hello"]) == [[0.1, 0.2, 0.3]]

    assert len(created_clients) == 2
    assert created_clients[0]["base_url"] == "https://api.deepseek.com/v1"
    assert created_clients[0]["api_key"] == "ds-chat-key"
    assert created_clients[1]["base_url"] == "https://api.siliconflow.cn/v1"
    assert created_clients[1]["api_key"] == "sf-embed-key"
    assert chat_models_used == ["deepseek-chat"]
    assert embed_models_used == ["BAAI/bge-m3"]


def test_deepseek_default_blocks_embedding_calls_without_dedicated_embedding_provider():
    called = False

    def _sdk_factory(**kwargs):
        nonlocal called
        called = True
        raise AssertionError("should never initialize embedding SDK against DeepSeek")

    cfg = load_settings(
        {
            "APP_ENV": "test",
            "LLM_API_BASE_URL": "https://api.deepseek.com/v1",
            "LLM_API_KEY": "ds-chat-key",
        }
    )
    assert cfg.embedding_api_base_url == ""
    assert cfg.embedding_configured is False

    client = OpenAICompatibleLLMClient(cfg, sdk_factory=_sdk_factory, sleep_fn=lambda _: None)
    with pytest.raises(LLMUpstreamError, match="EMBEDDING_API_BASE_URL"):
        client.embed_texts(["faculty profile"])
    assert called is False

    # Unified non-DeepSeek provider cleanly reuses LLM_API_BASE_URL and LLM_API_KEY
    unified = load_settings(
        {
            "APP_ENV": "test",
            "LLM_API_BASE_URL": "https://api.openai.com/v1",
            "LLM_API_KEY": "openai-shared-key",
            "LLM_CHAT_MODEL": "gpt-4o-mini",
            "EMBEDDING_MODEL": "text-embedding-3-small",
        }
    )
    assert unified.embedding_api_base_url == "https://api.openai.com/v1"
    assert unified.embedding_api_key == "openai-shared-key"
    assert unified.embedding_configured is True
