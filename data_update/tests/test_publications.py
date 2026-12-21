"""Offline regression cases for multi-source publication and intake evidence."""

import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lxml import html

from cs30 import publications as papers
from cs30.first_party import targets, home_works, guidance
from cs30.evidence import Profile, parse_notices
from cs30.quality import flags

DAY = "2026-12-21"
HOME = "https://research.example.edu/~jkim/"
TITLE = "Decisions under uncertainty in longitudinal data"
PERSON = {"name": "Jo Kim", "school_key": "cmu", "id": "p"}


def sample(num=42):
    return dict(
        id=f"https://openalex.org/W{num}",
        title=TITLE,
        publication_year=2024,
        publication_date="2024-05-01",
        type="article",
        doi=f"https://doi.org/10.1000/p.{num}",
        primary_location={
            "source": {"type": "journal", "display_name": "Journal of Example"}
        },
        authorships=[
            dict(
                author={"id": "https://openalex.org/A1", "display_name": "Jo Kim"},
                raw_author_name="Jo Kim",
                institutions=[{"id": "https://openalex.org/I74973139"}],
            )
        ],
    )


def author():
    return dict(
        PERSON,
        refresh={},
        citation_metrics={
            "openalex": dict(status="verified", author_id="A1", total_citations=133)
        },
    )


def oa(item):
    return papers.oa_work(item, "A1", PERSON, 2022, 2026, DAY)


