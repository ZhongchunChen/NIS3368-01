"""In-memory PDF validation and text extraction (never persists uploads to disk)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

PDF_MAGIC_HEADER = b"%PDF-"
DEFAULT_MAX_PDF_BYTES = 10 * 1024 * 1024  # 10 MiB


class PDFValidationError(ValueError):
    """Base error for rejected PDF payloads."""


class PDFTooLargeError(PDFValidationError):
    """Raised when an uploaded PDF exceeds the configured byte cap."""


class InvalidPDFError(PDFValidationError):
    """Raised when the payload is empty, lacks %PDF- magic bytes, or cannot be parsed."""


class PDFParserUnavailableError(RuntimeError):
    """Raised when PyMuPDF (fitz) is not installed in the active Python environment."""


@dataclass(frozen=True)
class ParsedPDF:
    text: str
    page_count: int
    byte_size: int


def validate_pdf_bytes(data: bytes, max_bytes: int = DEFAULT_MAX_PDF_BYTES) -> None:
    """Verify PDF byte size and %PDF- magic header strictly in memory."""
    if not data:
        raise InvalidPDFError("uploaded PDF is empty")
    if len(data) > max_bytes:
        raise PDFTooLargeError(f"uploaded PDF exceeds {max_bytes} byte limit")
    if not data.startswith(PDF_MAGIC_HEADER):
        raise InvalidPDFError("uploaded file does not start with %PDF- magic header")


def parse_pdf_in_memory(
    data: bytes,
    *,
    max_bytes: int = DEFAULT_MAX_PDF_BYTES,
    max_pages: int = 20,
    opener: Callable[..., Any] | None = None,
) -> ParsedPDF:
    """Validate and extract text from PDF bytes completely in memory.

    Never writes uploaded resume bytes to disk.
    """
    validate_pdf_bytes(data, max_bytes=max_bytes)

    if opener is None:
        try:
            import fitz  # type: ignore
        except ImportError as exc:
            raise PDFParserUnavailableError("PyMuPDF (fitz) is required for PDF parsing") from exc
        opener = fitz.open

    try:
        doc = opener(stream=data, filetype="pdf")
    except Exception as exc:
        raise InvalidPDFError("failed to parse PDF stream") from exc

    try:
        total_pages = len(doc)
        if total_pages == 0:
            raise InvalidPDFError("PDF contains no pages")
        limit = min(total_pages, max_pages)
        chunks: list[str] = []
        for idx in range(limit):
            page = doc[idx]
            extracted = page.get_text("text") or ""
            if extracted.strip():
                chunks.append(extracted.strip())
    finally:
        close_fn = getattr(doc, "close", None)
        if callable(close_fn):
            close_fn()

    return ParsedPDF(
        text="\n\n".join(chunks),
        page_count=total_pages,
        byte_size=len(data),
    )
