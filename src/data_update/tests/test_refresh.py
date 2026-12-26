"""Offline regressions for decisions that affect who's shown or how a quota is reported."""

import gzip
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import Mock, patch

from cs30.bibliography import parse_pids
from cs30.directories import CSR
from cs30.engine import CODE, TITLE, update_papers
from cs30.evidence import Profile, inspect_page, parse_notices
from cs30.faculty import blank, directory_plan, query_person
from cs30.net import Reply
from cs30.runner import locked, run, settings
from cs30.schedule import calendar
from cs30.verify import verify

DAY = "2026-12-11"
SCHOOL = dict(name="Example University", domain="example.edu", school_pattern="Example University")
ROSTER = "https://cs.example.edu/faculty"
HOME = "https://cs.example.edu/river-doe"
NAME = "River Doe"


class Pages:
    def __init__(self, html=""):
        self.page = html

    def get(self, url):
        return Reply(url, 200, self.page.encode()) if self.page else Reply(url, 503, b"", "http_503")


def directory(title):
    return dict(name=NAME, title=title, section="Faculty", profile=HOME, roster=ROSTER, topics=[])


def profile(text):
    return f"<html><title>{NAME}</title><main><h1>{NAME}</h1><p>{text}</p></main></html>"


def check(p, cards, client, new=False):
    return query_person((p, cards, new, SCHOOL, {"seen": {}, "decisions": {}}, Counter(), client, DAY, 2026))


