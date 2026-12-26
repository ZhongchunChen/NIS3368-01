import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cs30 import discipline, ee_labs, ee_sources
from cs30.engine import CODE
from cs30.evidence import inspect_page, own_domain
from cs30.micro_export import overlap, publish
from cs30.microelectronics import decide, fragments, hits, lab_topics, review_role
from cs30.net import Reply, soup

URL = "https://ece.example.edu/directory"
SCHOOL = {
    "name": "Example",
    "domain": "example.edu",
    "school_pattern": "Example",
    "short": "EX",
}


def paper(title, kind="published", id="one"):
    return {
        "title": title,
        "work_id": id,
        "kind": kind,
        "year": 2026,
        "url": URL,
        "venue": "Test",
        "faculty_id": "a",
    }


def direct(t):
    return {
        "terms": hits(t),
        "excerpt": t,
        "source": URL,
        "related": [],
        "kind": "profile",
    }


class Microelectronics(unittest.TestCase):
    def test_noise_and_history(self):
        for line in [
            "Computer architecture",
            "Deep learning",
            "Optical networks",
            "Power electronics",
            "Microelectronics and Nanotechnology",
            "Embedded systems",
            "Water and electronic devices",
            "IEEE Fellow for advances in VLSI",
            "A quantum circuit design toolkit",
            "Prior to joining Example, she worked as an RFIC designer in industry.",
            "Improving power systems for semiconductor manufacturing facilities",
        ]:
            self.assertFalse(hits(line), line)

    def test_topic_boundaries(self):
        for code, line in {
            "analog": "RF integrated circuits",
            "digital": "VLSI",
            "devices": "GaN transistors",
            "process": "3D integration",
            "eda": "electronic design automation",
            "memory": "compute-in-memory",
            "photonics": "integrated photonics",
            "mems": "MEMS resonators",
            "power": "power semiconductor",
            "ic": "integrated circuits",
        }.items():
            self.assertIn(code, hits(line))

    def test_independent_paper_support(self):
        a = paper("A low-leakage SRAM cell")
        b = paper("SRAM arrays for inference", id="two")
        for group in [
            [a],
            [a, dict(a, work_id="dup")],
            [a, paper("RF integrated circuits")],
            [dict(a, kind="preprint"), dict(b, kind="preprint")],
        ]:
            self.assertEqual(decide([], group)["tier"], "review")
        self.assertEqual(decide([], [a, b])["tier"], "papers")
        self.assertEqual(decide([direct("SRAM")], [a, b])["tier"], "both")
        self.assertEqual(decide([direct("VLSI")], [a, b])["tier"], "direct")
        self.assertEqual(decide([direct("VLSI")], [])["tier"], "label")
        self.assertEqual(
            decide(
                [direct("Our research focuses on VLSI design for neural processing.")],
                [],
            )["tier"],
            "direct",
        )
        self.assertEqual(decide([], [])["tier"], "outside")

    def test_scoped_table(self):
        html = b"<main><table><tr><td><strong>Research and Teaching Interests:</strong><br/>Mixed-signal integrated circuit design</td></tr><tr><td>MEMS</td></tr></table><nav>VLSI</nav></main>"
        lines = list(fragments("ucla", soup(html)))
        self.assertEqual(lines, ["Mixed-signal integrated circuit design"])
        self.assertIn("analog", hits(lines[0]))

    def test_related_news_does_not_retire_faculty(self):
        def body(cls):
            return f'<html><title>Ada Jones</title><main><h1>Ada Jones</h1><section class="{cls}"><p>Professor Emeritus Alex Smith honored</p></section></main></html>'.encode()

        self.assertFalse(
            inspect_page(body("related-news"), URL, ["Ada Jones"], SCHOOL).end
        )
        self.assertTrue(inspect_page(body("role"), URL, ["Ada Jones"], SCHOOL).end)

    def test_domain(self):
        school = dict(SCHOOL, additional_domains=["uw.edu"])
        self.assertTrue(own_domain("https://ece.uw.edu/", school))
        self.assertFalse(own_domain("https://fakeuw.edu/", school))
        self.assertFalse(own_domain("https://ece.uw.edu/", SCHOOL))

    def test_profile_rank(self):
        r = Reply(
            URL,
            200,
            b'<main><h1 class="seas-people-profile-name">Ada Jones</h1><p class="seas-people-profile-title">Professor</p></main>',
        )
        self.assertEqual(
            ee_sources.profile_title("ucla", r, "Ada Jones", "p", SCHOOL), "Professor"
        )
        self.assertFalse(ee_sources.profile_title("ucla", r, "Mary Jones", "p", SCHOOL))

    def test_multiple_areas_one_appointment(self):
        spec = {
            "urls": [URL, URL + "/two"],
            "area_directory": True,
            "card": "article",
            "name": "a",
            "title": "span",
        }

        class Fake:
            def get(self, u):
                return Reply(
                    u,
                    200,
                    b'<main><h1>Integrated Circuits</h1><article><a href="/ada">Ada Jones</a><span>Professor</span></article></main>',
                )

        cards, pages = ee_sources.directory("ex", SCHOOL, spec, Fake())
        self.assertEqual(len(cards), 1)
        self.assertEqual(len(cards[0]["fields"]), 2)
        self.assertEqual(len(pages), 2)

    def test_lab_link_is_separate(self):
        class Fake:
            def get(self, u):
                return Reply(
                    u, 200, b"<title>Jones Lab</title><h1>Nanoelectronics Lab</h1>"
                )

        p = {"name": "Ada Jones", "personal_homepage": URL}
        ee_labs.check(p, [(URL, URL + "/profile", "website")], Fake())
        self.assertIsNone(p["personal_homepage"])
        self.assertEqual(p["laboratory_links"][0]["source"], URL + "/profile")
        decisions = {"a": decide([dict(direct("Circuits"), related=["broad"])], [])}
        lab_topics({"people": {"ex": {"a": p}}}, {"ex": []}, decisions)
        self.assertEqual(decisions["a"]["tags"], ["devices"])

    def test_ambiguous_title_review(self):
        def role(title):
            return review_role(
                {"title": {"value": title}}, decide([direct("VLSI")], [])
            )["tier"]

        self.assertEqual(role("Endowed Chair Emeritus Professor"), "review")
        self.assertEqual(role("President Emeritus, Professor of EE"), "label")

    def test_clashing_identity(self):
        p = {"name": "Ada Jones", "school_key": "ex", "dblp": {"pid": "abc"}}
        index = {"ex": ({("dblp", "abc"): {"a"}}, [("b", "Ada Jones", "adajones")], 2)}
        self.assertEqual(overlap(p, index), ("ambiguous", ["a", "b"]))
        self.assertEqual(overlap(p, {}), ("none", []))

    def test_no_overwrite_or_cs_seed(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(discipline, "scan", side_effect=AssertionError),
            self.assertRaises(FileExistsError),
        ):
            discipline.run({}, Path(tmp), CODE / "microelectronics_sources.json")

    def test_offline_export(self):
        p = {
            "id": "a",
            "name": "Ada Jones",
            "school_key": "ex",
            "title": {"value": "Professor"},
            "refresh": {},
            "current_appointment": {"source": URL},
            "official_profile": URL,
            "personal_homepage": None,
            "role_group": "professorial_or_core",
        }
        st = {"people": {"ex": {"a": p}}, "rosters": {"ex": [{}]}, "pages": {"ex": []}}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            challenge = "VLSI </script><script>alert(1)</script>"
            publish(
                out,
                st,
                {"ex": []},
                {"day": "2026-01-01", "profiles_only": True},
                {"a": decide([direct(challenge)], [])},
                {"ex": SCHOOL},
                {"ex": {}},
            )
            info = json.loads((out / "覆盖率.json").read_bytes())
            self.assertEqual(info["count"], 1)
            self.assertEqual(info["fields"]["openalex"], 0)
            self.assertNotIn(challenge, (out / "微电子导师检索.html").read_text())
            self.assertTrue((out / "publications.jsonl").is_file())


