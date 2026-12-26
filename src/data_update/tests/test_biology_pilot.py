"""Offline fixtures only. Network access is forbidden throughout these tests."""
import unittest
from unittest.mock import patch

from cs30.net import soup
from biology.__main__ import collect, coverage, verify
from biology.records import directory, enrich, profile_url
from biology.sources import SOURCES

DAY = "2026-01-01"
MIT = SOURCES["mit"]["directory"]
SU = SOURCES["stanford"]["directory"]


def html(s):
    return soup(s.encode())


def stanford_card(path):
    return f"""<div class="hb-card" data-link-url="{path}">
      <div class="views-field-title"><a href="{path}">A. Example</a></div>
      <div class="views-field-field-hs-person-interests">Forest ecology</div>
      <a href="/department-sub-groups/evolution">Evolution</a>
      <div class="views-field-custm-person-faculty-labs"><div class="field-content">https://lab.example.org/</div></div>
    </div>"""


MIT_CARD = """<h2 class="profiles-heading">Faculty</h2>
<div class="profile-item"><h3><a href="/profile/abc/">B. Example</a></h3>
<p class="profile-description">Plant diversity</p></div>
<h2 class="profiles-heading">Emeritus Faculty</h2>
<div class="profile-item"><h3><a href="/profile/de/">D. Example</a></h3></div>"""


class PilotTest(unittest.TestCase):
    def setUp(self):
        no_net = patch("requests.sessions.Session.request", side_effect=AssertionError("offline only"))
        no_net.start()
        self.addCleanup(no_net.stop)

    def test_profile_scope(self):
        for path in ("https://example.org/people/b", "/people/faculty/more", "http://biology.stanford.edu/people/a"):
            self.assertIsNone(profile_url("stanford", path))

    def test_duplicate_distinct_names(self):
        page = html("".join(stanford_card(p) for p in ["/people/a", "/people/b", "/people/a?x=1"]))
        rows, skipped = directory("stanford", "Stanford", DAY, page)
        self.assertEqual((len(rows), len(skipped)), (2, 1))
        self.assertNotEqual(rows[0]["id"], rows[1]["id"])
        self.assertEqual(rows[0]["subfields"], ["进化生物学"])
        self.assertEqual(coverage(rows)["lab_link"]["percent"], 100)
        self.assertEqual(rows[0]["group"]["links"]["lab"], "https://lab.example.org/")

    def test_stanford_cycle(self):
        route = "/people/faculty/recruiting-2027-2028-cycle"
        roster = stanford_card("/people/a") + f'<a href="{route}">Recruiting for 2027-2028</a>'
        pages = {
            SU: html(roster),
            "https://biology.stanford.edu" + route: html(
                '<main><h1>Recruiting for 2027-2028</h1>' + stanford_card("/people/a") + '</main>'),
            "https://biology.stanford.edu/people/a": html(
                '<main><h1>A. Example</h1><div class="field-hs-person-title">Associate Professor</div></main>'),
        }
        rows, _, report = collect("stanford", "Stanford", DAY, pages.__getitem__, 1)
        self.assertEqual(report["status"], "ok")
        notice = rows[0]["admissions"]["verified_notices"][0]
        self.assertEqual(notice["cycle"], "2027-2028")
        self.assertIsNone(notice["planned_min"])

    def test_mit_papers(self):
        rows, _ = directory("mit", "MIT", DAY, html(MIT_CARD))
        self.assertEqual(len(rows), 1)
        item = """<ol><li><a href="http://www.ncbi.nlm.nih.gov/pubmed/1234">Bird diversity.</a>
          Example, B. 2025. Example Journal 5, 1-5. <b>doi: <a href="https://doi.org/10.1234/abc">10.1234/abc</a></b></li></ol>"""
        page = html("""<h1 class="profile-name">B. Example</h1>
          <div class="profile-research-areas"><a title="Genetics"></a><a title="New category"></a></div>
          <p class="profile-title">Professor of Biology; Investigator Emeritus</p>
          <div class="profile-full-content"><h2>Education</h2><ul><li>PhD, Example</li></ul>
          <h2>Awards</h2><ul><li>Example Award</li></ul><p>No longer accepting graduate students</p></div>""" +
          "".join(f'<div class="publications"><h2>{k}</h2>{item}</div>' for k in ["Key", "Recent"]))
        row = rows[0]
        papers = enrich(row, page)
        verify(rows, papers)
        self.assertEqual(row["role_group"], "professorial_or_core")
        self.assertEqual(row["education"][0]["value"], "PhD, Example")
        self.assertEqual(row["awards"][0]["value"], "Example Award")
        self.assertEqual(row["subfields"], ["遗传学"])
        self.assertEqual(len(row["official_topics"]), 2)
        self.assertEqual(row["admissions"]["status"], "unknown")
        self.assertTrue(row["admissions"]["review"])
        self.assertEqual(len(papers), 1)
        self.assertEqual(papers[0]["sections"], ["Key", "Recent"])
        self.assertEqual((papers[0]["year"], papers[0]["venue"], papers[0]["doi"]),
                         (2025, "Example Journal", "10.1234/abc"))
        with self.assertRaises(ValueError):
            verify(rows, papers * 2)

    def test_wrong_name(self):
        rows, _ = directory("mit", "MIT", DAY, html(MIT_CARD))
        enrich(rows[0], html('<h1 class="profile-name">Different</h1><p class="profile-title">Professor</p>'))
        self.assertIsNone(rows[0]["title"])
        self.assertEqual(rows[0]["profile_status"], "identity_review")

    def test_unavailable(self):
        def offline(url):
            if url == SU:
                return html(stanford_card("/people/a") + stanford_card("/people/b"))
            raise ValueError("fixture unavailable")
        rows, _, report = collect("stanford", "Stanford", DAY, offline, 1)
        self.assertEqual(report["directory_unique"], 2)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["coverage"]["research_any"]["present"], 1)
        self.assertIsNone(rows[0]["publication_summary"]["listed_count"])
        self.assertEqual(rows[0]["admissions"]["status"], "unknown")

    def test_changed_layout(self):
        with self.assertRaises(ValueError):
            collect("mit", "MIT", DAY, lambda url: html("<h1>Maintenance</h1>"), 5)

