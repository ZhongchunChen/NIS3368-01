"""Unit tests for PII redaction before external LLM calls."""

from app.config import load_settings
from app.services.pii_redactor import redact_pii


def test_redact_pii_masks_email_phone_national_id_student_id_and_contact():
    sample = (
        "Applicant Alice, email: alice.chen@sjtu.edu.cn, "
        "phone +86 13812345678 or (415) 555-0199, "
        "ID 31010120010512123X, Student ID: 521030910001, "
        "WeChat: alice_wx99. Research on LLM quantization."
    )
    res = redact_pii(sample)

    for leaked in (
        "alice.chen@sjtu.edu.cn",
        "13812345678",
        "555-0199",
        "31010120010512123X",
        "521030910001",
        "alice_wx99",
    ):
        assert leaked not in res.text

    assert "[REDACTED_EMAIL]" in res.text
    assert "[REDACTED_PHONE]" in res.text
    assert "[REDACTED_ID]" in res.text
    assert "[REDACTED_STUDENT_ID]" in res.text
    assert "[REDACTED_CONTACT]" in res.text
    assert "Research on LLM quantization." in res.text
    assert res.total_redactions >= 6

    # Idempotency check
    second = redact_pii(res.text)
    assert second.text == res.text
    assert second.total_redactions == 0


def test_redact_pii_preserves_research_years_and_metrics():
    clean = "Published 3 papers in ACL 2025 and ICML 2026 with 1200 citations."
    res = redact_pii(clean)
    assert res.text == clean
    assert res.total_redactions == 0


def test_load_settings_validates_production_token():
    cfg = load_settings({"APP_ENV": "test", "AI_MAX_UPLOAD_MB": "10"})
    assert cfg.timezone == "Asia/Shanghai"
    assert cfg.max_upload_bytes == 10 * 1024 * 1024

    try:
        load_settings({"APP_ENV": "production"})
        assert False, "expected ValueError when INTERNAL_API_TOKEN is missing in production"
    except ValueError as exc:
        assert "INTERNAL_API_TOKEN" in str(exc)
