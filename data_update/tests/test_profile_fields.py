"""Regression fixtures distilled from directory, personal and Scholar page layouts."""

from collections import Counter
from unittest import TestCase
from unittest.mock import Mock

from cs30.directories import collect_school
from cs30.evidence import inspect_page
from cs30.faculty import blank, query_person
from cs30.net import Reply, soup, thumb, usable_photo
from cs30.scholar import address, citation_cell, profile_id, update

DAY = "2026-12-11"
SCHOOL = {"name": "Example University", "domain": "example.edu", "school_pattern": "Example University"}
PROFILE = "https://cs.example.edu/people/river"
HOME = "https://river.example.org/"
ROSTER = "https://cs.example.edu/faculty"
NAME = "River Doe"
UID = "example00001"


def inspect(body):
    return inspect_page(
        ("<html><title>River Doe | CS</title>" + body + "</html>").encode(), PROFILE, [NAME], SCHOOL
    )


class Profiles(TestCase):
    def test_prior_joining_news_does_not_hide_current_appointment(self):
        client = Mock()
        card = dict(name=NAME, title="Professor", section="Faculty", roster=ROSTER, profile=PROFILE)
        for when, current in ((2025, True), (2027, False)):
            body = (
                f"<title>{NAME}</title><p>I am a Professor at Example University.</p>"
                f"<p>I will be joining Example University in Fall {when}!</p>"
            )
            client.get.return_value = Reply(PROFILE, 200, body.encode())
            result = query_person(
                (
                    blank("ex", SCHOOL, NAME, DAY),
                    [card],
                    True,
                    SCHOOL,
                    {"seen": {}, "decisions": {}},
                    Counter(),
                    client,
                    DAY,
                    2026,
                )
            )
            self.assertEqual(bool(result[0]), current)

    def test_real_drupal_path_and_placeholders(self):
        url = "https://cs.example.edu/sites/default/files/styles/staff_photo/public/river.jpg"
        self.assertTrue(usable_photo(url))
        for path in ["default-profile.png", "default_images/user_icon.png", "logo.png", "placeholder.jpg"]:
            self.assertFalse(usable_photo(ROSTER + "/" + path))
        card = soup(
            b'<div><img src="/logo.png"><picture><source data-srcset="/placeholder.jpg 1x, /river.webp 2x"><img src="data:image/gif;base64,xxx"></picture></div>'
        )
        self.assertEqual(thumb(card, PROFILE), "https://cs.example.edu/river.webp")

    def test_school_homepage_chain_stale_url_and_repeat(self):
        class Pages:
            def get(self, url):
                body = {
                    PROFILE: f'<title>Doe, River | Directory</title><aside><a href="{HOME}">{HOME}</a></aside>',
                    HOME: f'<title>River A. Doe</title><aside><img class="profile-photo" data-src="face.jpg"><a href="{address(UID)}"><i class="ai-google-scholar"></i></a></aside><main><p>My research focuses on language agents for software testing.</p></main>',
                }.get(url)
                return Reply(url, 200, body.encode()) if body else Reply(url, 503, b"", "http_503")

        card = dict(
            name=NAME,
            title="Professor",
            roster=ROSTER,
            profile=PROFILE,
            home=HOME + "old",
            section="Faculty",
            topics=[],
        )

        def run(p, first=False):
            return query_person(
                (p, [card], first, SCHOOL, {"seen": {}, "decisions": {}}, Counter(), Pages(), DAY, 2026)
            )

        record, *_ = run(blank("ex", SCHOOL, NAME, DAY), True)
        self.assertEqual(record["personal_homepage"], HOME)
        self.assertEqual(record["portrait"], {"url": HOME + "face.jpg", "source": HOME})
        self.assertEqual(record["research_statements"][0]["source"], HOME)
        self.assertEqual(record["refresh"]["scholar_profiles"], {UID: HOME})
        again, events, *_ = run(record)
        self.assertEqual(again["research_statements"], record["research_statements"])
        self.assertEqual(events, [])

    def test_research_markup_boundaries(self):
        self.assertEqual(inspect("<p>Research interests: AI, databases.</p>").topics, ["AI, databases"])
        self.assertEqual(
            inspect(
                "<aside><h2>Research Areas</h2><ul><li>Computer vision</li></ul></aside><main>Biography</main>"
            ).topics,
            ["Computer vision"],
        )
        cases = [
            ("<strong>Research Areas:</strong> Artificial Intelligence", ["Artificial Intelligence"]),
            (
                "<span>Research Areas</span><span class='item'>Databases</span><span class='item'>Networks</span><h3>Office</h3>",
                ["Databases", "Networks"],
            ),
            (
                "<h4>Research Interests</h4><p></p><ul><li>Programming languages</li><li>Robotics</li></ul>",
                ["Programming languages", "Robotics"],
            ),
            ("<strong>Research Areas:</strong><div><a>AI</a>, <a>Graphics</a></div>", ["AI", "Graphics"]),
        ]
        for markup, expected in cases:
            with self.subTest(markup=markup):
                self.assertEqual(inspect("<main>" + markup + "</main>").topics, expected)
        self.assertFalse(inspect("<p>I am interested in interviewing prospective students.</p>").statements)

    def test_metadata_person_must_match(self):
        body = """<script type="application/ld+json">{"@graph":[
        {"@type":"Person","name":"Someone Else","image":"/wrong.jpg","knowsAbout":"Physics"},
        {"@type":"Person","name":"River Doe","image":{"url":"/right.jpg"},"knowsAbout":["Vision"],
        "sameAs":["https://scholar.google.com/citations?user=example00001"]}]}</script>"""
        page = inspect(body)
        self.assertEqual(page.portrait, "https://cs.example.edu/right.jpg")
        self.assertEqual(page.topics, ["Vision"])
        self.assertEqual(page.scholar_ids, [UID])
        unrelated = inspect_page(
            b"<title>Someone Else</title><h2>River Doe</h2><img alt='River Doe' src='/river.png'><h3>Research Areas</h3><p>Physics</p>",
            PROFILE,
            [NAME],
            SCHOOL,
        )
        self.assertFalse(unrelated.identity_confirmed)
        self.assertFalse(unrelated.topics or unrelated.portrait)

    def test_legacy_site_needs_name_position_and_school(self):
        body = (
            f"<title>Home</title><p>{NAME}</p><p>Associate Professor</p><p>Example University</p>"
            f"<p>Research Interests</p><p>Robotics, Systems</p><a href='{address(UID)}'>Scholar</a>"
            f"<a title='{address('example00002')}' href='{address('example00002')}'>Some Student</a>"
        ).encode()
        page = inspect_page(body, HOME, [NAME], SCHOOL)
        self.assertTrue(page.identity_confirmed)
        self.assertEqual(page.scholar_ids, [UID])
        self.assertEqual(page.topics, ["Robotics, Systems"])
        self.assertFalse(
            inspect_page(
                body.replace(b"Example University", b"Other University"), HOME, [NAME], SCHOOL
            ).identity_confirmed
        )

    def test_mit_catalog_augmentation_never_adds_people(self):
        specs = [dict(parser=k, source=u, url=u) for k, u in (("mit_catalog", ROSTER), ("mit_eecs", PROFILE))]
        client = Mock()
        client.get.side_effect = [
            Reply(
                ROSTER,
                200,
                b'<h2>Faculty</h2><div class="facitem"><p class="name">River T. Doe, PhD</p><p class="title">Professor</p></div>',
            ),
            Reply(
                PROFILE,
                200,
                b'<div class="people-entry"><h5><a href="/doe">River Doe</a></h5><div class="people-research"><a>Robotics</a></div></div><div class="people-entry"><h5><a href="/other">Someone Else</a></h5></div>',
            ),
        ]
        _, rows, _ = collect_school(("mit", {"sources": specs}), client)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["supplement"]["topics"], ["Robotics"])

    def test_scholar_links_and_metric_isolation(self):
        self.assertEqual(profile_id(address(UID) + "&view_op=list_works&sortby=pubdate"), UID)
        self.assertEqual(inspect(f'<a href="{address(UID)}">{UID}</a>').scholar_ids, [UID])
        self.assertIsNone(profile_id(address(UID) + "&view_op=view_citation&citation_for_view=other"))
        p = inspect(
            f'<a href="{address(UID)}"><span>3,071</span><span>Citations</span><span>19</span><span>h-index</span></a>'
        )
        self.assertEqual(p.citation_reports[0]["value"], 3071)
        for label in [
            "3,071+ citations",
            "h-index 100",
            "Since 2021: 50 citations",
            "paper: 55 citations",
            "1.5k citations",
        ]:
            self.assertEqual(inspect(f'<a href="{address(UID)}">{label}</a>').citation_reports, [])
        self.assertEqual(
            inspect(
                "<p>His work has over 12,000 citations according to Google Scholar.</p>"
            ).citation_reports[0]["kind"],
            "reported_lower_bound",
        )

    def test_localized_column_zero_and_name_conflicts(self):
        page = '<div id="gsc_prf_in">River A. Doe</div><table id="gsc_rsb_st"><tr><th></th><th>自 2020 年</th><th>全部</th></tr><tr><td>引用次数</td><td>9</td><td>0</td></tr></table>'.encode()
        self.assertEqual(citation_cell(page, [NAME])[0], 0)
        self.assertIsNone(citation_cell(page, ["River B. Doe"])[0])
        self.assertIsNone(citation_cell(page, ["Robin Doe"])[0])

    def test_conflicts_recent_totals_and_widget_fallback(self):
        reader = Mock()
        reader.fetch.return_value = (None, "scholar_access_limited")
        person = blank("ex", SCHOOL, NAME, DAY)
        person["refresh"] = {
            "citation_reports": [
                dict(kind="linked_scholar_total", id=UID, value=402, source=HOME, observed_at=DAY)
            ]
        }
        gs = person["google_scholar"]
        update(person, {UID: HOME}, reader, DAY, [], reference={"id": "example00002", "source": ROSTER})
        self.assertEqual(gs["check"]["status"], "conflicting_profile_ids")
        self.assertIsNone(gs["total_citations"])
        reader.fetch.assert_not_called()
        update(person, {UID: HOME}, reader, DAY, [])
        self.assertEqual(gs["total_citations"], 402)
        self.assertEqual(gs["measurement_evidence"]["source"], HOME)
        gs.update(total_citations=0, measurement_source="scholar_profile")
        reader.reset_mock()
        update(person, {UID: HOME}, reader, "2026-12-12", [])
        self.assertEqual((gs["total_citations"], gs["observed_at"]), (0, DAY))
        reader.fetch.assert_not_called()