class FacetTest(unittest.TestCase):
    def test_evidence(self):
        from biology.facets import annotate
        row = {"school_key": "mit", "group": {"links": {}}, "research_statements": [
            {"quote": "We study zebrafish embryonic development and stem cells using bioinformatics. "
                      "We also study diabetes.", "source": MIT}]}
        annotate(row)
        self.assertEqual(row["model_organisms"], ["斑马鱼"])
        self.assertIn("发育生物学", row["subfields"])
        self.assertIn("干细胞", row["biological_systems"])
        self.assertEqual(row["research_methods"], ["生物信息学"])
        self.assertEqual(row["disease_focus"], ["糖尿病"])
        self.assertIn("生物信息学", row["subfields"])
        self.assertEqual(len(row["facet_evidence"]), sum(len(row[k]) for k in
            ("model_organisms", "subfields", "research_methods", "biological_systems", "disease_focus")))
        self.assertIsNone(row["lab_url"])

    def test_no_inference(self):
        from biology.facets import annotate, program
        row = {"school_key": "stanford", "group": {"links": {"lab": "https://lab.example.org/"}},
               "official_topics": [{"value": "Cancer Biology"}],
               "research_statements": [{"quote": "We do not study mice. Cellularization.", "source": SU}]}
        annotate(row)
        self.assertEqual(row["lab_url"], row["group"]["links"]["lab"])
        self.assertEqual(row["facet_evidence"], [])
        self.assertIsNone(program("stanford", SU)["rotation_policy"]["count"])
        self.assertEqual(program("mit", MIT)["rotation_policy"]["count"], 3)


    def test_plain_summary(self):
        row = directory("mit", "MIT", DAY, html(MIT_CARD))[0][0]
        enrich(row, html("""<h1 class="profile-name">B. Example</h1><div class="profile-full-content">
          <h2>Research Summary</h2>We study developmental biology in zebrafish.

          No longer accepting students.
          <h2>Awards</h2>Mouse award</div>"""))
        self.assertIn("zebrafish", row["research_statements"][-1]["quote"])
        self.assertEqual(len(row["admissions"]["review"]), 1)
