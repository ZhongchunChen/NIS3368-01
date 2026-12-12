"""OpenAI-compatible LLM client with bounded timeout, exponential backoff, and strict validation."""

from __future__ import annotations

import json
import re
import time
from functools import partial
from typing import Any, Callable, Protocol, TypeVar

from app.config import Settings, is_deepseek_base_url

T = TypeVar("T")

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
# Keep requests within the deployed Qwen endpoint's 25-input limit.
# Vector sync can group more records into one Chroma write.
_EMBEDDING_REQUEST_BATCH_SIZE = 24


class LLMError(RuntimeError):
    """Base error for LLM client failures."""


class LLMUpstreamError(LLMError):
    """Raised when the external LLM API fails or times out after retries."""


class LLMOutputValidationError(LLMError):
    """Raised when LLM output fails JSON parsing or strict Pydantic validation."""


class LLMClient(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...
    def complete_json(self, system_prompt: str, user_prompt: str, validator: Callable[[str], T]) -> T: ...


def strip_json_fences(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = _JSON_FENCE_RE.sub("", text).strip()
    return text


def is_retryable_exception(exc: Exception) -> bool:
    """Retry timeouts, transient network errors, HTTP 429, and HTTP 5xx only."""
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status == 429 or status >= 500
    name = type(exc).__name__.lower()
    return any(tok in name for tok in ("timeout", "ratelimit", "connection", "internalserver", "serviceunavailable"))


class OpenAICompatibleLLMClient:
    """Wrapper around OpenAI-compatible SDKs supporting separate chat & embedding providers."""

    def __init__(
        self,
        settings: Settings,
        *,
        sdk_client: Any | None = None,
        chat_sdk_client: Any | None = None,
        embed_sdk_client: Any | None = None,
        sdk_factory: Callable[..., Any] | None = None,
        max_retries: int = 2,
        base_backoff_seconds: float = 0.5,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings
        self._chat_sdk = chat_sdk_client if chat_sdk_client is not None else sdk_client
        self._embed_sdk = embed_sdk_client if embed_sdk_client is not None else sdk_client
        self._sdk_factory = sdk_factory
        self._max_retries = max_retries
        self._base_backoff_seconds = base_backoff_seconds
        self._sleep = sleep_fn

    def _build_sdk(self, *, api_key: str, base_url: str) -> Any:
        factory = self._sdk_factory
        if factory is None:
            from openai import OpenAI  # type: ignore

            factory = OpenAI
        return factory(
            api_key=api_key,
            base_url=base_url,
            timeout=self._settings.llm_timeout_seconds,
            max_retries=0,
        )

    def _get_chat_sdk(self) -> Any:
        if self._chat_sdk is not None:
            return self._chat_sdk
        if not self._settings.llm_api_key:
            raise LLMUpstreamError("LLM_API_KEY is not configured")
        self._chat_sdk = self._build_sdk(
            api_key=self._settings.llm_api_key,
            base_url=self._settings.llm_api_base_url,
        )
        return self._chat_sdk

    def _get_embed_sdk(self) -> Any:
        if self._embed_sdk is not None:
            return self._embed_sdk
        if not self._settings.embedding_api_base_url:
            raise LLMUpstreamError(
                "EMBEDDING_API_BASE_URL is not configured (DeepSeek does not provide embeddings; "
                "configure an OpenAI-compatible embedding provider)"
            )
        if is_deepseek_base_url(self._settings.embedding_api_base_url):
            raise LLMUpstreamError(
                "EMBEDDING_API_BASE_URL cannot point to DeepSeek (no embeddings API); "
                "configure an OpenAI-compatible embedding provider"
            )
        if not self._settings.embedding_api_key:
            raise LLMUpstreamError("EMBEDDING_API_KEY is not configured")
        self._embed_sdk = self._build_sdk(
            api_key=self._settings.embedding_api_key,
            base_url=self._settings.embedding_api_base_url,
        )
        return self._embed_sdk

    def _call_with_retry(self, fn: Callable[[], Any]) -> Any:
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                return fn()
            except Exception as exc:
                last_exc = exc
                if attempt >= self._max_retries or not is_retryable_exception(exc):
                    raise LLMUpstreamError(f"upstream LLM call failed: {type(exc).__name__}") from exc
                delay = self._base_backoff_seconds * (2 ** attempt)
                self._sleep(delay)
        raise LLMUpstreamError("upstream LLM call exhausted retries") from last_exc

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        sdk = self._get_embed_sdk()
        vectors: list[list[float]] = []
        for start in range(0, len(texts), _EMBEDDING_REQUEST_BATCH_SIZE):
            batch = texts[start : start + _EMBEDDING_REQUEST_BATCH_SIZE]
            request = partial(
                sdk.embeddings.create,
                model=self._settings.llm_embedding_model,
                input=batch,
                timeout=self._settings.llm_timeout_seconds,
            )
            items = self._call_with_retry(request).data
            if len(items) != len(batch):
                raise LLMOutputValidationError("embedding count mismatch from LLM provider")
            vectors.extend(list(item.embedding) for item in sorted(items, key=lambda item: item.index))
        return vectors

    def complete_json(self, system_prompt: str, user_prompt: str, validator: Callable[[str], T]) -> T:
        sdk = self._get_chat_sdk()

        def _invoke() -> Any:
            return sdk.chat.completions.create(
                model=self._settings.llm_chat_model,
                temperature=0.2,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                timeout=self._settings.llm_timeout_seconds,
            )

        resp = self._call_with_retry(_invoke)
        try:
            content = resp.choices[0].message.content or ""
        except (AttributeError, IndexError) as exc:
            raise LLMOutputValidationError("missing completion message content") from exc

        cleaned = strip_json_fences(content)
        try:
            json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise LLMOutputValidationError("LLM did not return valid JSON") from exc

        try:
            return validator(cleaned)
        except Exception as exc:
            raise LLMOutputValidationError(f"LLM output failed schema validation: {exc}") from exc
