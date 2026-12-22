"""Read-only advisor context loader for outreach email generation."""

from __future__ import annotations

from dataclasses import dataclass
import re

from app.services.faculty_repo import FacultyDocument, FacultyReadRepository, PaperRef

_PROFESSOR_TITLE_RE = re.compile(r"\bprofessor\b", re.IGNORECASE)


class AdvisorNotFoundError(LookupError):
    """Raised when (snapshot_date, faculty_id) does not exist in MySQL."""


@dataclass(frozen=True)
class AdvisorContext:
    snapshot_date: str
    faculty_id: str
    name: str
    surname: str
    official_title: str
    verified_salutation_title: str | None
    school_name_en: str
    topics: tuple[str, ...]
    statements: tuple[str, ...]
    papers: tuple[PaperRef, ...]


def extract_verified_salutation_title(official_title: str) -> str | None:
    """Return 'Professor' only when the verified official title states professorial rank."""
    if official_title and _PROFESSOR_TITLE_RE.search(official_title):
        return "Professor"
    return None


def extract_surname(name: str) -> str:
    parts = (name or "").split()
    return parts[-1] if parts else ""


class FacultyContextLoader:
    """Loads verified read-only advisor metadata and attributed titles from MySQL."""

    def __init__(self, repo: FacultyReadRepository) -> None:
        self._repo = repo

    def load(self, snapshot_date: str, advisor_id: str) -> AdvisorContext:
        docs = self._repo.load_faculty_documents(snapshot_date, [advisor_id])
        doc: FacultyDocument | None = docs.get(advisor_id)
        if doc is None:
            raise AdvisorNotFoundError(f"advisor not found: {advisor_id} on {snapshot_date}")

        return AdvisorContext(
            snapshot_date=doc.snapshot_date,
            faculty_id=doc.faculty_id,
            name=doc.name,
            surname=extract_surname(doc.name),
            official_title=doc.title,
            verified_salutation_title=extract_verified_salutation_title(doc.title),
            school_name_en=doc.school_name_en,
            topics=doc.topics,
            statements=doc.statements,
            papers=doc.papers,
        )
