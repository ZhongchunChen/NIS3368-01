import unittest
from datetime import datetime, timezone
from unittest.mock import Mock

from cs30.alumni import experiences, roster_entries, scoped_nav_links, tree
from cs30.enrichment import student_history
from cs30.group_stats import apply_stats, group_stats
from cs30.net import Reply
from cs30.scholar import ScholarReader, address, citation_cell, update

DAY = "2026-12-11"
LAB = "https://example-lab.example.org/"
PROFILE = "https://river.example.org/"
UID = "example00001"
NAME = "River Atlas"


def page(body):
    return tree(("<html><main>" + body + "</main></html>").encode())


class Alumni(unittest.TestCase):
    def test_alumni_scope_and_collaborator(self):
        doc = page(
            '<ul><li><strong>Graduated PhD students</strong><ul><li><a href="/river">River Atlas</a> (w/ <a href="/lee">Lee Coast</a>) → Example Labs</li><li>Winter Ferry (visiting PhD student)</li></ul></li><li><strong>Current students</strong><ul><li>Lake Hill</li></ul></li></ul>'
        )
        rows = roster_entries(doc, LAB, individual=True)
        self.assertEqual({(r["name"], r["degree"]) for r in rows}, {(NAME, "PhD")})
        self.assertIn("Example Labs", rows[0]["roster_quote"])
        self.assertEqual(rows[0]["linked_profile"], LAB + "river")

    def test_same_name_and_professional_sources(self):
        doc = page(
            "<h1>River Atlas</h1><h2>Education</h2><p>PhD in Computer Science, Example University (2024).</p><h2>Experience</h2><p>Research Scientist, Example Labs (2025).</p>"
        )
        self.assertIsNone(experiences(doc, "Coast Atlas", PROFILE))
        records = experiences(doc, NAME, PROFILE)
        self.assertEqual({x["kind"] for x in records}, {"education", "experience"})
        self.assertTrue(all(x["source"] == PROFILE for x in records))

    def test_navigation_respects_site_scope(self):
        nav = b'<html><nav><a href="/~faculty/students">Students</a><a href="/people">People</a></nav></html>'
        self.assertEqual(
            set(scoped_nav_links(nav, "https://cs.example.edu/~faculty/")),
            {"https://cs.example.edu/~faculty/students"},
        )
        self.assertFalse(scoped_nav_links(nav, "https://cs.example.edu/faculty/profiles/river"))

    def test_cannot_attach_unconfirmed_student_profile(self):
        client = Mock()
        client.get.return_value = Reply(
            PROFILE, 200, b"<html><h1>Coast Atlas</h1><p>I am a research scientist.</p></html>"
        )
        rec = {"name": NAME, "degree": None, "roster_quote": "River Atlas (Former student)"}
        out = student_history({"name": "Taylor Lake"}, rec, {PROFILE}, {}, client, DAY)
        self.assertEqual(out["attempts"][PROFILE], "student_identity_unconfirmed")
        self.assertFalse(out.get("experiences"))


class Aggregates(unittest.TestCase):
    def test_publish_zero_missing_denominator_and_conflict(self):
        doc = page(
            "<table><caption>Our lab demographics. Self-reported.</caption><tr><th>Year</th><th>Asian students</th><th>Total students</th><th>Distinct papers authored by Asian students</th><th>Total group papers</th></tr><tr><td>2026</td><td>0</td><td>8</td><td>0</td><td>9</td></tr></table>"
        )
        values = group_stats(doc, LAB, DAY)
        self.assertEqual(len(values), 2)
        data = {}
        apply_stats(data, values, DAY)
        self.assertEqual(data["asian_student_headcount"]["count"], 0)
        self.assertEqual(data["asian_student_papers_by_year"]["2026"]["count"], 0)
        self.assertEqual(data["asian_student_authorship_share"]["2026"], 0)
        self.assertIsNone(data["asian_student_papers_by_year"]["2025"])
        apply_stats(data, [{**values[0], "count": 1, "source": LAB + "other"}], DAY)
        self.assertEqual(data["asian_student_headcount"]["status"], "conflicting_sources")
        apply_stats(data, [], "2027-01-10")
        self.assertEqual(set(data["asian_student_papers_by_year"]), set(map(str, range(2023, 2028))))

    def test_broad_or_inferred_demographics_have_no_value(self):
        self.assertFalse(
            group_stats(
                page("<p>In 2026, 2 of 8 students self-identified as Asian at this university.</p>"), LAB, DAY
            )
        )
        self.assertFalse(
            group_stats(page("<p>Our lab has 4 students from Asian universities in 2026.</p>"), LAB, DAY)
        )