class Decisions(unittest.TestCase):
    def setUp(self):
        self.seed = blank("ex", SCHOOL, NAME, DAY)
        self.person = check(self.seed, [directory("Assistant Professor")], Pages(), True)[0]

    def test_current_and_confirmed_exit(self):
        self.assertEqual(self.person["current_appointment"]["status"], "current")
        record, events, *_ = check(self.person, [directory("Professor Emeritus")], Pages())
        self.assertIsNone(record)
        self.assertEqual(events[0]["type"], "appointment_ended")
        record, events, *_ = check(self.person, [], Pages(profile("I left Example University in December 2026.")))
        self.assertIsNone(record)
        self.assertEqual(events[-1]["reason"], "departed")

    def test_profile_completes_roster_photo_topics_and_scholar(self):
        page = f"""
        <main><article><h1>{NAME}</h1>
        <img alt="Mentor Name" src="/other.jpg">
        <img alt="Portrait of {NAME}" src="/placeholder.png" data-src="/faculty/river.png">
        <a aria-label="Google Scholar profile" href="https://scholar.google.com/citations?user=example00001"></a>
        <h2>Research Interests</h2><div><div><span><p>Cryptography</p></span></div></div>
        <h2>Office</h2><div>101</div>
        </article></main>
        """
        card = directory("Assistant Professor")
        record, events, *_ = check(self.seed, [card], Pages(page), True)
        self.assertEqual(record["portrait"], {"url": "https://cs.example.edu/faculty/river.png", "source": HOME})
        self.assertEqual(record["official_topics"], [{"value": "Cryptography", "source": HOME}])
        self.assertEqual(record["refresh"]["scholar_profiles"], {"example00001": HOME})
        self.assertIn("photo_changed", {event["type"] for event in events})

    def test_scholar_reference_requires_a_unique_named_match(self):
        card = directory("Assistant Professor")
        def reference(name, uid):
            return dict(
                card, name=name, roster=CSR, profile=None,
                csr=dict(name=name, affiliation=SCHOOL["name"], scholarid=uid),
            )

        other = reference("Unrelated Person", "example00002")
        verified_name = reference(NAME, "example00001")
        missing = reference(NAME, "NOSCHOLARPAGE")
        record, *_ = check(self.seed, [card, verified_name, other, missing], Pages(), True)
        self.assertEqual(record["refresh"]["scholar_reference"], {"id": "example00001", "source": CSR})
        record, *_ = check(self.seed, [card, verified_name, reference(NAME, "example00003")], Pages(), True)
        self.assertIsNone(record["refresh"]["scholar_reference"])

    def test_timeout_and_unrelated_departure_keep_previous(self):
        record, events, *_ = check(self.person, [], Pages())
        self.assertEqual(record["current_appointment"]["title"], "Assistant Professor")
        self.assertFalse(events)
        record, *_ = check(
            self.person,
            [directory("Assistant Professor")],
            Pages(profile("I left my hometown before I joined Example University.")),
        )
        self.assertEqual(record["name"], NAME)

    def test_future_and_external_reference(self):
        card = directory("Assistant Professor")
        card["bio"] = "Incoming Assistant Professor Fall 2027"
        self.assertIsNone(check(self.seed, [card], Pages(), True)[0])
        grouped, candidates, _ = directory_plan(
            "ex",
            SCHOOL,
            {},
            [],
            [dict(name=NAME, homepage=HOME, affiliation=SCHOOL["name"])],
            {"seen": {}, "decisions": {}},
            DAY,
        )
        p = next(iter(candidates.values()))
        self.assertIsNone(
            check(p, grouped[p["id"]], Pages(profile("I am an assistant professor at Example University.")), True)[
                0
            ]
        )

    def test_rank_quota_and_replay(self):
        p, e, *_ = check(
            self.person,
            [directory("Associate Professor")],
            Pages(profile("I am recruiting 2 PhD students for Fall 2027.")),
        )
        self.assertEqual({x["type"] for x in e}, {"title_changed", "recruitment_found"})
        changed = Pages(profile("I am recruiting up to 1 PhD student for Fall 2027."))
        p, e, *_ = check(p, [directory("Associate Professor")], changed)
        self.assertEqual(e[0]["before"]["planned_max"], 2)
        self.assertEqual((e[0]["after"]["planned_min"], e[0]["after"]["planned_max"]), (None, 1))
        self.assertFalse(check(p, [directory("Associate Professor")], changed)[1])

    def test_degree_polarity_and_timing(self):
        def notices(t):
            return parse_notices(Profile(passages=[t]), HOME, 2026, DAY)[0]

        for t in (
            "I am recruiting students to build usable systems in Fall 2027.",
            "I am hiring a postdoctoral researcher for Spring 2027.",
            "I am recruiting PhD students in Fall 2026 / for 2027.",
        ):
            self.assertFalse(notices(t))
        self.assertEqual(notices("I am not taking PhD students for Fall 2027.")[0]["status"], "not_recruiting")
        xs = notices("I am recruiting 2 PhD students and 1 MS student for Fall 2027.")
        self.assertEqual([(x["degree"], x["planned_max"]) for x in xs], [("PhD", 2), ("MS", 1)])
        self.assertEqual(
            notices("I plan to admit zero or one grad students for the 2027 academic year.")[0]["degree"],
            "graduate_unspecified",
        )
        self.assertTrue(notices("I am hiring Summer 2027 interns."))
        self.assertTrue(
            inspect_page(
                profile("I am an incoming Assistant Professor at Example University.").encode(),
                HOME,
                [NAME],
                SCHOOL,
            ).pending
        )

    def test_new_work_revisions_and_failure(self):
        rid = self.person["id"]
        self.person["dblp"] = dict(
            pid="k/p", identity_evidence=["confirmed"], annual={"2026": 1}, recent_papers=[]
        )
        old = dict(dblp_key="a/1", year=2026, title="First paper", venue="A", url="https://dblp.org/rec/a/1")
        new = dict(old, dblp_key="b/2", title="Second paper")
        corrected = dict(old, venue="B")
        ps = {"ex": {rid: self.person}}
        before = {"ex": {rid: [dict(faculty_id=rid, **old)]}}
        events = []
        with patch(
            "cs30.engine.bibliography",
            return_value=(
                {"k/p": dict(author_name=NAME, indexed_total=2, works=[corrected, new])},
                {"md5": "verified"},
            ),
        ):
            rows, *_ = update_papers(ps, before, {}, Path("."), DAY, events, [], {"ex": Counter()})
            self.assertEqual({e["type"] for e in events}, {"paper_indexed", "paper_metadata_changed"})
            replay = []
            update_papers(ps, {"ex": {rid: rows["ex"]}}, {}, Path("."), DAY, replay, [], {"ex": Counter()})
            self.assertFalse(replay)
        with patch("cs30.engine.bibliography", side_effect=OSError("network offline")):
            keep, _, error = update_papers(
                ps, {"ex": {rid: rows["ex"]}}, {}, Path("."), DAY, [], [], {"ex": Counter()}
            )
            self.assertIsNotNone(error)
            self.assertEqual(keep, rows)


