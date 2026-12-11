"""Tests for FastAPI internal auth middleware, X-Request-ID, and strict Pydantic schemas."""

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from app.config import load_settings
from app.main import create_app
from app.schemas import DraftRequest, MatchRequest


def _make_client(token: str = "test-internal-secret") -> TestClient:
    settings = load_settings(
        {
            "APP_ENV": "test",
            "INTERNAL_API_TOKEN": token,
        }
    )
    return TestClient(create_app(settings))


def test_healthz_is_accessible_and_propagates_request_id():
    client = _make_client()
    res = client.get("/healthz", headers={"X-Request-ID": "req-ai-001"})
    assert res.status_code == 200
    assert res.headers["X-Request-ID"] == "req-ai-001"
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["Cache-Control"] == "no-store"
    body = res.json()
    assert body["data"]["status"] == "ok"
    assert body["request_id"] == "req-ai-001"


def test_request_id_sanitizes_unsafe_header():
    client = _make_client()
    res = client.get("/healthz", headers={"X-Request-ID": "bad id; inject"})
    assert res.status_code == 200
    assert res.headers["X-Request-ID"] != "bad id; inject"
    assert len(res.headers["X-Request-ID"]) == 36


def test_internal_routes_enforce_token():
    client = _make_client("secret-xyz")

    missing = client.get("/internal/v1/ping")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "unauthorized"

    wrong = client.get("/internal/v1/ping", headers={"X-Internal-Token": "wrong-token"})
    assert wrong.status_code == 403
    assert wrong.json()["error"]["code"] == "forbidden"

    valid = client.get("/internal/v1/ping", headers={"X-Internal-Token": "secret-xyz"})
    assert valid.status_code == 200
    assert valid.json()["data"]["authenticated"] is True


def test_strict_pydantic_schemas_forbid_extra_fields():
    req = MatchRequest(snapshot_date="2026-12-07", direction="NLP")
    assert req.top_k == 5

    with pytest.raises(ValidationError):
        MatchRequest(snapshot_date="2026-12-07", direction="NLP", contact="leaked@example.com")  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        MatchRequest(snapshot_date="2026-12-07", direction="", summary="")

    with pytest.raises(ValidationError):
        DraftRequest(snapshot_date="2026-12-07", advisor_id="stanford-alice-chen", extra_field="bad")  # type: ignore[call-arg]
