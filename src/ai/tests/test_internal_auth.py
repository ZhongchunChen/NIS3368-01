"""Tests for FastAPI internal auth middleware, X-Request-ID, and strict Pydantic schemas."""

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from app.config import load_settings
from app.main import create_app
from app.schemas import DraftRequest, MatchRequest
from app.services.faculty_context import AdvisorNotFoundError


def _make_client(token: str = "test-internal-secret") -> TestClient:
    settings = load_settings(
        {
            "APP_ENV": "test",
            "INTERNAL_API_TOKEN": token,
        }
    )
    return TestClient(create_app(settings))


def test_healthz_is_accessible_and_propagates_request_id():
    settings = load_settings({"APP_ENV": "test", "INTERNAL_API_TOKEN": "test-internal-secret"})
    app = create_app(settings)
    assert app.state.match_service is not None
    assert app.state.draft_service is not None
    assert app.state.sync_service is not None
    client = TestClient(app)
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


def test_internal_match_endpoint_enforces_token_and_returns_validated_response():
    class _StubMatchService:
        def match_dict(self, **kwargs):
            return {
                "items": [
                    {
                        "advisor_id": "stanford-alice-chen",
                        "level": "related",
                        "reason": "Matches NLP research.",
                        "evidence": [{"title": "Mock Language Models", "year": 2025}],
                    }
                ],
                "mode": "ai-semantic",
            }

    settings = load_settings({"APP_ENV": "test", "INTERNAL_API_TOKEN": "match-secret"})
    client = TestClient(create_app(settings, match_service=_StubMatchService()))  # type: ignore[arg-type]

    unauth = client.post(
        "/internal/v1/match",
        json={"snapshot_date": "2026-12-07", "direction": "NLP"},
    )
    assert unauth.status_code == 401

    ok = client.post(
        "/internal/v1/match",
        headers={"X-Internal-Token": "match-secret", "X-Request-ID": "req-m1"},
        json={"snapshot_date": "2026-12-07", "direction": "NLP", "top_k": 5},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["request_id"] == "req-m1"
    assert body["data"]["items"][0]["advisor_id"] == "stanford-alice-chen"

    extra = client.post(
        "/internal/v1/match",
        headers={"X-Internal-Token": "match-secret"},
        json={"snapshot_date": "2026-12-07", "direction": "NLP", "contact": "leaked"},
    )
    assert extra.status_code == 400
    assert extra.json()["error"]["code"] == "invalid_body"


def test_internal_drafts_and_stream_endpoints():
    class _StubDraftService:
        def generate_draft_dict(self, **kwargs):
            if kwargs["advisor_id"] == "missing-advisor":
                raise AdvisorNotFoundError("not found")
            return {
                "advisor_id": kwargs["advisor_id"],
                "template_id": kwargs.get("template_id") or "first_contact",
                "subject": "[intended start term] PhD inquiry — NLP",
                "body": "Dear Professor Chen,\n\nHello.\n\nBest regards,\n[Your name]",
                "missing_fields": ["intended_start_term"],
                "mode": "ai-template",
            }

        def prepare_draft_stream(self, **kwargs):
            draft = self.generate_draft_dict(**kwargs)

            def _gen():
                yield f'event: start\ndata: {{"advisor_id":"{draft["advisor_id"]}"}}\n\n'
                yield 'event: meta\ndata: {"advisor_id":"stanford-alice-chen"}\n\n'
                yield 'event: chunk\ndata: {"delta":"Dear Professor Chen,"}\n\n'
                yield f'event: done\ndata: {{"advisor_id":"{draft["advisor_id"]}"}}\n\n'

            return _gen()

    settings = load_settings({"APP_ENV": "test", "INTERNAL_API_TOKEN": "draft-secret"})
    client = TestClient(create_app(settings, draft_service=_StubDraftService()))  # type: ignore[arg-type]

    unauth = client.post(
        "/internal/v1/drafts",
        json={"snapshot_date": "2026-12-07", "advisor_id": "stanford-alice-chen"},
    )
    assert unauth.status_code == 401

    ok = client.post(
        "/internal/v1/drafts",
        headers={"X-Internal-Token": "draft-secret", "X-Request-ID": "req-d1"},
        json={
            "snapshot_date": "2026-12-07",
            "advisor_id": "stanford-alice-chen",
            "experience": "Quantization research",
            "variant": 1,
        },
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["request_id"] == "req-d1"
    assert body["data"]["advisor_id"] == "stanford-alice-chen"
    assert body["data"]["template_id"] == "first_contact"

    not_found = client.post(
        "/internal/v1/drafts",
        headers={"X-Internal-Token": "draft-secret"},
        json={"snapshot_date": "2026-12-07", "advisor_id": "missing-advisor"},
    )
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "advisor_not_found"

    extra = client.post(
        "/internal/v1/drafts",
        headers={"X-Internal-Token": "draft-secret"},
        json={"snapshot_date": "2026-12-07", "advisor_id": "stanford-alice-chen", "email": "no"},
    )
    assert extra.status_code == 400
    assert extra.json()["error"]["code"] == "invalid_body"

    stream_res = client.post(
        "/internal/v1/drafts/stream",
        headers={"X-Internal-Token": "draft-secret", "X-Request-ID": "req-d2"},
        json={"snapshot_date": "2026-12-07", "advisor_id": "stanford-alice-chen"},
    )
    assert stream_res.status_code == 200
    assert stream_res.headers["content-type"].startswith("text/event-stream")
    assert stream_res.headers["X-Accel-Buffering"] == "no"
    assert "event: meta" in stream_res.text
    assert "event: done" in stream_res.text


@pytest.mark.parametrize("default_snapshot", ["2026-12-07", "ab" * 32, "disabled"])
def test_internal_sync_vectors_endpoint(default_snapshot):
    from worker.sync_vectors import SyncSummary

    class _StubSyncService:
        def sync_once(self, snapshot_date=None):
            return SyncSummary(
                snapshot_date=snapshot_date or default_snapshot,
                total_faculty=3,
                upserted=3,
                skipped_unchanged=0,
                deleted=0,
            )

        def status(self):
            return {"last_snapshot_date": "2026-12-07"}

    settings = load_settings({"APP_ENV": "test", "INTERNAL_API_TOKEN": "sync-secret"})
    client = TestClient(create_app(settings, sync_service=_StubSyncService()))  # type: ignore[arg-type]

    unauth = client.post("/internal/v1/sync-vectors")
    assert unauth.status_code == 401

    ok = client.post(
        "/internal/v1/sync-vectors",
        headers={"X-Internal-Token": "sync-secret", "X-Request-ID": "req-s1"},
        json={"snapshot_date": "2026-12-07"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["request_id"] == "req-s1"
    assert body["data"]["snapshot_date"] == "2026-12-07"
    assert body["data"]["upserted"] == 3

    headers = {"X-Internal-Token": "sync-secret"}
    full = client.post("/internal/v1/sync-vectors", headers=headers, json={})
    assert full.status_code == 200
    assert full.json()["data"]["snapshot_date"] == default_snapshot
    if default_snapshot != "2026-12-07":
        invalid = client.post(
            "/internal/v1/sync-vectors", headers=headers, json={"snapshot_date": default_snapshot}
        )
        assert invalid.status_code == 400



def test_trace_uses_only_route_templates(monkeypatch):
    import json
    from app.middleware.internal_auth import requests_log

    records = []
    monkeypatch.setattr(requests_log, "info", lambda message: records.append(json.loads(message)))
    client = _make_client()
    res = client.get("/internal/private-query?token=secret", headers={"X-Request-ID": "trace-42"})
    assert res.status_code == 401
    assert len(records) == 1
    assert records[0]["request_id"] == "trace-42"
    assert records[0]["status"] == 401
    assert records[0]["route"] == "unknown"
    assert "private-query" not in str(records) and "secret" not in str(records)


@pytest.mark.parametrize("field", ["X-Internal-Token", "X-AI-Budget-Ms", "Content-Type"])
def test_ambiguous_internal_headers(field):
    headers = [("X-Internal-Token", "test-internal-secret"), ("X-AI-Budget-Ms", "100"),
               ("Content-Type", "application/json"), (field, "other")]
    res = _make_client().get("/internal/v1/ping", headers=headers)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "ambiguous_headers"
    assert "test-internal-secret" not in res.text
    assert res.headers["Cache-Control"] == "no-store"
