"""Cross-source, replay and attribution regressions from the second crawler audit."""

import gzip
import hashlib
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, Mock

from cs30.author_index import records_for
from cs30.cards import extract
from cs30.evidence import inspect_page
from cs30.faculty import blank, query_person, resolve_new_aliases
from cs30.net import Client, Reply, usable_photo, weburl
from cs30.profile_fields import ucsd_appointment
from cs30.scholar import address, update

DAY = "2026-12-21"
SCHOOL = {"name": "Example University", "domain": "example.edu", "school_pattern": "Example University"}
PAGE = "https://cs.example.edu/river"
ROSTER = "https://cs.example.edu/faculty"
NAME = "River Doe"
UID = "example00001"


def inspect(markup):
    return inspect_page(("<title>River Doe</title>" + markup).encode(), PAGE, [NAME], SCHOOL)


def job(person, card, first=True, html=None):
    client = Mock()
    client.get.return_value = Reply(
        PAGE, 200, ("<title>" + person["name"] + "</title>" + (html or "")).encode()
    )
    return (
        person,
        [dict(name=person["name"], title="Professor", roster=ROSTER, profile=PAGE, **card)],
        first,
        SCHOOL,
        {"decisions": {}, "seen": {}},
        Counter(),
        client,
        DAY,
        2026,
    )


class PageRegressions(TestCase):
    def test_reversed_heading_requires_school_link_and_affiliation(self):
        body = b"<title>Doe River</title><p>Assistant Professor at Example University</p>"
        url = "https://river.example.org/"
        self.assertTrue(inspect_page(body, url, [NAME], SCHOOL, institutional_link=True).identity_confirmed)
        self.assertFalse(inspect_page(body, url, [NAME], SCHOOL).identity_confirmed)
        self.assertFalse(
            inspect_page(
                body.replace(b"Example University", b"Other University"),
                url,
                [NAME],
                SCHOOL,
                institutional_link=True,
            ).identity_confirmed
        )

    def test_filename_in_profile_picture_must_be_scoped(self):
        picture = '<figure><picture><source srcset="river.webp 1x"><img src="river_new.jpg" alt="river_new.jpg"></picture></figure>'
        self.assertEqual(
            inspect('<div class="profile float-right">' + picture + "</div>").portrait,
            "https://cs.example.edu/river_new.jpg",
        )
        self.assertIsNone(inspect('<div class="team profile">' + picture + "</div>").portrait)
        self.assertIsNone(
            inspect(
                '<div class="profile">' + picture.replace("river_new", "someone_else") + "</div>"
            ).portrait
        )

    def test_foldout_heading_and_inline_bio(self):
        doc = inspect("""<details><summary><span><svg></svg>Research and Interests</span></summary>
        <div><ul><li>Databases</li><li>Robotics</li></ul></div></details>
        <h2>Research Summary</h2>I am the director of the <a href="https://example.edu">Robotics Lab</a> which investigates coordination in robot teams.""")
        self.assertEqual(doc.topics, ["Databases", "Robotics"])
        self.assertIn("robot teams", doc.statements[0])

    def test_keep_main_inside_unclosed_school_menu(self):
        doc = inspect(
            '<nav><a href="/unrelated">Website</a><li><main><a href="/home">Personal Site</a><p>My research focuses on robot navigation.</p></main>'
        )
        self.assertEqual(doc.home_links, ["https://cs.example.edu/home"])
        self.assertEqual(doc.statements, ["My research focuses on robot navigation."])

    def test_exclude_awards_and_navigation(self):
        self.assertFalse(
            inspect('<h2>Research areas</h2><a href="/publication/">All publications →</a>').topics
        )
        body = """<h2>Research Interests</h2><p>Teacher learning, language modelling, visual question answering<br>
        My work is supported by <a>Some Person</a> and <a>NSF Award</a>.</p>"""
        self.assertEqual(
            inspect(body).topics, ["Teacher learning, language modelling, visual question answering"]
        )
        self.assertFalse(
            inspect("<h2>Research Interests</h2><p>He was awarded an academic prize in 2025.</p>").topics
        )

    def test_nyu_contact_lines_do_not_become_topics(self):
        body = b"""<ul class="people-listing"><li><p class="name">River Doe</p><p class="title">Professor</p>
        <p>BA</p><p class="info">Email: demo at nyu.edu<br/>Office: WWH 412<br/>Computer Vision, Robotics</p></li></ul>"""
        self.assertEqual(extract("nyu0", ROSTER, body)[0][0]["topics"], ["Computer Vision", "Robotics"])
        self.assertEqual(
            extract(
                "nyu0",
                ROSTER,
                body.replace(b"Computer Vision, Robotics", b"Note: Currently on leave from 2025-2026"),
            )[0][0]["topics"],
            [],
        )

    def test_clean_known_placeholders_from_existing_records(self):
        for src in ("noprofilepic_66.png", "faculty-no-profile-pic_9_4.png"):
            self.assertFalse(usable_photo("https://example.edu/sites/default/files/" + src))
        p = query_person(job(blank("ex", SCHOOL, NAME, DAY), {}))[0]
        p["portrait"] = {"url": "https://example.edu/noprofilepic_66.png", "source": ROSTER}
        p["official_topics"] = [dict(value="All publications →", source=PAGE)]
        record, events, *_ = query_person(job(p, {}, False))
        self.assertIsNone(record["portrait"])
        self.assertFalse(record["official_topics"])
        self.assertIn("photo_changed", [e["type"] for e in events])
        self.assertFalse(query_person(job(record, {}, False))[1])

    def test_unrelated_retirement_cannot_remove_record(self):
        p = query_person(job(blank("ex", SCHOOL, NAME, DAY), {}))[0]
        task = job(p, {}, False)
        task[6].get.return_value = Reply(
            PAGE, 200, b"<title>JoRiver Doe</title><p>I left Example University.</p>"
        )
        self.assertIsNotNone(query_person(task)[0])

    def test_ucsd_appointment_needs_department_and_name(self):
        title = "Associate Professor, Computer Science and Engineering"

        def profile(name=NAME, rank=title, host="profiles.ucsd.edu"):
            return Reply(
                "https://" + host + "/river.doe",
                200,
                f'<title>{name} | UCSD Profiles</title><span itemprop="jobTitle">{rank}</span>'.encode(),
            )

        self.assertEqual(ucsd_appointment(profile(), [NAME]), title)
        for res in [
            profile(name="Another Doe"),
            profile(rank="Professor, Art History"),
            profile(rank="Emeritus " + title),
            profile(host="example.org"),
        ]:
            self.assertIsNone(ucsd_appointment(res, [NAME]))

    def test_aliases_need_shared_evidence_and_cannot_delete_established_ids(self):
        for contact, existing, merge in [
            ("same", False, True),
            ("different", False, False),
            ("same", True, False),
        ]:
            a, b = [blank("ex", SCHOOL, n, DAY) for n in [NAME, "River A. Doe"]]
            if existing:
                a = query_person(job(a, {}))[0]
            jobs = [job(a, {"_contact": "same"}, not existing), job(b, {"_contact": contact})]
            out = list(map(query_person, jobs))
            resolve_new_aliases(jobs, out)
            self.assertEqual(out[1][0] is None, merge)
            if merge:
                self.assertIn("River A. Doe", out[0][0]["also_listed_as"])

    def test_wrong_scholar_link_not_published(self):
        p = blank("ex", SCHOOL, NAME, DAY)
        reader = Mock()
        reader.fetch.return_value = (
            Reply(address(UID), 200, b'<div id="gsc_prf_in">Someone Else</div>'),
            "read",
        )
        update(p, {UID: PAGE}, reader, DAY, [])
        self.assertIsNone(p["google_scholar"]["url"])
        self.assertEqual(p["google_scholar"]["check"]["source"], address(UID))
        self.assertEqual(p["google_scholar"]["check"]["status"], "name_mismatch")


