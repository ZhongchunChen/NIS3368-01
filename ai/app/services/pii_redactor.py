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

# Mainland China mobile numbers (+86 optional, with optional internal hyphens/spaces).
_CN_MOBILE_RE = re.compile(r"(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d(?:[-\s]?\d{4}){2}(?!\d)")

# Mainland China landline numbers (e.g., 021-12345678, (021) 12345678, 0755-88889999, +86-21-12345678).
_CN_LANDLINE_RE = re.compile(
    r"(?<!\d)(?:(?:\+?86[-\s]?)?(?:\(0\d{2,3}\)\s*|0\d{2,3}[-\s])\d{7,8}|\+?86[-\s]\d{2,3}[-\s]\d{7,8})(?!\d)"
)

# International formatted phone numbers (e.g., +1 (415) 555-0199, 415-555-0199).
_INTL_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[-\s.]?)?(?:\(\d{2,4}\)|\d{3})[-\s.]\d{3,4}[-\s.]\d{4}(?!\d)"
)

# Labeled phone numbers (English word-bounded OR Chinese labels without \b so "我的联系电话：" matches).
_LABELED_PHONE_RE = re.compile(
    r"(?i)((?:\b(?:phone|tel|telephone|mobile|cell)|联系电话|电话号码?|手机号?|座机)\s*[:：]?\s*)"
    r"(\+?(?:\(\d{2,4}\)[-\s]?|\d)(?:[-\s.]?(?:\(\d{2,4}\)|\d)){6,15})(?!\d)"
)

# Labeled student/applicant/document IDs (Chinese labels must NOT have leading \b since CJK chars are \w).
_STUDENT_ID_RE = re.compile(
    r"(?i)((?:\b(?:student\s*id|stu\.?\s*id|applicant\s*id)|学号|证件号|身份证号|护照号)\s*[:：#]?\s*)([A-Za-z0-9-]{5,24})"
)

# Labeled WeChat/QQ handles.
_SOCIAL_HANDLE_RE = re.compile(
    r"(?i)((?:\b(?:wechat|weixin|qq)|微信号?|QQ号?)\s*[:：]?\s*)([A-Za-z0-9_.-]{4,32})"
)


@dataclass(frozen=True)
class RedactionResult:
    text: str
    counts: dict[str, int]

    @property
    def total_redactions(self) -> int:
        return sum(self.counts.values())


def redact_pii(text: str) -> RedactionResult:
    """Redact emails, phone/landline numbers, national/student IDs, and contact handles.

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
    _sub(_CN_LANDLINE_RE, "[REDACTED_PHONE]", "phone")
    _sub(_INTL_PHONE_RE, "[REDACTED_PHONE]", "phone")
    _sub(_LABELED_PHONE_RE, r"\1[REDACTED_PHONE]", "phone")

    return RedactionResult(text=current, counts=counts)
