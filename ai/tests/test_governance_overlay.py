"""Verify governance revision overlay parity between Go catalog and Python AI vector sync."""

from __future__ import annotations

from app.services.faculty_repo import (
    FacultyDocument,
    MySQLFacultyRepository,
    PaperRef,
    apply_revisions_to_documents,
    build_embedding_text,
)


def test_apply_revisions_overlays_active_and_conflict_but_skips_release_and_orphan():
    docs = [
        FacultyDocument(
            snapshot_date="2026-12-24",
            faculty_id="mit-ada",
            school_key="mit",
            school_name_en="MIT",
            name="Ada Lovelace",
            title="Associate Professor",
            role_group="tenured",
            topics=("Old scraped topic",),
            statements=("Noisy scraped sidebar text",),
            papers=(PaperRef("conf/icml/Ada25", "Verified Neural Compilers", 2025, "ICML", "published"),),
        ),
        FacultyDocument(
            snapshot_date="2026-12-24",
            faculty_id="stanford-bob",
            school_key="stanford",
            school_name_en="Stanford University",
            name="Bob Lee",
            title="",
            role_group="tenure-track",
            topics=(),
            statements=(),
            papers=(),
        ),
    ]
    revisions = [
        {
            "appointment_id": "cs__mit-ada",
            "field_name": "title",
            "revision": 2,
            "school_key": "mit",
            "base_value": "Associate Professor",
            "manual_value": "Full Professor",
            "decision": "set",
        },
        {
            "appointment_id": "cs__mit-ada",
            "field_name": "directions",
            "revision": 3,
            "school_key": "mit",
            "base_value": "Earlier base",
            "manual_value": "Program Synthesis · Formal Verification",
            "decision": "keep",
        },
        # Released edit must revert to raw source
        {
            "appointment_id": "cs__mit-ada",
            "field_name": "name",
            "revision": 4,
            "school_key": "mit",
            "base_value": "Ada Lovelace",
            "manual_value": "",
            "decision": "release",
        },
        # Orphaned edit (school changed from cmu -> stanford) must not apply
        {
            "appointment_id": "cs__stanford-bob",
            "field_name": "directions",
            "revision": 1,
            "school_key": "cmu",
            "base_value": "",
            "manual_value": "Distributed Systems",
            "decision": "set",
        },
    ]

    result = apply_revisions_to_documents("cs", docs, revisions)
    ada, bob = result
    assert ada.name == "Ada Lovelace"
    assert ada.title == "Full Professor"
    assert ada.topics == ("Program Synthesis · Formal Verification",)
    assert ada.statements == ()
    assert len(ada.papers) == 1
    text = build_embedding_text(ada)
    assert "Program Synthesis · Formal Verification" in text
    assert "Noisy scraped sidebar text" not in text
    assert "Verified Neural Compilers" in text

    assert bob.topics == ()


def test_apply_revisions_preserves_facets_and_papers_for_non_cs_subjects():
    docs = [
        FacultyDocument(
            snapshot_date="2026-12-24",
            faculty_id="bio-1",
            school_key="mit",
            school_name_en="",
            name="",
            title="",
            role_group="bio",
            topics=("", "CRISPR", "Mouse", "Genome Editing Paper"),
        )
    ]
    tails = {"bio-1": ("CRISPR", "Mouse", "Genome Editing Paper")}
    revisions = [
        {
            "appointment_id": "bio__bio-1",
            "field_name": "directions",
            "revision": 1,
            "school_key": "mit",
            "base_value": "",
            "manual_value": "Single-cell epigenomics and developmental biology",
            "decision": "set",
        }
    ]
    overlaid = apply_revisions_to_documents("bio", docs, revisions, preserved_tail_by_id=tails)
    assert overlaid[0].topics == (
        "Single-cell epigenomics and developmental biology",
        "CRISPR",
        "Mouse",
        "Genome Editing Paper",
    )


def test_load_revisions_tolerates_missing_table_1146():
    class MissingTableError(Exception):
        pass

    class FakeCursor:
        def execute(self, *_args):
            raise MissingTableError(1146, "Table 'jiaoliu.advisor_revisions' doesn't exist")

    assert MySQLFacultyRepository._load_revisions(FakeCursor(), "cs") == []
