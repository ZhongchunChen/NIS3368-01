"""Internal token authentication and X-Request-ID propagation middleware."""

from __future__ import annotations

import hmac
import json
import logging
from datetime import datetime, timezone
import re
import uuid
from time import monotonic
from typing import Callable

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.logging_utils import request_id_var

REQUEST_ID_HEADER = "X-Request-ID"
INTERNAL_TOKEN_HEADER = "X-Internal-Token"

_VALID_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def sanitize_request_id(raw: str | None) -> str:
    if raw:
        candidate = raw.strip()
        if _VALID_REQUEST_ID_RE.match(candidate):
            return candidate
    return str(uuid.uuid4())


# Do not enable raw HTTP access logging: it includes request targets.
requests_log = logging.getLogger("jiaoliu.requests")
if not requests_log.handlers:
    requests_log.addHandler(logging.StreamHandler())
requests_log.propagate = False
requests_log.setLevel(logging.INFO)


class InternalAuthMiddleware(BaseHTTPMiddleware):
    """Enforces X-Internal-Token on /internal/* routes and propagates X-Request-ID."""

    def __init__(self, app, internal_token: str) -> None:
        super().__init__(app)
        self._internal_token = internal_token

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = sanitize_request_id(request.headers.get(REQUEST_ID_HEADER))
        request.state.request_id = request_id
        token_ctx = request_id_var.set(request_id)

        started = monotonic()
        status = 500
        try:
            response = await self._dispatch(request, call_next, request_id)
            status = response.status_code
            return response
        finally:
            try:
                if request.url.path != "/healthz":
                    route = getattr(request.scope.get("route"), "path", "unknown")
                    level = "ERROR" if status >= 500 else ("WARN" if status >= 400 else "INFO")
                    requests_log.info(json.dumps({
                        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                        "level": level, "service": "ai", "msg": "http request completed",
                        "request_id": request_id, "route": route,
                        "method": request.method, "status": status,
                        "latency_ms": round(1000 * (monotonic() - started)),
                    }, separators=(",", ":")))
            finally:
                request_id_var.reset(token_ctx)

    async def _dispatch(self, request: Request, call_next: Callable, request_id: str) -> Response:
        if request.url.path.startswith("/internal/"):
            # Do not let a proxy and application pick different credentials.
            for name in (INTERNAL_TOKEN_HEADER, "X-AI-Budget-Ms", "Content-Type"):
                values = request.headers.getlist(name)
                if len(values) > 1 or (values and "," in values[0]):
                    return _error_response(400, "ambiguous_headers", "ambiguous request headers", request_id)
            provided = (request.headers.get(INTERNAL_TOKEN_HEADER) or "").strip()
            if not provided:
                return _error_response(
                    401,
                    "unauthorized",
                    "missing internal authentication token",
                    request_id,
                )
            if not hmac.compare_digest(provided.encode(), self._internal_token.encode()):
                return _error_response(
                    403,
                    "forbidden",
                    "invalid internal authentication token",
                    request_id,
                )

        if request.url.path.startswith("/internal/v2/"):
            budget = request.headers.get("X-AI-Budget-Ms", "25000")
            if not re.fullmatch(r"[1-9][0-9]{0,4}", budget) or int(budget) > 60000:
                return _error_response(400, "invalid_budget", "invalid request budget", request_id)
            request.state.ai_deadline = monotonic() + int(budget) / 1000

        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response


def _error_response(status_code: int, code: str, message: str, request_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {"code": code, "message": message},
            "request_id": request_id,
        },
        headers={
            REQUEST_ID_HEADER: request_id,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
