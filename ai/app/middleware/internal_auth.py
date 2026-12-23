"""Internal token authentication and X-Request-ID propagation middleware."""

from __future__ import annotations

import hmac
import os
import re
import uuid
from time import monotonic
from typing import Callable

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

REQUEST_ID_HEADER = "X-Request-ID"
INTERNAL_TOKEN_HEADER = "X-Internal-Token"

_VALID_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def sanitize_request_id(raw: str | None) -> str:
    if raw:
        candidate = raw.strip()
        if _VALID_REQUEST_ID_RE.match(candidate):
            return candidate
    return str(uuid.uuid4())


class InternalAuthMiddleware(BaseHTTPMiddleware):
    """Enforces X-Internal-Token on /internal/* routes and propagates X-Request-ID."""

    def __init__(self, app, internal_token: str) -> None:
        super().__init__(app)
        self._internal_token = internal_token

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = sanitize_request_id(request.headers.get(REQUEST_ID_HEADER))
        request.state.request_id = request_id

        if request.url.path.startswith("/internal/"):
            provided = (request.headers.get(INTERNAL_TOKEN_HEADER) or "").strip()
            if not provided:
                return _error_response(
                    401,
                    "unauthorized",
                    "missing internal authentication token",
                    request_id,
                )
            expected = self._internal_token
            if request.url.path.startswith("/internal/v2/index-release/"):
                expected = os.getenv("V2_PUBLISH_TOKEN", "")
                if len(expected) < 32 or expected == self._internal_token:
                    return _error_response(403, "disabled", "publisher disabled", request_id)
            if not hmac.compare_digest(provided.encode(), expected.encode()):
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
