"""Unit tests for independent ranking schema importer and validation."""
import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from uuid import uuid4

from database import import_rankings as ir


class RankingImporterTest(unittest.TestCase):
    def test_rank_display_parser(self):
        self.assertEqual(ir.parse_rank_display("1"), (1, 1, "1", False))
        self.assertEqual(ir.parse_rank_display("=5"), (5, 5, "=5", True))
        self.assertEqual(ir.parse_rank_display("T-12"), (12, 12, "=12", True))
        self.assertEqual(ir.parse_rank_display("51-75"), (51, 75, "51-75", False))
        self.assertEqual(ir.parse_rank_display("101–150"), (101, 150, "101-150", False))
        self.assertEqual(ir.parse_rank_display("501+"), (501, 501, "501+", False))
        for bad in ("", "0", "75-51", "abc", "5001"):
            with self.assertRaises(ValueError):
                ir.parse_rank_display(bad)

    def test_provider_discipline_matrix_and_ee_scope_labeling(self):
        # CSRankings only covers CS.
        self.assertEqual(ir.provider_subject_meta("csrankings", "cs")[1], "CS")
        for non_cs in ("math", "microelectronics", "bio"):
            with self.assertRaises(ValueError):
                ir.provider_subject_meta("csrankings", non_cs)
        # Commercial microelectronics rankings must be labeled EE, not Micro.
        for commercial in ("usnews_grad", "gras", "qs_subject"):
            _, label, note = ir.provider_subject_meta(commercial, "microelectronics")
            self.assertEqual(label, "EE")
            self.assertIn("宽口径", note)
        # OpenAlex covers microelectronics directly with explicit bibliometric note.
        _, label, note = ir.provider_subject_meta("openalex", "microelectronics")
        self.assertEqual(label, "Micro")
        self.assertIn("OpenAlex", note)

    def test_parse_csv_and_diff_and_stage_sql(self):
        csv_text = (
            "school,canonical_school_id,school_key,rank,score,source_url,origin\n"
            "Massachusetts Institute of Technology,mit,mit,1,99.5,https://example.edu/rank,import\n"
            "Stanford University,stanford,stanford,=2,98.0,https://example.edu/rank,import\n"
            "Yale University,yale,yale,51-75,,https://example.edu/rank,manual\n"
        )
        bundle = ir.parse_ranking_csv(
            csv_text,
            provider="qs_subject",
            discipline_id="microelectronics",
            edition_year=2026,
        )
        self.assertEqual(bundle["subject_label"], "EE")
        self.assertEqual(len(bundle["rows"]), 3)
        self.assertEqual(bundle["rows"][1]["is_tied"], True)
        self.assertEqual(bundle["rows"][2]["rank_min"], 51)
        self.assertEqual(bundle["rows"][2]["rank_max"], 75)
        self.assertEqual(bundle["rows"][2]["origin"], "manual")

        diff = ir.compute_diff({"mit": "2", "stanford": "=2", "cmu": "4"}, bundle["rows"])
        self.assertEqual(diff["added"], 1)
        self.assertEqual(diff["removed"], 1)
        self.assertEqual(diff["changed"], 1)
        self.assertEqual(diff["unchanged"], 1)
        self.assertEqual(diff["sampleChanges"], [{"school": "mit", "before": "2", "after": "1"}])

        buf = io.StringIO()
        ir.write_stage_sql(buf, bundle, diff, job_id=7, publish=False)
        sql = buf.getvalue()
        self.assertIn("START TRANSACTION;", sql)
        self.assertIn("INSERT INTO canonical_schools", sql)
        self.assertIn("INSERT INTO ranking_releases", sql)
        self.assertIn(ir.sql_value("staged"), sql)
        self.assertIn("UPDATE ranking_update_jobs SET status = " + ir.sql_value("staged"), sql)
        self.assertIn("COMMIT;", sql)

    @unittest.skipUnless(os.environ.get("MYSQL_TEST_COMMAND"), "requires disposable MySQL")
    def test_publish_with_mysql8_default_collation(self):
        mysql = json.loads(os.environ["MYSQL_TEST_COMMAND"])
        name = "rankings_" + uuid4().hex
        subprocess.run(mysql + ["-e", f"CREATE DATABASE {name} COLLATE utf8mb4_0900_ai_ci"], check=True)
        self.addCleanup(subprocess.run, mysql + ["-e", f"DROP DATABASE {name}"], check=True)
        command = mysql + [name]
        schema = Path(__file__).with_name("rankings_schema.sql").read_bytes()
        subprocess.run(command, input=schema, check=True)

        def bundle(year, rank):
            return ir.parse_ranking_csv(
                f"school,canonical_school_id,rank\n测试大学,example,{rank}\n",
                provider="csrankings", discipline_id="cs", edition_year=year,
            )

        first = bundle(2025, 1)
        self.assertEqual(ir.stage_to_mysql(command, first, publish=True)["added"], 1)
        self.assertEqual(ir.stage_to_mysql(command, first, publish=True)["unchanged"], 1)
        self.assertIn("example", ir.query_aliases(command, "csrankings", "cs").values())
        second = bundle(2026, 2)
        self.assertEqual(ir.stage_to_mysql(command, second)["changed"], 1)
        ir.publish_in_mysql(command, second["release_id"])
        self.assertEqual(ir.query_published_rows(command, "csrankings", "cs"), {"example": "2"})

    def test_reject_duplicate_and_unsafe_url(self):
        dup_csv = "school,rank\nMIT,1\nmit,2\n"
        with self.assertRaises(ValueError):
            ir.parse_ranking_csv(dup_csv, provider="usnews_grad", discipline_id="cs", edition_year=2026)

        bad_url_csv = "school,rank,source_url\nMIT,1,http://insecure.example/rank\n"
        with self.assertRaises(ValueError):
            ir.parse_ranking_csv(bad_url_csv, provider="usnews_grad", discipline_id="cs", edition_year=2026)


if __name__ == "__main__":
    unittest.main()