class DepartmentChecks(unittest.TestCase):
    def test_campus_nickname_is_not_author_proof(self):
        from cs30.micro_merge import formal_byline

        p = {"name": "YuFeng (Kevin) Chen"}
        self.assertFalse(formal_byline(p, "Kevin C. Chen"))
        self.assertFalse(formal_byline(p, "Kevin Hong Chen"))
        self.assertTrue(formal_byline(p, "Yufeng Chen"))

    def test_course_does_not_establish_research(self):
        self.assertFalse(hits("My classes focus on SoC FPGAs and VLSI."))
        self.assertIn("digital", hits("We develop SoC FPGAs and VLSI."))

    def test_lab_scope(self):
        from cs30.alumni import tree
        from cs30.lab_pages import follow

        html = b'<a href="publications">Publications</a><a href="/people">Our team</a><a href="https://third.example.com/">Publications</a><a href="/news">2024 news</a>'
        self.assertEqual(
            follow(tree(html), "https://lab.example.org/", {"name": "Ada Jones"}),
            [
                ("publications", "https://lab.example.org/publications"),
                ("people", "https://lab.example.org/people"),
            ],
        )

    def test_alma_mater_is_not_a_current_lab(self):
        from cs30.lab_pages import filter_history

        class Fake:
            def cached_ok(self, u):
                return Reply(
                    u,
                    200,
                    b'<p>I defended my PhD thesis and worked in the <a href="/old">UCLA Vision Lab</a>.</p>',
                )

        p = {
            "name": "Ada Jones",
            "laboratory_links": [
                {
                    "source": URL,
                    "url": "https://ece.example.edu/old",
                    "title": "UCLA Vision Lab",
                }
            ],
        }
        self.assertEqual(len(filter_history({"ex": {"p": p}}, Fake())), 1)
        self.assertFalse(p["laboratory_links"])

    def test_columbia_bulletin(self):
        from cs30.ee_collections import entries

        r = Reply(
            URL,
            200,
            b'<div id="facultytextcontainer"><h2>Professors</h2><p>Ada Jones<br>Pat Smith, Professor Emeritus</p><h2>Staff</h2><p>Chris Lee</p></div>',
        )
        result = list(entries({"unit": "EE", "kind": "bulletin"}, r))
        self.assertEqual(
            [(e["name"], e["title"]) for e in result], [("Ada Jones", "Professor")]
        )
        self.assertIsNone(result[0]["profile"])

    def test_citation_sources_not_summed(self):
        from cs30.micro_export import readings

        p = {
            "citation_metrics": {
                "openalex": {"status": "verified", "total_citations": 0, "url": URL},
                "semantic_scholar": {
                    "status": "ambiguous",
                    "total_citations": 512,
                    "url": URL,
                },
            },
            "google_scholar": {
                "url": URL,
                "identity_source": URL,
                "total_citations": 17,
                "measurement_source": "scholar_profile",
            },
        }
        self.assertEqual([x["value"] for x in readings(p).values()], [0, 17])

    def test_live_configuration(self):
        specs, schools = discipline.sources(CODE / "microelectronics_sources.json")
        self.assertEqual(len(schools), 30)
        units = [e["unit"] for v in specs.values() for e in v.get("programs", [])]
        for unit in (
            "Materials Science",
            "Applied Physics",
            "Microelectronics Research Center",
        ):
            self.assertIn(unit, units)

    def test_isolated_profiles_export(self):
        from cs30.net import Client

        def get(self, u, *args, **kwargs):
            return (
                Reply(
                    u,
                    200,
                    b'<article><h2><a href="/jones">Ada Jones</a></h2><p>Professor</p><em>Integrated circuits</em></article>',
                )
                if u.endswith("faculty")
                else Reply(u, 404, b"", "http_404")
            )

        with tempfile.TemporaryDirectory() as tmp, patch.object(Client, "get", get):
            config = Path(tmp) / "sources.json"
            config.write_text(
                json.dumps(
                    {
                        "cmu": {
                            "urls": [],
                            "programs": [
                                {
                                    "unit": "ECE",
                                    "url": "https://ece.cmu.edu/faculty",
                                    "card": "article",
                                    "name": "h2 a",
                                    "title": "p",
                                    "topics": "em",
                                }
                            ],
                        }
                    }
                )
            )
            cfg = {
                "workers": 2,
                "timezone": "Asia/Shanghai",
                "http_timeout_seconds": 5,
                "per_host_interval_seconds": 0.5,
            }
            result = discipline.run(cfg, Path(tmp) / "new", config, profiles_only=True)
            self.assertEqual(result["selected"], 1)
            self.assertTrue(
                (Path(result["directory"]) / "分校压缩包/cmu.zip").is_file()
            )

    def test_public_locators(self):
        from cs30.micro_export import public_locators

        work = {
            "doi": "10.1234/abc",
            "versions": [
                {"url": "https://journal.example.edu/paper.pdf?token=short-lived"}
            ],
        }
        public_locators(work)
        self.assertEqual(work["versions"][0]["url"], "https://doi.org/10.1234/abc")

    def test_client_retries_ssl_error_and_resets_session(self):
        import requests
        from cs30.net import Client

        sessions = []

        class FakeResponse:
            status_code = 200
            url = URL
            headers = {"Content-Type": "text/html"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def iter_content(self, _size):
                yield b"<main><h1>Faculty</h1></main>"

        class FakeSession:
            def __init__(self):
                self.closed = False
                sessions.append(self)

            def close(self):
                self.closed = True

            def request(self, *args, **kwargs):
                if len(sessions) < 3:
                    raise requests.exceptions.SSLError("tls handshake dropped")
                return FakeResponse()

        with tempfile.TemporaryDirectory() as tmp, patch.object(
            requests, "Session", FakeSession
        ):
            client = Client(Path(tmp) / "web", "run-ssl", timeout=5, gap=0)
            client.retry_delays = (0, 0, 0)
            try:
                reply = client.get(URL, retry=True)
                self.assertTrue(reply.ok)
                self.assertEqual(reply.status, 200)
                self.assertEqual(len(sessions), 3)
                self.assertTrue(sessions[0].closed)
                self.assertTrue(sessions[1].closed)
                self.assertFalse(sessions[2].closed)
            finally:
                client.db.close()

    def test_scan_recovers_missing_school_and_fails_fast(self):
        from cs30.net import Client

        html = b'<main><article><a href="/ada">Ada Jones</a><span>Professor</span></article></main>'
        specs = {
            "mit": {"urls": ["https://ee.mit.edu/faculty"], "card": "article", "name": "a", "title": "span"},
            "purdue": {"urls": ["https://ee.purdue.edu/faculty"], "card": "article", "name": "a", "title": "span"},
        }
        schools = {
            "mit": {"name": "MIT", "domain": "mit.edu", "school_pattern": "MIT", "short": "MIT"},
            "purdue": {"name": "Purdue", "domain": "purdue.edu", "school_pattern": "Purdue", "short": "Purdue"},
        }
        calls = {"purdue": 0}

        def fake_request(self, key, url, form, force=False):
            if "purdue.edu" in url:
                calls["purdue"] += 1
                # Fail all attempts in the first pass (1 initial + 1 retry), succeed on recovery pass.
                if calls["purdue"] <= 2:
                    self.db.execute(
                        "insert or replace into pages (key,target,etag,modified,digest,run,code,error,checked_at) values (?,?,?,?,?,?,?,?,?)",
                        (key, url, "", "", "", self.run, 0, "SSLError", 0),
                    )
                    self.db.commit()
                    return Reply(url, 0, b"", "SSLError")
            return Reply(url, 200, html)

        with tempfile.TemporaryDirectory() as tmp:
            client = Client(Path(tmp) / "work/web", "run-rec", timeout=5, gap=0)
            client.retry_delays = (0,)
            try:
                with (
                    patch.object(Client, "_request", fake_request),
                    patch.object(
                        discipline.engine,
                        "scan",
                        return_value=({"mit": {}, "purdue": {}}, [], {}, {}, {}),
                    ),
                    patch.object(discipline.link_review, "apply", return_value={}),
                ):
                    state = discipline.scan(specs, schools, client, 2, "2026-12-24")
                self.assertEqual(len(state["rosters"]["mit"]), 1)
                self.assertEqual(len(state["rosters"]["purdue"]), 1)
                self.assertGreaterEqual(calls["purdue"], 3)
            finally:
                client.db.close()

        # When a school still has 0 cards after recovery, scan() fails fast naming the school.
        def always_fail_purdue(self, key, url, form, force=False):
            if "purdue.edu" in url:
                return Reply(url, 0, b"", "SSLError")
            return Reply(url, 200, html)

        with tempfile.TemporaryDirectory() as tmp:
            client = Client(Path(tmp) / "work/web", "run-fail", timeout=5, gap=0)
            client.retry_delays = (0,)
            try:
                with (
                    patch.object(Client, "_request", always_fail_purdue),
                    patch.object(discipline.engine, "scan", side_effect=AssertionError("should fail before engine.scan")),
                    self.assertRaises(RuntimeError) as ctx,
                ):
                    discipline.scan(specs, schools, client, 2, "2026-12-24")
                self.assertIn("purdue", str(ctx.exception))
            finally:
                client.db.close()
