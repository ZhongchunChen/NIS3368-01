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


def test_redact_pii_masks_chinese_prefixed_student_id_and_landline():
    sample = (
        "我是申请人，我的学号：521030910001，联系电话：021-12345678，"
        "家庭座机：(0755) 88889999，手机：138-1234-5678，国际电话 +86-21-87654321，"
        "我的微信号：wx_demo99。研究方向为自然语言处理。"
    )
    res = redact_pii(sample)

    for leaked in (
        "521030910001",
        "021-12345678",
        "88889999",
        "138-1234-5678",
        "87654321",
        "wx_demo99",
    ):
        assert leaked not in res.text, f"PII leaked: {leaked} in {res.text}"

    assert "[REDACTED_STUDENT_ID]" in res.text
    assert "[REDACTED_PHONE]" in res.text
    assert "[REDACTED_CONTACT]" in res.text
    assert "研究方向为自然语言处理。" in res.text

    # Idempotency check
    second = redact_pii(res.text)
    assert second.text == res.text
    assert second.total_redactions == 0


def test_redact_pii_preserves_research_years_and_metrics():
    clean = "Published 3 papers in ACL 2025 and ICML 2026 with 1200 citations."
    res = redact_pii(clean)
    assert res.text == clean
    assert res.total_redactions == 0

    boundary = "Phone: 555-1234. 2025 NeurIPS paper."
    boundary_res = redact_pii(boundary)
    assert "555-1234" not in boundary_res.text
    assert "2025 NeurIPS paper." in boundary_res.text


def test_load_settings_validates_production_token():
    cfg = load_settings({"APP_ENV": "test", "AI_MAX_UPLOAD_MB": "10"})
    assert cfg.timezone == "Asia/Shanghai"
    assert cfg.max_upload_bytes == 10 * 1024 * 1024

    for bad_env, expected in [
        ({"APP_ENV": "production"}, "INTERNAL_API_TOKEN"),
        (
            {
                "APP_ENV": "production",
                "INTERNAL_API_TOKEN": "dev-insecure-internal-token-change-me",
                "MYSQL_PASSWORD": "strong-prod-db-password",
            },
            "INTERNAL_API_TOKEN",
        ),
        (
            {
                "APP_ENV": "production",
                "INTERNAL_API_TOKEN": "short-token",
                "MYSQL_PASSWORD": "strong-prod-db-password",
            },
            "INTERNAL_API_TOKEN",
        ),
        (
            {
                "APP_ENV": "production",
                "INTERNAL_API_TOKEN": "strong-prod-internal-token-2026",
                "MYSQL_PASSWORD": "change-me-mysql-password",
            },
            "MYSQL_PASSWORD",
        ),
    ]:
        try:
            load_settings(bad_env)
            assert False, f"expected ValueError for {bad_env}"
        except ValueError as exc:
            assert expected in str(exc)

    ok_prod = load_settings(
        {
            "APP_ENV": "production",
            "INTERNAL_API_TOKEN": "strong-prod-internal-token-2026",
            "MYSQL_PASSWORD": "strong-prod-db-password",
        }
    )
    assert ok_prod.app_env == "production"
