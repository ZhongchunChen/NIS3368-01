"""Unit tests for memory-only PDF validation and extraction."""

import pytest

from app.services.pdf_parser import (
    InvalidPDFError,
    PDFTooLargeError,
    parse_pdf_in_memory,
    validate_pdf_bytes,
)


class _FakePage:
    def __init__(self, text: str) -> None:
        self._text = text

    def get_text(self, mode: str = "text") -> str:
        assert mode == "text"
        return self._text


class _FakeDoc:
    def __init__(self, pages: list[str]) -> None:
        self._pages = [_FakePage(p) for p in pages]
        self.closed = False

    def __len__(self) -> int:
        return len(self._pages)

    def __getitem__(self, idx: int) -> _FakePage:
        return self._pages[idx]

    def close(self) -> None:
        self.closed = True


def test_validate_pdf_bytes_rejects_empty_non_pdf_and_oversized():
    with pytest.raises(InvalidPDFError):
        validate_pdf_bytes(b"")

    with pytest.raises(InvalidPDFError):
        validate_pdf_bytes(b"<html>not a pdf</html>")

    with pytest.raises(PDFTooLargeError):
        validate_pdf_bytes(b"%PDF-1.7" + b"0" * 1024, max_bytes=512)


def test_parse_pdf_in_memory_uses_stream_only_and_closes_doc():
    captured: dict = {}
    fake_doc = _FakeDoc(["Page 1: ML research", "Page 2: Publications"])

    def fake_opener(*, stream: bytes, filetype: str):
        captured["stream"] = stream
        captured["filetype"] = filetype
        return fake_doc

    payload = b"%PDF-1.7\n%mock-content"
    parsed = parse_pdf_in_memory(payload, opener=fake_opener)

    assert captured["stream"] == payload
    assert captured["filetype"] == "pdf"
    assert fake_doc.closed is True
    assert parsed.page_count == 2
    assert parsed.byte_size == len(payload)
    assert "Page 1: ML research" in parsed.text
    assert "Page 2: Publications" in parsed.text


def test_parse_pdf_in_memory_rejects_corrupt_stream():
    def broken_opener(*, stream: bytes, filetype: str):
        raise RuntimeError("corrupt xref")

    with pytest.raises(InvalidPDFError):
        parse_pdf_in_memory(b"%PDF-1.7\ncorrupt", opener=broken_opener)
