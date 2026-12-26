import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from import_faculty import load_release


def write_fixture(root, *, bad_association=False):
    packages = root / "分校压缩包"
    packages.mkdir(parents=True)
    manifest = {
        "as_of": "2026-12-11", "school_count": 1, "totals": {"personnel": 31},
        "schools": [{
            "school_key": "fixture", "school": "Example University",
            "package": "fixture.zip", "coverage": {"personnel": 31},
        }],
    }
    (root / "覆盖与来源.json").write_text(json.dumps(manifest), encoding="utf-8")
    people = [
        {
            "id": f"fixture-{index:02}", "school_key": "fixture",
            "name": f"Example Advisor {index:02}", "official_topics": [{"value": "Large language models"}],
            "community_notes": [{"text": "Do not export private notes"}],
        }
        for index in range(31)
    ]
    people[0].update(
        official_profile="https://example.edu/faculty/example",
        portrait={"url": "ftp://example.edu/photo"},
        google_scholar={"total_citations": 0, "observed_at": "2026-12-11"},
        admissions={"verified_notices": [{"year": 2027, "degree": "PhD", "year_basis": "entry", "status": "looking"}]},
    )
    works = [
        {
            "faculty_id": "foreign-id" if bad_association else "fixture-00",
            "dblp_key": f"conf/test/{year}", "year": year,
            "title": "Large language models and research evaluation",
            "url": "https://example.edu/papers/one",
        }
        for year in (2022, 2026)
    ]
    with ZipFile(packages / "fixture.zip", "w") as archive:
        archive.writestr("faculty.jsonl", "\n".join(map(json.dumps, people)))
        archive.writestr("publications_2022_2026.jsonl", "\n".join(map(json.dumps, works)))


class ReleaseTest(unittest.TestCase):
    def test_projects_only_public_fields_and_preserves_missing_metrics(self):
        with TemporaryDirectory() as folder:
            root = Path(folder) / "release"
            write_fixture(root)
            snapshot = load_release(root)
        self.assertEqual(snapshot["firstYear"], 2022)
        self.assertEqual(len(snapshot["advisors"]), 31)
        first, second = snapshot["advisors"][:2]
        self.assertEqual((first["publications"], first["recentPublications"], first["citations"]), (2, 1, 0))
        self.assertEqual(first["admissions"][0]["year"], 2027)
        self.assertIn("大语言模型", first["languages"])
        self.assertIsNone(second["publications"])
        self.assertIsNone(second["citations"])
        self.assertIsNone(first["portraitUrl"])
        self.assertNotIn("community_notes", first)

    def test_rejects_publication_associations_from_another_school(self):
        with TemporaryDirectory() as folder:
            root = Path(folder) / "release"
            write_fixture(root, bad_association=True)
            with self.assertRaisesRegex(ValueError, "Publication association"):
                load_release(root)


if __name__ == "__main__":
    unittest.main()
