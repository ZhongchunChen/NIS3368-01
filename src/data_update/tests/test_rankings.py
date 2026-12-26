"""Offline tests for multi-provider ranking collectors, manual CLI, and admin job poller."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from data_update import update_database
from data_update.rankings import providers, worker
from database import import_rankings as ir


class RankingCollectorsTest(unittest.TestCase):
    def test_csrankings_collector_computes_geometric_mean(self):
        sample_csv = (
            "name,dept,area,count,adjustedcount,year\n"
            "Alice,Carnegie Mellon University,ai,4,2.0,2026\n"
            "Bob,Carnegie Mellon University,sys,4,2.0,2025\n"
            "Carol,Massachusetts Institute of Technology,ai,3,1.5,2026\n"
            "Old,Massachusetts Institute of Technology,sys,9,9.0,2018\n"
            "Unknown,Some Unlisted College,ai,5,5.0,2026\n"
        ).encode("utf-8")
        bundle = providers.collect_csrankings(2026, fetcher=lambda _url: sample_csv)
        self.assertEqual(bundle["provider"], "csrankings")
        self.assertEqual(bundle["discipline_id"], "cs")
        self.assertEqual([r["canonical_school_id"] for r in bundle["rows"]], ["cmu", "mit"])
        self.assertEqual(bundle["rows"][0]["rank_display"], "1")
        self.assertEqual(bundle["rows"][1]["rank_display"], "2")

    def test_openalex_collector_covers_microelectronics(self):
        payload = json.dumps({
            "group_by": [
                {"key": "https://openalex.org/I1", "key_display_name": "Stanford University", "count": 420},
                {"key": "https://openalex.org/I2", "key_display_name": "Massachusetts Institute of Technology", "count": 420},
                {"key": "https://openalex.org/I3", "key_display_name": "Yale University", "count": 120},
            ]
        }).encode("utf-8")
        bundle = providers.collect_openalex("microelectronics", 2026, fetcher=lambda _url: payload)
        self.assertEqual(bundle["subject_label"], "Micro")
        self.assertEqual(len(bundle["rows"]), 3)
        self.assertEqual(bundle["rows"][0]["rank_display"], "=1")
        self.assertEqual(bundle["rows"][1]["rank_display"], "=1")
        self.assertEqual(bundle["rows"][2]["rank_display"], "3")

    def test_gras_collector_handles_bands_and_ee_scope(self):
        path = "/rankings/gras/2025/AS0202"
        asset = f"/_nuxt/static/12345{path}/payload.js"
        payload = (
            f'__NUXT_JSONP__("{path}", (function(a,b,c,d,e,$f){{return {{'
            'filterUnivData:[a],univList:[{ranking:a,univNameEn:b,score:c,indData:{}},'
            '{ranking:d,univNameEn:e,score:$f,indData:{}}],deepUnivData:[]}}'
            '("1","Massachusetts Institute of Technology","100.0","51-75","Yale University","")));'
        )
        pages = {
            providers.GRAS_ORIGIN + path: f'<link rel="preload" href="{asset}">'.encode(),
            providers.GRAS_ORIGIN + asset: payload.encode(),
        }
        bundle = providers.collect_gras("microelectronics", 2025, fetcher=pages.__getitem__)
        self.assertEqual(len(bundle["rows"]), 2)
        self.assertEqual(bundle["rows"][0]["score"], 100)
        self.assertEqual(bundle["rows"][0]["source_url"], providers.GRAS_ORIGIN + path)
        self.assertEqual(bundle["subject_label"], "EE")
        self.assertEqual(bundle["rows"][1]["rank_min"], 51)
        self.assertEqual(bundle["rows"][1]["rank_max"], 75)
        self.assertEqual(bundle["rows"][1]["rank_display"], "51-75")

    def test_gras_rejects_unrelated_page(self):
        for discipline, code in (("cs", "AS0210"), ("math", "AS0101"), ("bio", "AS0301")):
            with self.subTest(discipline=discipline), self.assertRaisesRegex(ValueError, code):
                providers.collect_gras(discipline, 2025, fetcher=lambda _: b'<link href="/_nuxt/static/1/rankings/gras/2024/AS0210/payload.js">')

    def test_usnews_and_qs_require_csv_import_not_fragile_scraping(self):
        with self.assertRaises(ValueError):
            providers.collect_ranking("usnews_grad", "cs", 2026, mode="collect")
        csv_text = "school,rank\nCarnegie Mellon University,1\nYale University,=21\n"
        bundle = providers.collect_ranking("usnews_grad", "cs", 2026, mode="csv_import", csv_text=csv_text)
        self.assertEqual(bundle["rows"][0]["canonical_school_id"], "cmu")
        self.assertEqual(bundle["rows"][1]["canonical_school_id"], "yale")
        self.assertEqual(bundle["origin"], "manual")

    def test_poll_once_stages_job_and_records_failure(self):
        job = {
            "id": 9,
            "provider": "usnews_grad",
            "discipline_id": "bio",
            "edition_year": 2026,
            "mode": "csv_import",
            "payload_csv": "school,rank\nStanford University,1\nYale University,7\n",
        }
        with patch.object(worker, "_claim_next_job", return_value=job), \
                patch.object(ir, "query_aliases", return_value={}), \
                patch.object(ir, "stage_to_mysql", return_value={"total": 2, "added": 2, "changed": 0, "removed": 0}) as stage:
            res = worker.poll_once(mysql_fn=lambda: (["mysql"], {}))
            self.assertEqual(res["status"], "staged")
            self.assertEqual(stage.call_args.kwargs["publish"], False)
            self.assertEqual(stage.call_args.kwargs["job_id"], 9)

        bad_job = dict(job, id=10, payload_csv="")
        with patch.object(worker, "_claim_next_job", return_value=bad_job), \
                patch.object(ir, "query_aliases", return_value={}), \
                patch.object(worker, "_fail_job") as fail_job, \
                self.assertLogs(worker.LOG, "ERROR"):
            res = worker.poll_once(mysql_fn=lambda: (["mysql"], {}))
            self.assertEqual(res["status"], "failed")
            fail_job.assert_called_once()

    def test_cli_manual_commands_and_schedule_never_triggers_rankings(self):
        with patch.object(update_database.rankings, "poll_once", return_value=None) as poll:
            with patch.object(sys, "argv", ["worker", "rankings-poll"]):
                update_database.main()
            poll.assert_called_once()
        with patch.object(update_database.rankings, "publish_release") as pub:
            with patch.object(sys, "argv", ["worker", "rankings-publish", "--release", "a" * 64]):
                update_database.main()
            pub.assert_called_once_with("a" * 64)
        # Ensure scheduled loop never invokes ranking worker functions.
        self.assertNotIn("rankings", update_database.jobs.SUBJECTS)

    def test_school_catalog_covers_math_and_bio_aliases(self):
        schools, aliases = providers.load_school_catalog()
        self.assertEqual(aliases[ir.normalize_name("University of Washington (Seattle)")], "uw")
        self.assertEqual(schools["mit"]["ror_id"], "https://ror.org/042nb2s44")
        self.assertEqual(aliases[ir.normalize_name("Washington University in St. Louis")], "wustl")
        self.assertEqual(aliases[ir.normalize_name("The Rockefeller University")], "rockefeller")


if __name__ == "__main__":
    unittest.main()
