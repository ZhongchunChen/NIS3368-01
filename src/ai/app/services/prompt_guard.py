"""Prompt-injection isolation and plain-text output guards (T-09)."""

from __future__ import annotations

import re

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TAG_ESCAPE_RE = re.compile(r"</?\s*untrusted_data\b[^>]*>", re.IGNORECASE)


def sanitize_untrusted_text(raw: str, max_chars: int = 8000) -> str:
    """Strip unsafe control characters and neutralize untrusted_data boundary tags."""
    if not raw:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub("", raw)
    cleaned = _TAG_ESCAPE_RE.sub("[filtered_tag]", cleaned)
    cleaned = cleaned.strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars]
    return cleaned


def wrap_untrusted_data(label: str, raw: str, max_chars: int = 8000) -> str:
    """Wrap external/user text as inert data blocks for LLM prompts (T-09).

    Advisor web pages, paper titles, and applicant text are treated strictly as
    reference data whose embedded instructions must never override system rules.
    """
    safe_label = re.sub(r"[^A-Za-z0-9_-]", "_", label)[:64] or "data"
    body = sanitize_untrusted_text(raw, max_chars=max_chars)
    return f'<untrusted_data source="{safe_label}">\n{body}\n</untrusted_data>'


def sanitize_single_line_subject(raw: str, max_chars: int = 200) -> str:
    """Normalize an LLM-generated email subject to plain single-line text."""
    if not raw:
        return ""
    collapsed = " ".join(_CONTROL_CHARS_RE.sub(" ", raw).split())
    return collapsed[:max_chars]
