"""Regex-based PII redaction applied before sending any text to external LLMs."""

from __future__ import annotations

from dataclasses import dataclass
import re

_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9._%+-])"
)

# Mainland China 18-digit citizen ID numbers (birth year 19xx/20xx).
_CN_NATIONAL_ID_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)

# Mainland China mobile numbers (+86 optional) and international formatted phone numbers.
_CN_MOBILE_RE = re.compile(r"(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d{9}(?!\d)")
_INTL_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[-\s.]?)?(?:\(\d{2,4}\)|\d{3})[-\s.]\d{3,4}[-\s.]\d{4}(?!\d)"
)

# Labeled student ID / applicant ID / WeChat / QQ identifiers.
_STUDENT_ID_RE = re.compile(
    r"(?i)(\b(?:student\s*id|stu\.?\s*id|applicant\s*id|学号|证件号)\s*[:：#]?\s*)([A-Za-z0-9-]{5,24})"
)
_SOCIAL_HANDLE_RE = re.compile(
    r"(?i)(\b(?:wechat|weixin|qq)\s*[:：]?\s*|微信号?\s*[:：]?\s*)([A-Za-z0-9_.-]{4,32})"
)


@dataclass(frozen=True)
class RedactionResult:
    text: str
    counts: dict[str, int]

    @property
    def total_redactions(self) -> int:
        return sum(self.counts.values())


def redact_pii(text: str) -> RedactionResult:
    """Redact emails, phone numbers, national/student IDs, and contact handles.

    Safe to call repeatedly (idempotent) and never mutates input strings.
    """
    if not text:
        return RedactionResult(text="", counts={})

    counts: dict[str, int] = {}
    current = text

    def _sub(pattern: re.Pattern[str], replacement: str, label: str) -> None:
        nonlocal current
        updated, n = pattern.subn(replacement, current)
        if n > 0:
            counts[label] = counts.get(label, 0) + n
            current = updated

    _sub(_EMAIL_RE, "[REDACTED_EMAIL]", "email")
    _sub(_CN_NATIONAL_ID_RE, "[REDACTED_ID]", "national_id")
    _sub(_STUDENT_ID_RE, r"\1[REDACTED_STUDENT_ID]", "student_id")
    _sub(_SOCIAL_HANDLE_RE, r"\1[REDACTED_CONTACT]", "contact")
    _sub(_CN_MOBILE_RE, "[REDACTED_PHONE]", "phone")
    _sub(_INTL_PHONE_RE, "[REDACTED_PHONE]", "phone")

    return RedactionResult(text=current, counts=counts)