class AuthorIndex(TestCase):
    def find(self, entries, school="princeton", profiles=(), scholar=None):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "dump.gz"
            path.write_bytes(gzip.compress(("<dblp>" + entries + "</dblp>").encode()))
            p = blank(school, SCHOOL, NAME, DAY)
            p["refresh"] = dict(
                named_profile_pages=list(profiles),
                official_directory_seen=True,
                current_role_reconfirmed=True,
                source_attempts={u: dict(identity_confirmed=True, result="read") for u in profiles},
                scholar_profiles={scholar: PAGE} if scholar else {},
            )
            records = {school: {p["id"]: p}}
            hits = records_for(records, path, Path(folder), "rev")
            self.assertEqual(hits, records_for(records, path, Path(folder), "rev"))
            return hits.get(p["id"])

    def test_author_page_needs_independent_evidence(self):
        entry = '<www key="homepages/a/b"><author>River Doe</author><note type="affiliation">Princeton University, USA</note></www>'
        self.assertEqual(self.find(entry)["pid"], "a/b")
        self.assertIsNone(self.find(entry, school="duke"))
        self.assertIsNone(self.find(entry + entry.replace("a/b", "a/c")))
        self.assertIsNone(self.find(entry.replace("River Doe", "River Doe 0001")))
        self.assertIsNone(self.find(entry.replace("Princeton University", "Princeton University Press")))
        self.assertIsNone(self.find(entry.replace("homepages/", "other/")))

    def test_disambiguated_author_matches_personal_url_or_scholar(self):
        entry = f'<www key="homepages/a/b"><author>River Doe 0001</author><url>{PAGE}</url><url>{address(UID)}</url></www>'
        self.assertEqual(self.find(entry, profiles=[PAGE])["matched_profile"], PAGE)
        self.assertEqual(self.find(entry, scholar=UID)["matched_scholar_id"], UID)
        self.assertIsNone(self.find(entry, profiles=["https://cs.example.edu/other"]))
        self.assertIsNone(self.find(entry.replace(PAGE, ROSTER), profiles=[ROSTER]))
        self.assertIsNone(self.find(entry.replace("key=", 'publtype="disambiguation" key='), scholar=UID))


class CacheIntegrity(TestCase):
    def test_corrupt_blob_is_replaced_before_conditional_request(self):
        with TemporaryDirectory() as folder:
            client = Client(folder, "test", gap=0, max_age_seconds=3600)
            self.addCleanup(client.db.close)
            client.local.http = MagicMock()
            response = client.local.http.request.return_value.__enter__.return_value
            response.status_code = 200
            response.url = PAGE
            response.headers = {"ETag": "data"}
            body = b"<title>River Doe</title>"
            response.iter_content.return_value = [body]
            self.assertEqual(client.get(PAGE).body, body)
            blob = client.blob(hashlib.sha256(body).hexdigest())
            for broken in [b"not gzip", gzip.compress(b"wrong person"), gzip.compress(body)[:-3]]:
                blob.write_bytes(broken)
                self.assertIsNone(client.cached_ok(PAGE))
                self.assertEqual(client.get(PAGE).body, body)
                self.assertNotIn("If-None-Match", client.local.http.request.call_args.kwargs["headers"])
                self.assertEqual(client.cached_ok(PAGE).body, body)
            self.assertEqual(client.local.http.request.call_count, 4)
            self.assertIsNone(weburl("https://example.org:bad/"))