class Infrastructure(unittest.TestCase):
    def test_dblp_global_homonym_and_years(self):
        data = b"""<dblp><www key="homepages/a/b"><author>River Doe</author><author>R. Doe</author></www>
        <www key="homepages/c/d"><author>Ron Doe</author><author>R. Doe</author></www>
        <article key="journals/x/1"><author>R. Doe</author><title>Ambiguous author</title><year>2026</year></article>
        <inproceedings key="conf/x/2"><author>River Doe</author><title>Identified author.</title><year>2026</year></inproceedings>
        <article key="journals/corr/3"><author>River Doe</author><title>Preprint</title><year>2026</year></article></dblp>"""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "small.gz"
            p.write_bytes(gzip.compress(data))
            record = parse_pids(p, {"a/b"}, 2026)["a/b"]
            self.assertEqual(record["indexed_total"], 1)
            self.assertEqual(record["works"][0]["dblp_key"], "conf/x/2")

    def test_daily_weekly_and_lock(self):
        self.assertEqual(calendar("daily", "06:10"), [{"Hour": 6, "Minute": 10}])
        self.assertEqual([i["Weekday"] for i in calendar("mon,fri", "14:55")], [1, 5])
        with self.assertRaises(ValueError):
            calendar("mon", "25:01")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "lock"
            with locked(p):
                with self.assertRaises(RuntimeError):
                    with locked(p):
                        pass
            with locked(p):
                pass

    def test_failed_run_preserves_latest(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            s = settings(CODE / "settings.json")
            s.update(history_dir=root / "history", cache_dir=root / "cache")
            previous = s["history_dir"] / "versions" / "previous"
            name = "美国CS研究生Top30"
            (previous / name).mkdir(parents=True)
            (previous / name / "覆盖与来源.json").write_text("{}")
            latest = s["history_dir"] / "latest"
            latest.symlink_to(previous, target_is_directory=True)
            with patch("cs30.engine.dataset", side_effect=ValueError("unreadable input")):
                with self.assertRaises(ValueError):
                    run(s)
            self.assertEqual(latest.resolve(), previous.resolve())
            self.assertEqual(list((s["history_dir"] / "versions").iterdir()), [previous])

    def test_first_release_can_be_built_from_named_official_records(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            config = settings(CODE / "settings.json")
            config.update(data_parent=root, history_dir=root / "history", cache_dir=root / "cache")
            schools = json.loads((CODE / "school_sources.json").read_text())
            rosters, pages = ({key: [] for key in schools} for _ in range(2))
            roster_url = "https://csd.cmu.edu/people/faculty"
            rosters["cmu"] = [dict(directory("Assistant Professor"), profile=None, roster=roster_url)]
            pages["cmu"] = [{"entries": 1, "url": roster_url}]
            client = Pages()
            client.db = Mock()

            with (
                patch("cs30.runner.Client", return_value=client),
                patch("cs30.runner.directories.collect", return_value=(rosters, pages)),
                patch("cs30.runner.directories.csrankings", return_value=({}, "unavailable")),
                patch("cs30.runner.michigan.supplement", return_value=([], [])),
                patch("cs30.runner.programs.named_lists", return_value=({}, [], {})),
                patch("cs30.engine.bibliography", return_value=({}, {})),
            ):
                result = run(config)
                self.assertEqual(verify(Path(result["release"]))["faculty"], 1)
                replay = run(config)
                self.assertEqual(verify(Path(replay["release"]))["faculty"], 1)
            manifest = json.loads((Path(result["release"]) / TITLE / "覆盖与来源.json").read_text())
            self.assertEqual(manifest["school_count"], 30)
            self.assertEqual(manifest["initialized_from"], "official_faculty_directories")
            self.assertEqual(manifest["schools"][0]["coverage"]["personnel"], 1)
