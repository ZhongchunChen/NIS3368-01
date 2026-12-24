"""Environment-driven configuration for the Jiaoliu internal AI service."""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Mapping
from urllib.parse import urlparse

from .subjects import selection


def _is_insecure_placeholder(raw: str) -> bool:
    trimmed = raw.strip()
    if not trimmed:
        return True
    lower = trimmed.lower()
    if any(marker in lower for marker in ("change-me", "replace-with", "dev-insecure")):
        return True
    return lower in {"mock-password", "password", "secret"}


def is_deepseek_base_url(url: str) -> bool:
    """Return True if url targets DeepSeek's API (which serves chat models only, not embeddings)."""
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    return host == "deepseek.com" or host.endswith(".deepseek.com")


@dataclass(frozen=True)
class Settings:
    app_env: str
    timezone: str
    host: str
    port: int
    internal_api_token: str
    max_upload_mb: int
    llm_api_base_url: str
    llm_api_key: str
    llm_chat_model: str
    llm_embedding_model: str
    embedding_api_base_url: str
    embedding_api_key: str
    llm_timeout_seconds: int
    chroma_persist_dir: str
    disciplines: tuple[str, ...]
    vector_disciplines: tuple[str, ...]
    vector_sync_enabled: bool
    vector_sync_interval_seconds: int
    vector_sync_batch_size: int
    mysql_host: str
    mysql_port: int
    mysql_database: str
    mysql_user: str
    mysql_password: str

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def embedding_configured(self) -> bool:
        return bool(
            self.embedding_api_base_url
            and self.embedding_api_key
            and not is_deepseek_base_url(self.embedding_api_base_url)
        )


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    src = os.environ if env is None else env

    def get_str(key: str, default: str = "") -> str:
        val = src.get(key)
        if val is None:
            return default
        stripped = val.strip()
        return stripped if stripped else default

    def get_int(key: str, default: int) -> int:
        raw = src.get(key)
        if raw is None or not raw.strip():
            return default
        try:
            return int(raw.strip())
        except ValueError as exc:
            raise ValueError(f"invalid integer for {key}: {raw!r}") from exc

    def get_bool(key: str, default: bool) -> bool:
        raw = src.get(key)
        if raw is None or not raw.strip():
            return default
        lowered = raw.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"invalid boolean for {key}: {raw!r}")

    app_env = get_str("APP_ENV", "development").lower()
    if app_env not in {"development", "test", "production"}:
        raise ValueError(f"invalid APP_ENV: {app_env!r}")

    port = get_int("AI_SERVICE_PORT", 8000)
    if not (1 <= port <= 65535):
        raise ValueError(f"invalid AI_SERVICE_PORT: {port}")

    max_upload_mb = get_int("AI_MAX_UPLOAD_MB", 10)
    if not (1 <= max_upload_mb <= 50):
        raise ValueError(f"invalid AI_MAX_UPLOAD_MB: {max_upload_mb}")

    llm_timeout = get_int("LLM_TIMEOUT_SECONDS", 30)
    if not (1 <= llm_timeout <= 120):
        raise ValueError(f"invalid LLM_TIMEOUT_SECONDS: {llm_timeout}")

    sync_interval = get_int("VECTOR_SYNC_INTERVAL_SECONDS", 300)
    if not (10 <= sync_interval <= 86400):
        raise ValueError(f"invalid VECTOR_SYNC_INTERVAL_SECONDS: {sync_interval}")

    sync_batch_size = get_int("VECTOR_SYNC_BATCH_SIZE", 64)
    if not (1 <= sync_batch_size <= 256):
        raise ValueError(f"invalid VECTOR_SYNC_BATCH_SIZE: {sync_batch_size}")

    internal_token = get_str("INTERNAL_API_TOKEN", "")
    if app_env == "production":
        if _is_insecure_placeholder(internal_token) or len(internal_token) < 16:
            raise ValueError(
                "INTERNAL_API_TOKEN must be a strong non-placeholder token (>= 16 chars) when APP_ENV=production"
            )
    elif not internal_token:
        internal_token = "dev-insecure-internal-token-change-me"

    mysql_password = get_str("MYSQL_PASSWORD", "")
    if app_env == "production" and _is_insecure_placeholder(mysql_password):
        raise ValueError("MYSQL_PASSWORD must be a non-placeholder secret when APP_ENV=production")

    llm_api_base_url = get_str("LLM_API_BASE_URL", "https://api.deepseek.com/v1")
    llm_api_key = get_str("LLM_API_KEY", "")
    llm_chat_model = get_str("LLM_CHAT_MODEL", "deepseek-chat")
    embedding_model = get_str("EMBEDDING_MODEL", "") or get_str("LLM_EMBEDDING_MODEL", "text-embedding-3-small")

    raw_embed_url = get_str("EMBEDDING_API_BASE_URL", "")
    raw_embed_key = get_str("EMBEDDING_API_KEY", "")
    if raw_embed_url:
        embedding_api_base_url = raw_embed_url
        embedding_api_key = raw_embed_key or (llm_api_key if raw_embed_url == llm_api_base_url else "")
    elif is_deepseek_base_url(llm_api_base_url):
        # DeepSeek does not expose an /embeddings endpoint; never route embedding calls there.
        embedding_api_base_url = ""
        embedding_api_key = raw_embed_key
    else:
        # Unified OpenAI-compatible provider (e.g., OpenAI, SiliconFlow, DashScope, LiteLLM).
        embedding_api_base_url = llm_api_base_url
        embedding_api_key = raw_embed_key or llm_api_key

    disciplines, vector_disciplines = selection(src)
    vector_sync_enabled = get_bool("VECTOR_SYNC_ENABLED", app_env != "test")

    return Settings(
        app_env=app_env,
        timezone=get_str("TZ", "Asia/Shanghai"),
        host=get_str("AI_SERVICE_HOST", "127.0.0.1"),
        port=port,
        internal_api_token=internal_token,
        max_upload_mb=max_upload_mb,
        llm_api_base_url=llm_api_base_url,
        llm_api_key=llm_api_key,
        llm_chat_model=llm_chat_model,
        llm_embedding_model=embedding_model,
        embedding_api_base_url=embedding_api_base_url,
        embedding_api_key=embedding_api_key,
        llm_timeout_seconds=llm_timeout,
        chroma_persist_dir=get_str("CHROMA_PERSIST_DIR", "./ai/.chroma_data"),
        disciplines=disciplines,
        vector_disciplines=vector_disciplines,
        vector_sync_enabled=vector_sync_enabled,
        vector_sync_interval_seconds=sync_interval,
        vector_sync_batch_size=sync_batch_size,
        mysql_host=get_str("MYSQL_HOST", "127.0.0.1"),
        mysql_port=get_int("MYSQL_PORT", 3307),
        mysql_database=get_str("MYSQL_DATABASE", "jiaoliu"),
        mysql_user=get_str("MYSQL_USER", "jiaoliu"),
        mysql_password=mysql_password,
    )
