"""Environment-driven configuration for the Jiaoliu internal AI service."""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Mapping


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
    llm_timeout_seconds: int
    chroma_persist_dir: str
    mysql_host: str
    mysql_port: int
    mysql_database: str
    mysql_user: str
    mysql_password: str

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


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

    internal_token = get_str("INTERNAL_API_TOKEN", "")
    if not internal_token:
        if app_env == "production":
            raise ValueError("INTERNAL_API_TOKEN is required when APP_ENV=production")
        internal_token = "dev-insecure-internal-token-change-me"

    return Settings(
        app_env=app_env,
        timezone=get_str("TZ", "Asia/Shanghai"),
        host=get_str("AI_SERVICE_HOST", "127.0.0.1"),
        port=port,
        internal_api_token=internal_token,
        max_upload_mb=max_upload_mb,
        llm_api_base_url=get_str("LLM_API_BASE_URL", "https://api.deepseek.com/v1"),
        llm_api_key=get_str("LLM_API_KEY", ""),
        llm_chat_model=get_str("LLM_CHAT_MODEL", "deepseek-chat"),
        llm_embedding_model=get_str("LLM_EMBEDDING_MODEL", "text-embedding-3-small"),
        llm_timeout_seconds=llm_timeout,
        chroma_persist_dir=get_str("CHROMA_PERSIST_DIR", "./ai/.chroma_data"),
        mysql_host=get_str("MYSQL_HOST", "127.0.0.1"),
        mysql_port=get_int("MYSQL_PORT", 3307),
        mysql_database=get_str("MYSQL_DATABASE", "jiaoliu"),
        mysql_user=get_str("MYSQL_USER", "jiaoliu"),
        mysql_password=get_str("MYSQL_PASSWORD", ""),
    )