class Scholar(unittest.TestCase):
    def body(self, name=NAME):
        return f'<html><div id="gsc_prf_in">{name}</div><table id="gsc_rsb_st"><tr><th></th><th>All</th><th>Since 2021</th></tr><tr><td>h-index</td><td>11</td><td>7</td></tr><tr><td>Citations</td><td>1,240</td><td>900</td></tr></table></html>'.encode()

    def test_parse_and_unicode_identity(self):
        self.assertEqual(citation_cell(self.body(), [NAME]), (1240, "verified", NAME))
        self.assertEqual(citation_cell(self.body("林风"), ["王云"])[1], "name_mismatch")
        self.assertEqual(citation_cell(self.body("林风"), ["林风"])[0], 1240)
        self.assertIsNone(citation_cell(self.body().replace(b">All<", b">Since 2019<"), [NAME])[0])

    def test_reference_is_saved_only_after_the_scholar_name_matches(self):
        p = {"id": "1", "school_key": "s", "name": NAME, "google_scholar": {}}
        reader = Mock()
        reference = {"id": UID, "source": "https://csrankings.org/"}
        reader.fetch.return_value = (Reply(address(UID), 200, self.body("Someone Else")), "read")
        update(p, {}, reader, DAY, [], reference=reference)
        self.assertEqual(p["google_scholar"]["check"]["status"], "name_mismatch")
        self.assertNotIn("url", p["google_scholar"])
        reader.fetch.return_value = (Reply(address(UID), 200, self.body()), "read")
        update(p, {}, reader, DAY, [], reference=reference)
        self.assertEqual(p["google_scholar"]["total_citations"], 1240)
        self.assertEqual(p["google_scholar"]["identity_source"], reference["source"])

    def test_limited_previous_observation_and_time(self):
        gs = {"url": address(UID), "total_citations": 7, "observed_at": "2024-01-15"}
        p = {"id": "1", "school_key": "s", "name": NAME, "google_scholar": gs}
        reader = Mock()
        reader.fetch.return_value = (None, "scholar_access_limited")
        update(p, {}, reader, DAY, [])
        self.assertEqual((gs["total_citations"], gs["observed_at"]), (7, "2024-01-15"))
        t = datetime(2026, 12, 10, 23, 30, tzinfo=timezone.utc).timestamp()
        reader.fetch.return_value = (Reply(address(UID), 200, self.body(), checked_at=t), "read")
        update(p, {}, reader, DAY, [])
        self.assertEqual((gs["total_citations"], gs["observed_at"]), (1240, "2026-12-10"))
        self.assertTrue(gs["check"]["response_checked_at_utc"].startswith("2026-12-10"))

    def test_challenge_stops_further_requests(self):
        class Gate:
            calls = 0

            def get(self, url):
                self.calls += 1
                return Reply("https://scholar.google.com/sorry/", 200, b"captcha")

        client = Gate()
        reader = ScholarReader(client)
        self.assertEqual(reader.fetch(UID), (None, "scholar_access_limited"))
        self.assertEqual(reader.fetch("example00002"), (None, "scholar_access_limited"))
        self.assertEqual(client.calls, 1)


class RosterEvidence(unittest.TestCase):
    def test_paper_authors_on_leave_and_nonstudent_labels(self):
        doc = page(
            '<b>Graduated students</b><ul><li><a href="/a">River Atlas</a>, PhD 2022</li><li>Lee Coast (PhD) → On leave</li></ul><b>Complete Publications</b><ul><li>Lake Ferry, Robin North: Paper about geometry</li></ul>'
        )
        rows = roster_entries(doc, LAB)
        self.assertEqual({r["name"] for r in rows}, {NAME})

    def test_legacy_member_column_and_nested_job(self):
        from cs30.alumni import legacy

        self.assertEqual(
            legacy(
                {
                    "members_listed": [
                        {"listed_role": "Graduated doctoral students", "name": "Example Careers", "source": LAB}
                    ]
                }
            ),
            [],
        )
        doc = page(
            '<h2>Alumni</h2><ul><li><a href="/river">River Atlas</a><ul><li>Teaching Fellow, Example University</li></ul></li></ul>'
        )
        self.assertEqual({r["name"] for r in roster_entries(doc, LAB)}, {NAME})

    def test_table_subject_cell_and_section(self):
        doc = page(
            "<h2>Graduated PhD students</h2><table><tr><th>Name</th><th>Destination</th></tr><tr><td><strong>River Atlas</strong></td><td>Assistant Professor at Example University</td></tr></table>"
        )
        out = roster_entries(doc, LAB)
        self.assertEqual(
            [(r["name"], r["degree"], r["section"]) for r in out], [(NAME, "PhD", "Graduated PhD students")]
        )

    def test_same_profile_aliases_require_corroboration(self):
        from cs30.alumni import group_by_identity

        records = [
            dict(name=n, linked_profile=u)
            for n, u in ((NAME, PROFILE), ("River J. Atlas", PROFILE), ("Robin Row", PROFILE + "other"))
        ]
        grouped = group_by_identity(records)
        self.assertEqual(sorted(map(len, grouped.values())), [1, 2])

    def test_past_membership_is_not_evidence_of_leadership(self):
        from cs30.alumni import declares_lab, leader_evidence

        doc = page(
            '<h2>Alumni</h2><h3>River Atlas</h3><p>As a PhD student I worked in the <a href="/lab">Example Lab</a>.</p>'
        )
        self.assertIsNone(leader_evidence(doc, [NAME]))
        self.assertIsNone(declares_lab(doc, LAB, LAB + "lab"))
        doc = page("<h2>Principal Investigator</h2><div><h2>River Atlas</h2></div>")
        self.assertIn(NAME, leader_evidence(doc, [NAME]))
