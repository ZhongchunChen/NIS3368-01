"""Regression cases for identity separation, scoped appointment and student evidence."""

import unittest
from types import SimpleNamespace
from lxml import html

from cs30.identity import strict_byline, bind_register
from cs30.paper_recovery import author_year_list, embedded, doi_link
from cs30.publications import screen_authorships
from cs30.first_party import targets
from cs30.alumni import current_members
from cs30.link_review import fix, canonical, relocate
from cs30.net import Reply

HOME = "https://example.edu/~kim/"
REG = "https://example.edu/people/jo"
CODE = "0000-0002-1825-0097"
DAY = "2026-12-21"


def person(name="Jo Kim"):
    return dict(
        id="a",
        name=name,
        school_key="cmu",
        also_listed_as=[],
        refresh=dict(
            official_directory_seen=True,
            current_role_reconfirmed=True,
            source_attempts={HOME: dict(identity_confirmed=True, result="read")},
        ),
    )


class EvidenceTests(unittest.TestCase):
    def test_doi_chapter_escaping(self):
        from cs30.publications import canonical_doi

        self.assertEqual(
            canonical_doi(r"10.1007/978-3-1234\_2"), "10.1007/978-3-1234_2"
        )
        self.assertEqual(
            canonical_doi("https://doi.org/10.1007/978-3-1234%5C_2"),
            "10.1007/978-3-1234_2",
        )

    def test_raw_name_not_one_character_overlap(self):
        self.assertFalse(strict_byline(person(), "Jessica Kim"))
        self.assertFalse(strict_byline(person("Jo Alice Kim"), "Jo Anne Kim"))
        self.assertTrue(strict_byline(person("Jo A. Kim"), "Kim, Jo Alice"))
        self.assertTrue(strict_byline(person(), "J. Kim"))
        self.assertFalse(strict_byline(person(), "J. Smith"))

    def test_numbered_identity_and_shared_alias(self):
        refs = [
            dict(name=v, homepage=HOME, orcid=CODE, scholarid="123456789012")
            for v in ("Jo Kim 0032", "Jo M. Kim")
        ]
        p = person()
        bind_register({"cmu": {"a": p}}, {"cmu": refs})
        c = p["refresh"]["bibliographic_name"]
        self.assertEqual({c["name"], *c["aliases"]}, {"Jo Kim 0032", "Jo M. Kim"})
        refs[1]["orcid"] = ""
        bind_register({"cmu": {"a": p}}, {"cmu": refs})
        self.assertNotIn("bibliographic_name", p["refresh"])

    def test_two_owners_fail_closed(self):
        group = {"a": person(), "b": person("Jo S. Kim")}
        bind_register(
            {"cmu": group},
            {"cmu": [dict(name="Jo Kim 0001", homepage=HOME, orcid=CODE)]},
        )
        self.assertFalse(
            any(v["refresh"].get("bibliographic_name") for v in group.values())
        )

    def test_prior_years_not_just_recent_papers(self):
        p = person()
        p["citation_metrics"] = dict(
            openalex=dict(
                status="verified",
                total_citations=1200,
                evidence=dict(
                    affiliation_history=dict(
                        first=1950,
                        last=2026,
                        institutions=30,
                        years_at_school=4,
                        max_in_one_year=5,
                    )
                ),
            )
        )
        screen_authorships({"a": p}, {}, {}, [])
        self.assertEqual(
            p["citation_metrics"]["openalex"]["status"],
            "fragmented_affiliation_history",
        )
        self.assertIsNone(p["citation_metrics"]["openalex"]["total_citations"])

    def test_split_only_does_not_leak_into_metrics(self):
        p = person()
        p["citation_metrics"] = dict(
            openalex=dict(status="multiple_authors_for_orcid", total_citations=None)
        )
        w = {
            "title": "A long and descriptive title of a paper",
            "year": 2025,
            "doi": "10.1234/abc",
            "proof": dict(
                author_id="A234",
                author="Jo Kim",
                url="https://openalex.org/W100",
                candidate_only=True,
            ),
            "_institutions": ["I74973139"],
        }
        oa = {"a": [w]}
        screen_authorships({"a": p}, oa, {}, [])
        self.assertFalse(oa["a"])
        w["_extra_anchor"] = "named_page_full_title"
        oa = {"a": [w]}
        screen_authorships({"a": p}, oa, {}, [])
        self.assertEqual(len(oa["a"]), 1)
        self.assertIsNone(p["citation_metrics"]["openalex"]["total_citations"])

    def test_alias_from_header_and_bold_title(self):
        doc = html.fromstring(
            "<html><title>Jean Kim Wu (J. Jean Kim)</title><body><ul><li>Lee Jing and <b>J. Jean Kim</b> (2024). <b>Sampling methods for animal movement</b>. <i>Proceedings of the Wildlife Conference</i>.</li></ul></body></html>"
        )
        out = list(author_year_list(person("Jean Kim Wu"), doc, HOME, DAY))
        self.assertEqual(out[0]["title"], "Sampling methods for animal movement")
        self.assertFalse(
            list(author_year_list(person("Jean Williams"), doc, HOME, DAY))
        )

    def test_embedded_doi_and_full_name(self):
        doc = html.fromstring(
            '<html><script type="application/ld+json">{"@type":"ScholarlyArticle","author":{"name":"Jo Kim"},"datePublished":"2025-02-18","headline":"Reliable study of networked agents","url":"https://doi.org/10.2222/ABC"}</script></html>'
        )
        self.assertEqual(len(list(embedded(person(), doc, HOME, DAY))), 1)
        self.assertFalse(list(embedded(person("Jared Kim"), doc, HOME, DAY)))
        self.assertEqual(
            doi_link("https://dl.acm.org/doi/pdf/10.1234/name"), "10.1234/name"
        )
        self.assertFalse(doi_link("https://other.test/10.1234/name"))

    def test_hidden_former_heading(self):
        doc = html.fromstring(
            '<body><h2>Lab Alumni</h2><h3>Postdocs</h3><h3>PhD students</h3><ul><li><a href="person">Alex Lee</a></li></ul></body>'
        )
        self.assertEqual(list(current_members(doc, HOME, ["Jo Kim"])), [])

    def test_grid_name_and_labeled_current_section(self):
        doc = html.fromstring(
            '<div><h3>Current PhD students</h3><ul><li><h3><a href="a">Alex Lee</a></h3>PhD Student <a href="a">Read bio</a></li></ul></div>'
        )
        self.assertEqual(
            [r["name"] for r in current_members(doc, HOME, ["Jo Kim"])], ["Alex Lee"]
        )

    def test_page_moves_or_same_destination(self):
        self.assertEqual(
            canonical("http://www.example.edu/people/all-faculty/river/"),
            canonical("https://example.edu/people/faculty/river"),
        )
        self.assertEqual(
            relocate(
                Reply(
                    HOME,
                    200,
                    b'<html>My personal website has moved to <a href="https://new.example.net">new.example.net</a></html>',
                )
            ),
            "https://new.example.net/",
        )
        p = person()
        p.update(official_profile=REG, personal_homepage=HOME)
        r = Reply(REG, 200, b"<html><h1>Jo Kim</h1></html>")
        fix(p, dict(domain="example.edu"), SimpleNamespace(cached_ok=lambda _: r))
        self.assertIsNone(p["personal_homepage"])

    def test_join_subpath_only(self):
        doc = html.fromstring(
            '<div><a href="join.html">Read this</a><a href="/admissions/join">Join Us</a></div>'
        )
        self.assertEqual(targets(doc, HOME), [(HOME + "join.html", "join")])
