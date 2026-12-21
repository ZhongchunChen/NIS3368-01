"""Test edition grouping, publisher bylines and citation ownership without network."""

import unittest

from cs30 import attribution, crossref
from cs30.editions import canonicalize, families
from cs30.publications import oa_work, unify

TITLE = "Robust modeling for autonomous aerial vehicles in changing winds"
DAY = "2026-12-21"


def article(
    doi,
    year=2024,
    byline=("Jo Kim", "River Doe", "Dana Ames"),
    title=TITLE,
    kind="published",
):
    url = "https://doi.org/" + doi
    return dict(
        title=title,
        year=year,
        kind=kind,
        doi=doi,
        url=url,
        byline=list(byline),
        venue="Test Journal",
        proof=dict(
            source="crossref",
            url=url,
            author="Jo Kim",
            authorship="deposited_byline_and_institution",
        ),
    )


def person():
    return dict(
        name="Jo Kim",
        id="owner",
        school_key="cmu",
        school="Carnegie Mellon University",
        refresh={},
        google_scholar={},
        citation_metrics={},
    )


class Editions(unittest.TestCase):
    def test_publication_list_needs_both_title_and_identifier(self):
        from cs30.first_party import confirmed_title_links
        from lxml import html

        page = html.fromstring(
            '<div><p>R. Ronald Fox, Gail Smith. Distributed systems for scientific data. 2025. <a href="https://arxiv.org/abs/2504.20000">paper</a></p></div>'
        )
        record = dict(name="Rona Fox")

        def entries(wid, title):
            return list(
                confirmed_title_links(
                    record,
                    page,
                    "https://example.edu/publications",
                    "2026-12-21",
                    {wid: (title, "https://example.edu/")},
                )
            )

        self.assertEqual(
            len(entries("2504.20000", "Distributed systems for scientific data")), 1
        )
        self.assertFalse(
            entries("2504.20001", "Distributed systems for scientific data")
        )
        self.assertFalse(entries("2504.20000", "Different approaches to data science"))

    def test_alias_needs_same_site_and_stable_id(self):
        from cs30.registry_works import register_aliases

        p = person()
        p["refresh"]["bibliographic_name"] = dict(
            name="Jo Kim",
            homepage="https://university.example/~jo",
            scholar="123456789012",
        )
        alias = dict(
            name="Joseph Kim 0002",
            homepage="http://university.example/~jo/",
            scholarid="123456789012",
        )
        self.assertIn(alias["name"], register_aliases(p, [alias]))
        self.assertNotIn(
            alias["name"], register_aliases(p, [dict(alias, scholarid="999999999999")])
        )
        self.assertNotIn(
            alias["name"],
            register_aliases(
                p, [dict(alias, homepage="https://university.example/~another")]
            ),
        )
        self.assertNotIn(
            "Joseph Lee", register_aliases(p, [dict(alias, name="Joseph Lee")])
        )

    def test_disputed_registry_never_supplies_a_total(self):
        p = person()
        p["refresh"]["secondary_dblp_identity"] = dict(identifier_conflict=True)
        p["citation_metrics"]["openalex"] = dict(
            author_id="A123",
            status="verified",
            total_citations=52,
            evidence={"method": "orcid"},
        )
        attribution.assess({"p": p}, {}, {}, [])
        self.assertEqual(
            p["citation_metrics"]["openalex"]["status"], "unresolved_registry_owner"
        )
        self.assertIsNone(p["citation_metrics"]["openalex"]["total_citations"])

    def test_contact_policy_requires_a_message_object(self):
        from cs30.first_party import guidance

        self.assertIsNone(
            guidance(
                "I work with students because we can't answer research questions without experiments."
            )
        )
        self.assertEqual(
            guidance("I cannot answer individual emails about graduate students."),
            "contact_restriction",
        )
        self.assertEqual(
            guidance("Prospective students shouldn't apply to our program.", True),
            "application_restriction",
        )

    def test_duplicated_google_sites_notice(self):
        from cs30.first_party import unique_notices

        notice = dict(
            source="https://sites.google.com/view/faculty",
            degree="PhD",
            year=2027,
            status="looking",
            note="We are recruiting",
        )
        copy = dict(notice, source=notice["source"] + "?pli=1")
        self.assertEqual(unique_notices([notice, copy]), [notice])
        self.assertEqual(
            len(unique_notices([notice, dict(copy, status="not_recruiting")])), 2
        )

    def test_distinct_doi_requires_author_overlap(self):
        a = article("10.1234/01")
        b = article("10.1234/02", 2025)
        rs = {"owner": person()}
        ledger, stats = unify({"cmu": rs}, {}, [{"owner": [a, b]}])
        self.assertEqual(stats["distinct_works"], 1)
        self.assertEqual(len(ledger["cmu"][0]["versions"]), 2)
        self.assertEqual(ledger["cmu"][0]["merge_reasons"], ["published_editions"])
        b["byline"] = ["Jo Kim", "Chris Frank"]
        self.assertEqual(len(set(families([("owner", a), ("owner", b)])[0])), 2)
        self.assertEqual(
            len(set(families([("owner", a), ("other", article("10.1234/02"))])[0])), 2
        )

    def test_separate_formal_identifiers_without_author_evidence(self):
        a, b = article("10.1234/a", byline=()), article("10.1234/b", byline=())
        self.assertEqual(len(set(families([("p", a), ("p", b)])[0])), 2)

    def test_never_merge_different_namesakes_through_preprint(self):
        a, b = article("10.1234/a"), article("10.1234/b", byline=("Jo Kim", "Dale Fox"))
        pre = article("10.48550/arxiv.2302.13573", kind="preprint", byline=())
        gr, *_ = families([("p", a), ("p", pre), ("p", b)])
        self.assertNotEqual(gr[0], gr[2])

    def test_reject_conflicting_bridge_before_binding_keys(self):
        a, b = (
            article("10.1234/a"),
            article(
                "10.48550/arxiv.2301.12345",
                title="Unrelated paper about climate models",
                kind="preprint",
            ),
        )
        bad = dict(
            a,
            proof=dict(
                source="semantic_scholar",
                url="https://www.semanticscholar.org/paper/x",
                arxiv="2301.12345",
            ),
        )
        gr, skip, stats, _ = families([("p", a), ("p", b), ("p", bad)])
        self.assertNotEqual(gr[0], gr[1])
        self.assertEqual(skip, {2})

    def test_version_suffix_and_article_number(self):
        a = article("10.1234/official", 2026)
        w = article(
            "10.48550/arxiv.2201.13456",
            2022,
            kind="preprint",
            title=TITLE + " (Preprint)",
        )
        output, stats = unify({"cmu": {"owner": person()}}, {}, [{"owner": [w, a]}])
        self.assertEqual(stats["associations"], 1)
        self.assertEqual(output["cmu"][0]["url"], a["url"])
        self.assertEqual(
            canonicalize(article("10.1145/test", title=TITLE + " MHCI024"))["title"],
            TITLE,
        )
        self.assertEqual(
            canonicalize(article("10.1234/test", title=TITLE + " MHCI024"))["title"],
            TITLE + " MHCI024",
        )

    def test_location_distinguishes_publication_from_its_link(self):
        a = dict(
            id="https://openalex.org/W34",
            publication_year=2024,
            publication_date="2024-05-11",
            title=TITLE,
            type="article",
            doi="https://doi.org/10.48550/arxiv.2301.55992",
            primary_location={
                "source": {"type": "conference", "display_name": "Example Proceedings"}
            },
            locations=[
                dict(
                    version="publishedVersion",
                    source={"type": "conference"},
                    landing_page_url="https://publisher.example/official",
                )
            ],
            authorships=[
                {
                    "author": {
                        "id": "https://openalex.org/A1",
                        "display_name": "Jo Kim",
                    },
                    "raw_author_name": "Jo Kim",
                }
            ],
        )
        w = oa_work(a, "A1", person(), 2022, 2026, DAY)
        self.assertEqual(w["url"], "https://publisher.example/official")
        self.assertIn("arxiv", w["proof"]["alternate_url"])

    def test_crossref_per_author_affiliation(self):
        own = dict(given="Jo", family="Kim", affiliation=[])
        campus = [
            {"name": "Department of CS, Carnegie Mellon University, Pittsburgh PA, USA"}
        ]
        item = {
            "DOI": "10.1234/test",
            "type": "proceedings-article",
            "title": [TITLE],
            "published": {"date-parts": [[2025]]},
            "author": [own, dict(given="Ken", family="Xu", affiliation=campus)],
            "container-title": ["Conference"],
        }
        self.assertIsNone(crossref.work(person(), item, DAY, set()))
        own["affiliation"] = campus
        r = crossref.work(person(), item, DAY, set())
        self.assertEqual(r["proof"]["source"], "crossref")
        own["given"] = "Jane"
        self.assertIsNone(crossref.work(person(), item, DAY, set()))

    def test_campus_disambiguation(self):
        self.assertFalse(
            crossref.matches_school("michigan", "University of Michigan-Dearborn")
        )
        self.assertFalse(
            crossref.matches_school("penn", "Indiana University of Pennsylvania")
        )
        self.assertFalse(
            crossref.matches_school("ne", "Northeastern University, Shenyang, China")
        )
        self.assertTrue(
            crossref.matches_school(
                "illinois", "University of Illinois at Urbana-Champaign, USA"
            )
        )

    def test_author_bibliography_disagrees(self):
        p = person()
        p["citation_metrics"]["openalex"] = dict(
            author_id="A1",
            status="verified",
            total_citations=1077,
            evidence={"method": "name_and_affiliation"},
        )
        db = [
            dict(article("10.1234/p" + str(k), title=TITLE + str(k)), faculty_id="p")
            for k in range(6)
        ]
        pubs = [
            dict(
                article(
                    "10.1234/a" + str(k),
                    title="Incompatible work on a different topic " + str(k),
                ),
                proof={"author_id": "A1"},
            )
            for k in range(5)
        ]
        attribution.assess({"p": p}, {"p": pubs}, {"cmu": db}, [], complete=False)
        self.assertEqual(p["citation_metrics"]["openalex"]["total_citations"], 1077)
        attribution.assess({"p": p}, {"p": pubs}, {"cmu": db}, [])
        self.assertIsNone(p["citation_metrics"]["openalex"]["total_citations"])
        self.assertEqual(p["citation_review"][0]["reason"], "disjoint_bibliographies")

    def test_shared_scholar_holds_both_totals(self):
        rs = {"p": person(), "q": person()}
        for p in rs.values():
            p["google_scholar"] = dict(
                url="https://scholar.google.com/citations?user=AAAA-BBBCCC1",
                total_citations=14,
                check={"status": "verified"},
            )
        attribution.assess(rs, {}, {}, [])
        self.assertTrue(
            all(v["google_scholar"]["total_citations"] is None for v in rs.values())
        )
