"""Offline tests for the public-source, empty-start and quality checks."""

import gzip
import json
import tempfile
from collections import Counter
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from cs30.alumni import current_members, plausible, tree, within_site
from cs30.citation_sources import (
    Source,
    enrich_openalex,
    enrich_semantic,
    name_matches,
    openalex_papers,
    orcid,
    refresh,
)
from cs30.directories import CATALOGS, parse
from cs30.engine import remove_shared_portraits
from cs30.faculty import blank, directory_plan
from cs30.net import Client, Reply
from cs30.photos import signature
from cs30.quality import audit, totals
from cs30.rendering import safe_request, shell_page
from cs30.runner import isolated

DAY = "2026-12-21"
ORCID = "0000-0001-7085-9417"
SOURCE = "https://cs.example.edu/faculty/person"


def person(name="River Doe"):
    p = blank("mit", {"name": "Massachusetts Institute of Technology"}, name, DAY)
    p["refresh"] = {"source_attempts": {}}
    return p


def profile(uid="A100", name="River Doe", n=0):
    return dict(
        id="https://openalex.org/" + uid,
        display_name=name,
        orcid="https://orcid.org/" + ORCID,
        cited_by_count=n,
        affiliations=[
            dict(
                institution=dict(
                    id="https://openalex.org/I63966007", display_name="Massachusetts Institute of Technology"
                ),
                years=[2026],
            )
        ],
    )


def api(rows):
    client = Mock(provider="openalex", observed=DAY, stop=None, calls=Counter())
    client.call.return_value = {"results": rows, "meta": {"count": len(rows)}}
    return client


class CitationTests(TestCase):
    def test_orcid_alone_cannot_overrule_an_affiliation_mismatch(self):
        p = person()
        foreign = profile(n=85000)
        foreign["affiliations"][0]["institution"]["display_name"] = "Example Overseas University"
        with (
            patch("cs30.citation_sources.collect_ids", return_value={"x": {"orcid": {ORCID: SOURCE}}}),
            patch("cs30.citation_sources.Source", return_value=api([foreign])),
        ):
            refresh({"mit": {"x": p}}, {}, {}, None, DAY, providers=("openalex",))
        self.assertEqual(p["citation_metrics"]["openalex"]["status"], "orcid_without_affiliation_or_papers")
        self.assertIsNone(p["citation_metrics"]["openalex"]["total_citations"])
        self.assertEqual(p["citation_review"][0]["candidate"]["total_citations"], 85000)

    def test_checksum(self):
        self.assertEqual(orcid("https://orcid.org/" + ORCID), ORCID)
        self.assertIsNone(orcid("0000-0000-0000-0000"))
        self.assertIsNone(orcid("0000-0001-7085-9418"))

    def test_zero_is_a_measurement_not_missing(self):
        p = person()
        enrich_openalex({"x": p}, {"x": {"orcid": {ORCID: SOURCE}}}, api([profile()]))
        self.assertEqual(p["citation_metrics"]["openalex"]["total_citations"], 0)
        self.assertIsNone(p["google_scholar"]["total_citations"])
        self.assertEqual(totals({"x": p})["any_citation"], 1)

    def test_ambiguous_orcid_never_take_maximum(self):
        p = person()
        enrich_openalex(
            {"x": p}, {"x": {"orcid": {ORCID: SOURCE}}}, api([profile(), profile("A200", n=90000)])
        )
        self.assertNotIn("citation_metrics", p)
        self.assertTrue(p["refresh"]["openalex_ambiguous_orcid"])

    def test_reject_namesake_wrong_affiliation_or_year(self):
        for x in [profile(), profile(), profile(name="Richard Doe")]:
            if x["display_name"] == "River Doe":
                x["affiliations"][0]["years"] = [2002]
            p = person()
            enrich_openalex({"x": p}, {"x": {}}, api([x]))
            self.assertNotIn("citation_metrics", p)
        other = profile()
        other["affiliations"][0]["institution"]["display_name"] = "University of Washington"
        p = person()
        enrich_openalex({"x": p}, {"x": {}}, api([other]))
        self.assertNotIn("citation_metrics", p)
        self.assertFalse(name_matches(p, ["Randy Doe"]))

    def test_two_different_papers_necessary(self):
        for count in (1, 2):
            p = person()
            client = api([])
            works = [
                dict(id=f"W{i}", doi=f"https://doi.org/10.1234/{i}", authorships=[{"author": profile()}])
                for i in range(count)
            ]
            client.call.side_effect = [dict(results=works), dict(results=[profile(n=32)])]
            openalex_papers({"x": p}, {"x": {"doi": {"10.1234/0": SOURCE, "10.1234/1": SOURCE}}}, client)
            self.assertEqual(bool(p.get("citation_metrics")), count == 2)

    def test_semantic_scholar_batch_ids_not_response_order(self):
        p = person()
        client = Mock(provider="semantic_scholar", observed=DAY, calls=Counter())
        client.call.return_value = [
            dict(name="River Doe", authorId="2", citationCount=988),
            dict(name="River Doe", authorId="1", citationCount=5),
        ]
        enrich_semantic({"x": p}, {"x": {"semantic_scholar": {"1": SOURCE}}}, client)
        self.assertEqual(p["citation_metrics"]["semantic_scholar"]["total_citations"], 5)

    def test_no_duplicate_credit_across_two_people(self):
        a, b = person(), person()
        rows = {"mit": {"a": a, "b": b}}
        with (
            patch("cs30.citation_sources.collect_ids", return_value={"a": {}, "b": {}}),
            patch("cs30.citation_sources.Source", return_value=api([profile()])),
        ):
            refresh(rows, {}, {}, None, DAY, providers=("openalex",))
        self.assertEqual(totals(rows["mit"])["any_citation"], 0)
        self.assertEqual(a["citation_metrics"]["openalex"]["status"], "shared_author_id")

    def test_limit_stops_requests(self):
        with tempfile.TemporaryDirectory() as td:
            client = Mock(path=Path(td), run="run1")
            s = Source("openalex", client)
            s.session = Mock()
            s.session.request.return_value = Mock(status_code=429, headers={})
            s.session.request.return_value.json.return_value = {}
            self.assertIsNone(s.call("authors", {}))
            self.assertIsNone(s.call("authors", dict(filter="other")))
            self.assertEqual(s.session.request.call_count, 1)


