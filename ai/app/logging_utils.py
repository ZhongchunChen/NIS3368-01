"""Unified structured JSON logging and request correlation context for the AI service."""

from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging

request_id_var: ContextVar[str] = ContextVar("jiaoliu_request_id", default="")


class StructuredJsonFormatter(logging.Formatter):
    """Formats Python log records into the shared single-line JSON log envelope."""

    def __init__(self, service: str = "ai") -> None:
        super().__init__()
        self._service = service

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self._service,
            "msg": record.getMessage(),
        }
        req_id = request_id_var.get("")
        if req_id:
            payload["request_id"] = req_id
        if record.exc_info:
            payload["error_type"] = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_service_logger(name: str = "jiaoliu.ai", service: str = "ai") -> logging.Logger:
    log = logging.getLogger(name)
    if not any(getattr(h, "_jiaoliu_json", False) for h in log.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(StructuredJsonFormatter(service=service))
        handler._jiaoliu_json = True  # type: ignore[attr-defined]
        log.handlers = [handler]
    log.propagate = False
    log.setLevel(logging.INFO)
    return log
