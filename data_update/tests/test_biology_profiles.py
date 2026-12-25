"""Offline checks for department profiles and the per-school gate."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from bs4 import BeautifulSoup

from biology.profiles import (
    CONFIG,
    HOSTS,
    RULES,
    blocks,
    fetch,
    match,
    is_lab,
    passed,
    publications,
    evaluate,
    checked_sample,
)


class ProfilesTest(TestCase):
    def test_rules(self):
        self.assertEqual(set(CONFIG), set(HOSTS))
        self.assertEqual(set(CONFIG), set(RULES))
        for k, cfg in CONFIG.items():
            soup = BeautifulSoup("<main><h1>Example</h1></main>", "lxml")
            soup.select(cfg[1])
            soup.select(cfg[2])
            self.assertEqual(blocks(k, soup, cfg), ([], []))

    def test_identity(self):
        self.assertTrue(match("Rivera, Alex", "Alex N. Rivera, Ph.D."))
        self.assertTrue(match("Alex Smith", "Alex Smith, D.V.M., Ph.D."))
        self.assertFalse(match("Alex Lee", "Anne Lee"))
        self.assertFalse(match("Alex Bob Lee", "Alex Ben Lee"))
        self.assertFalse(match("Alex Lee", ""))

    def test_lab(self):
        self.assertTrue(is_lab("https://lab.example.edu", "Lab Website"))
        self.assertFalse(is_lab("https://www.youtube.com/watch?v=1", "Lab tour"))
        self.assertFalse(is_lab("https://example.edu/staff.docx", "Lab"))
        self.assertFalse(is_lab("https://example.edu/directory/", "Lab directory"))

    def test_gate(self):
        c = dict(requested=20, matched=18, title=14, research_any=12)
        self.assertTrue(passed(c))
        for field in ("matched", "title", "research_any"):
            self.assertFalse(passed({**c, field: c[field] - 1}))

    def test_pause(self):
        with TemporaryDirectory() as temp, patch("biology.profiles.Reader") as reader:
            reader.return_value.get.side_effect = ValueError("HTTP 429")
            row = dict(directory_id="id", official_profile="https://example.edu/a")
            for _ in range(2):
                fetch("uw", [row, row], Path(temp))
            reader.return_value.get.assert_called_once()
            reader.return_value.session.close.assert_called_once()

    def test_publications(self):
        soup = BeautifulSoup(
            "<p>Example article title (2021) PMID: 12345678</p>" * 2, "lxml"
        )
        row = dict(
            id="a",
            publication_summary={},
            school_key="bcm",
            official_profile="https://example.edu",
        )
        self.assertEqual(len(publications(row, soup.select("p"))), 1)
        self.assertEqual(row["publication_summary"]["listed_count"], 1)

    def test_fields_and_denominator(self):
        with TemporaryDirectory() as temp:
            d = Path(temp)
            row = dict(
                directory_id="a",
                name="Alex Lee",
                school_key="uw",
                official_profile="https://biology.washington.edu/people/lee",
                source="https://biology.washington.edu/people/faculty",
                directory_tags=["Genetics"],
                recruitment_text="legacy",
            )
            (d / "a.html").write_text(
                "<main><h1>Alex Lee</h1><a href='https://orcid.org/0000-0000-0000-0001'>ID</a><a href='https://scholar.google.com/citations?user=example'>Scholar</a></main>"
            )
            (d / "b.html").write_text("<main><h1>Somebody Else</h1></main>")
            results = evaluate(
                "uw",
                [dict(row, directory_id=k) for k in "abc"],
                d,
                d / "full",
                {"uw": "University of Washington"},
            )
            self.assertEqual(
                (
                    results["requested"],
                    results["downloaded"],
                    results["matched"],
                    results["research_any"],
                ),
                (3, 2, 1, 1),
            )
            profile = json.loads(
                (d / "full/uw/faculty.jsonl").read_text(encoding="utf8")
            )
            removed = {
                "college",
                "recruitment_text",
                "google_scholar",
                "identifier_candidates",
                "verified_notices",
                "admissions",
                "program_id",
            }
            self.assertFalse(removed.intersection(results))
            self.assertFalse(removed.intersection(profile))
            checked_sample(d, ["uw"])
            self.assertTrue((d / "checked_sample/coverage.csv").exists())
            manifest = json.loads((d / "checked_sample/manifest.json").read_text(encoding="utf8"))
            self.assertEqual((manifest["schema"], manifest["discipline"], manifest["schools"]), ("biology-v3", "bio", ["uw"]))

    def test_harvard_adjacent_sections(self):
        s = BeautifulSoup(
            '<div class="layout__item"><h3 class="title">Research</h3><div class="content"><p>Research paragraph.</p></div><h3 class="title">Selected Publications</h3><div class="content"><p>Citation here.</p></div></div>',
            "lxml",
        )
        a, b = blocks("harvard", s, CONFIG["harvard"])
        self.assertEqual([p.text for p in a], ["Research paragraph."])
        self.assertEqual([p.text for p in b], ["Citation here."])

    def test_publication_metadata(self):
        s = BeautifulSoup(
            "<div><h5>Example paper title</h5><cite>A. Example paper title. Journal 2022. DOI: 10.1000/test</cite><p>Unrelated summary</p></div>",
            "lxml",
        )
        row = dict(
            id="a",
            publication_summary={},
            school_key="yale",
            official_profile="https://example.edu",
        )
        paper = publications(row, s.select("h5"))[0]
        self.assertEqual(
            (paper["title"], paper["doi"], paper["year"]),
            ("Example paper title", "10.1000/test", 2022),
        )
        self.assertNotIn("Unrelated", paper["citation"])

    def test_role_group_and_local_work_id(self):
        with TemporaryDirectory() as temp:
            d = Path(temp)
            row = dict(
                directory_id="a",
                name="Alex Lee",
                school_key="uw",
                official_profile="https://biology.washington.edu/people/lee",
                source="https://biology.washington.edu/people/faculty",
                directory_tags=[],
            )
            (d / "a.html").write_text(
                '<main><h1>Alex Lee</h1><div class="field-name-field-job-title">Associate Professor</div></main>'
            )
            evaluate("uw", [row], d, d / "full", {"uw": "University of Washington"})
            profile = json.loads((d / "full/uw/faculty.jsonl").read_text(encoding="utf8"))
            self.assertEqual(profile["role_group"], "professorial_or_core")
        s = BeautifulSoup("<h5>Selected long paper title without external id (2023)</h5>", "lxml")
        paper = publications(dict(id="a", publication_summary={}, school_key="yale", official_profile="https://example.edu"), s.select("h5"))[0]
        self.assertTrue(paper["work_id"].startswith("local:"))