class PublicationTests(unittest.TestCase):
    def test_year_type_and_owner(self):
        self.assertEqual(oa(sample())["kind"], "published")
        for change in [
            dict(publication_date="2027-01-01"),
            dict(publication_year=2019),
            dict(type="editorial"),
            dict(is_retracted=True),
            dict(authorships=[]),
            dict(title="Erratum to Article 41"),
        ]:
            self.assertIsNone(oa(dict(sample(), **change)))
        wrong = sample()
        wrong["authorships"][0]["raw_author_name"] = "Andy Smith"
        self.assertIsNone(oa(wrong))

    def test_page_cursor_and_removed_id(self):
        calls = []

        class Fake:
            def __init__(self, *unused):
                self.stop = None
                self.calls = Counter()
                self.session = SimpleNamespace(
                    headers={"Authorization": "test"}, close=lambda: None
                )

            def call(self, route, params):
                calls.append(params["cursor"])
                return {
                    "meta": {"count": 2, "next_cursor": "NEXT"},
                    "results": [sample(9 if params["cursor"] == "*" else 10)],
                }

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(papers, "Source", Fake),
        ):
            client = SimpleNamespace(path=Path(folder), run="isolated")
            out, log = papers.openalex_works({"p": author()}, client, DAY)
            self.assertEqual(calls, ["*", "NEXT"])
            self.assertEqual(len(out["p"]), 2)
            self.assertEqual(log["check"]["pages"], 2)
            self.assertFalse(papers.openalex_works({}, client, DAY)[0])

    def test_affiliation_collision_without_chained_inference(self):
        a = author()
        hits = [oa(sample(i)) for i in range(11)]
        for i, x in enumerate(hits):
            if i >= 2:
                x["_institutions"] = [f"I{3000 + i}"]
            x["_peers"] = (
                ["A111"] if i < 2 else ["A111", "A222"] if i == 2 else ["A222"]
            )
        result = {"p": hits}
        report = papers.screen_authorships({"p": a}, result, {}, [])
        self.assertEqual(len(result["p"]), 3)
        self.assertEqual(report["withheld_works"], 8)
        self.assertIsNone(a["citation_metrics"]["openalex"]["total_citations"])
        self.assertEqual(
            result["p"][2]["proof"]["corroboration"], "recurring_coauthors"
        )

    def test_doi_proof_and_coauthors(self):
        people = {"cmu": {"p": author(), "q": dict(PERSON, id="q")}}
        old = dict(
            title=TITLE,
            year=2024,
            url="https://doi.org/10.1000/P.42",
            venue="Journal",
            dblp_key="journals/test/Kim24",
        )
        db = {"cmu": [dict(old, faculty_id=rid) for rid in people["cmu"]]}
        work = oa(sample())
        for field in ("_institutions", "_peers"):
            work.pop(field)
        pre = dict(
            work,
            url="https://arxiv.org/abs/2312.12345",
            kind="preprint",
            year=2023,
            doi=None,
            proof=dict(source="homepage", url=HOME, authorship="named_byline"),
        )
        merged, stats = papers.unify(people, db, [{"p": [work, pre]}])
        self.assertEqual((stats["distinct_works"], stats["associations"]), (1, 2))
        self.assertEqual([len(w["evidence"]) for w in merged["cmu"]], [3, 1])
        self.assertTrue(flags(people["cmu"]["p"])["published_papers"])
        self.assertFalse(flags(people["cmu"]["q"])["oa_papers"])

    def test_no_synthetic_dblp_url_for_short_duplicate(self):
        v = papers.make(
            "Small Title?",
            2025,
            "",
            "https://domain.example/paper.pdf",
            "other",
            papers.evidence("homepage", HOME, authorship="named_byline"),
            2022,
            2026,
        )
        rows, stats = papers.unify({"cmu": {"p": author()}}, {}, [{"p": [v, dict(v)]}])
        self.assertEqual(stats["associations"], 1)
        self.assertTrue(rows["cmu"][0]["work_id"].startswith("work:"))
        self.assertNotIn("dblp_key", rows["cmu"][0])

    def test_same_site_and_byline(self):
        doc = html.fromstring(
            '<div><a href="pubs/">Selected publications</a><a href="/college">Join us</a><a href="https://other.example.edu">Papers</a></div>'
        )
        self.assertEqual(targets(doc, HOME), [(HOME + "pubs/", "works")])
        for name, count in [("Jo Kim", 1), ("Jenny Kim", 0)]:
            el = html.fromstring(
                f'<ul><li>{name} and Andrew Park. <a href="paper.pdf">{TITLE}</a> ICML 2025.</li></ul>'
            )
            self.assertEqual(len(list(home_works(PERSON, el, HOME, 2026))), count)

    def test_dated_notices_preserve_negation(self):
        for message, status in [
            ("I am recruiting PhD students for 2027 onward", "looking"),
            (
                "I do not have current PhD/MS/undergrad/postdoc research openings, or for Fall 2027 cycle.",
                "not_recruiting",
            ),
            (
                "Our group will have multiple openings for Fall 2027 Ph.D. students.",
                "looking",
            ),
            ("I am hiring research interns for Summer 2027.", "looking"),
        ]:
            self.assertEqual(
                parse_notices(Profile(passages=[message]), HOME, 2026, DAY)[0][0][
                    "status"
                ],
                status,
            )
        for msg in [
            "I might be hiring PhD students in Fall 2027.",
            "I am looking for PhD students.",
            "I am moving to a different university in 2027 and I am recruiting PhD students for Fall 2027.",
        ]:
            self.assertFalse(parse_notices(Profile(passages=[msg]), HOME, 2026, DAY)[0])

    def test_visitor_policy_is_not_an_offer(self):
        self.assertEqual(
            guidance("Please do not contact me directly about summer internships."),
            "contact_restriction",
        )
        self.assertFalse(guidance("I worked as an intern during my PhD."))
        self.assertFalse(
            guidance("Please email me if you are a prospective postdoctoral fellow.")
        )
        self.assertEqual(
            guidance(
                "Interested PhD students should apply to my group through this program.",
                "join",
            ),
            "application_route",
        )

    def test_split_appointment_and_named_shell(self):
        from cs30.evidence import inspect_page
        from cs30.net import Reply
        from cs30.rendering import shell_page

        code = b'<html><title>Jo Kim</title><body><div id="app"></div><script src="site.js"></script></body></html>'
        self.assertTrue(shell_page(Reply(HOME, 200, code)))
        campus = dict(domain="example.edu", school_pattern="Example University")
        source = b"<html><title>Jo Kim</title><body><p>Department of Computer Science, Example University</p><p>Office 104</p><p>Research interests</p><p>I am a professor specializing in distributed systems.</p></body></html>"
        self.assertTrue(inspect_page(source, HOME, ["Jo Kim"], campus).current)
        self.assertFalse(
            inspect_page(
                source.replace(b"I am", b"I was"), HOME, ["Jo Kim"], campus
            ).current
        )
        self.assertFalse(
            inspect_page(
                source, "https://other.example.net/", ["Jo Kim"], campus
            ).current
        )

    def test_homepage_award_or_name_is_not_a_paper(self):
        for t in ("Best Demo Nominee", "ICSE 2026 Demo", "Delu Louis Zhao"):
            el = html.fromstring(
                f'<ul><li>Peter Smith, <b>{t}</b>, Jo Kim, Alex Alice. <a href="paper.pdf">PDF</a> ICML 2026.</li></ul>'
            )
            self.assertFalse(list(home_works(PERSON, el, HOME, 2026)))