class SourceTests(TestCase):
    def test_never_render_access_gate_or_offsite(self):
        self.assertTrue(
            shell_page(
                Reply(SOURCE, 200, b'<html><div id="root"></div><script src="/index.js"></script></html>')
            )
        )
        for status in (403, 429):
            self.assertFalse(shell_page(Reply(SOURCE, status, b'<div id="root"></div><script></script>')))
        self.assertFalse(
            shell_page(
                Reply(SOURCE, 200, b'<title>Access denied</title><div id="app"></div><script></script>')
            )
        )
        self.assertFalse(safe_request("document", "https://other.example.com/p", "cs.example.com"))
        self.assertTrue(safe_request("script", SOURCE, "cs.example.edu"))

    def test_valid_image_header_is_not_proof_of_ownership(self):
        self.assertEqual(signature(b"\xff\xd8\xff\xe1"), "jpeg")
        self.assertIsNone(signature(b"<html>login</html>"))
        a, b = person(), person("Robin Tree")
        for p in (a, b):
            p["portrait"] = dict(source=SOURCE, url=SOURCE + ".jpg")
        review = []
        remove_shared_portraits({"mit": {"a": a, "b": b}}, {}, [], review)
        self.assertFalse(a["portrait"] or b["portrait"])
        self.assertEqual(len(review), 2)

    def test_directory_fallback_and_name_order(self):
        cmu = b'<div id="facultytextcontainer"><p class="faculty">DOE RIVER, Assistant Professor, CS - Example; 2020</p><p class="faculty">RETIRED ONE, Professor Emeritus, CS</p></div>'
        spec = dict(parser="cmu_catalog", source=CATALOGS["cmu"], url=CATALOGS["cmu"])
        rows, _ = parse(spec, spec["url"], cmu)
        self.assertEqual([r["name"] for r in rows], ["Doe River"])

        def row(name, title):
            return {
                **rows[0],
                "name": name,
                "catalog_line": name
                + ", "
                + title
                + ", CS – Ph.D., Example University; Carnegie Mellon, 2020–",
            }

        _, candidates, review = directory_plan(
            "cmu",
            {"name": "Example University"},
            {},
            [row("River Doe", "Associate Professor"), row("Doe River", "Assistant Professor")],
            [dict(name="River Doe", affiliation="Example University")],
            dict(decisions={}, seen={}),
            DAY,
        )
        self.assertEqual(len(candidates), 1)
        self.assertEqual(review[0]["reason"], "reversed_catalog_duplicate")

    def test_group_headers_are_not_alumni(self):
        for value in ("Ph.D. Graduates", "Past Lane Fellows", "Former Advisees", "Data Scientist"):
            self.assertIsNone(plausible(value))
        self.assertFalse(
            within_site(
                "https://www.example.edu/cbd/people/river.html",
                "https://www.example.edu/cbd/people/index.html",
            )
        )
        doc = tree(
            b'<html><h2>Current PhD Students</h2><ul><li><a href="/a">River Doe</a></li></ul><h2>Former Students</h2><ul><li><a href="/b">Other One</a></li></ul></html>'
        )
        self.assertEqual([p["name"] for p in current_members(doc, SOURCE, ["Lee Smith"])], ["River Doe"])

    def test_fresh_mode_does_not_touch_old_release(self):
        with tempfile.TemporaryDirectory() as td:
            conf = dict(timezone="Asia/Shanghai", history_dir=Path(td), cache_dir=Path(td) / "prior")
            new = isolated(conf)
            self.assertTrue(new["cold_start"])
            self.assertFalse(new["cache_dir"].exists())
            self.assertNotEqual(new["cache_dir"], conf["cache_dir"])
            a = Client(Path(td) / "check", "first")
            data = b"test"
            import hashlib

            digest = hashlib.sha256(data).hexdigest()
            a.blob(digest).parent.mkdir(parents=True)
            a.blob(digest).write_bytes(gzip.compress(data))
            a.db.execute(
                "insert into pages values(?,?,?,?,?,?,?,?,?)",
                (SOURCE, SOURCE, "", "", digest, "first", 200, "", 1),
            )
            self.assertTrue(a.cached_ok(SOURCE))
            a.run = "second"
            self.assertIsNone(a.cached_ok(SOURCE))
            a.db.close()

    def test_alerts_cannot_be_hidden_by_more_new_records(self):
        prior = {str(i): dict(person(), portrait=dict(url=SOURCE)) for i in range(20)}
        current = {str(i): dict(person(), portrait=dict(url=SOURCE) if i >= 5 else None) for i in range(50)}
        r = audit({"mit": current}, {"mit": prior}, {"mit": [{"entries": 50}]})
        self.assertTrue(r["critical"])
        self.assertTrue(any(a["reason"] == "same_id_drop" and a["field"] == "photo" for a in r["alerts"]))
        json.dumps(r)
