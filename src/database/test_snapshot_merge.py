"""Optional MySQL integration coverage for append-only snapshot merges."""

import json
import os
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from database.init_mysql import TABLE_COLUMNS, import_to_mysql, json_text, load_snapshot


class SnapshotDisciplineTest(unittest.TestCase):
    def test_legacy_and_explicit_cs_manifests(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for fields in ({}, {"discipline": "cs"}):
                manifest = dict(fields, as_of="2035-01-01", schools=[], school_count=0,
                                totals={"personnel": 0, "distinct_unified_works": 0,
                                        "unified_author_work_rows": 0})
                (root / "覆盖与来源.json").write_text(json_text(manifest), encoding="utf-8")
                self.assertEqual(load_snapshot(root)[2], manifest)

    @patch("database.init_mysql.subprocess.run")
    def test_reject_other_disciplines_before_reading_archives_or_running_sql(self, run):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for discipline in ("microelectronics", "math", None):
                manifest = {"discipline": discipline}
                (root / "覆盖与来源.json").write_text(json_text(manifest), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "非 CS"):
                    load_snapshot(root)
                with self.assertRaisesRegex(ValueError, "非 CS"):
                    import_to_mysql(["mysql"], "jiaoliu", ("2035-01-01", (2031, 2035), manifest, {}))
            run.assert_not_called()


@unittest.skipUnless(os.environ.get("MYSQL_TEST_COMMAND"), "A disposable MySQL database is required")
class SnapshotMergeTest(unittest.TestCase):
    def setUp(self):
        self.command = json.loads(os.environ["MYSQL_TEST_COMMAND"])
        self.database = "faculty_merge_test_" + uuid4().hex
        self.addCleanup(self.sql, f"DROP DATABASE IF EXISTS `{self.database}`;")
        import_to_mysql(self.command, self.database)

    def sql(self, statement):
        return subprocess.check_output(
            self.command + ["--batch", "--skip-column-names"], input=statement, text=True
        ).strip()

    def query(self, statement):
        return self.sql(f"USE `{self.database}`; {statement}")

    def snapshot(self, day, *, revised=False):
        rows = {table: [] for table in TABLE_COLUMNS}
        rows["schools"].append((day, "school", "Example", "Example", "EX", 1, 1, "", "ex.zip",
                                "{}", "[]", "{}", "{}"))
        for key in (("alice", "bob") if revised else ("alice", "old")):
            rows["faculty"].append((
                day, key, "school", key, "Professor" if revised else "Assistant Professor",
                "professorial_or_core", "official_directory", day, "https://example.test",
                None, None, None, None, None, None, None, None, "{}",
            ))
        topics = ["Existing", "Additional", "Additional"] if revised else ["Original", "Existing"]
        for position, topic in enumerate(topics, 1):
            rows["faculty_research_evidence"].append(
                (day, "alice", "official_topic", position, topic, None, json_text({"value": topic}))
            )
        for position, year in enumerate([2038, 2039] if revised else [2037, 2038], 1):
            rows["faculty_admission_notices"].append((
                day, "alice", position, year, "entry", "PhD", "looking", None, None,
                "https://example.test", json_text({"year": year}),
            ))
        for key in (("conf/shared", "conf/new") if revised else ("conf/shared", "conf/old")):
            rows["publications"].append((day, key, 2035, key, "Conference", None))
            rows["faculty_publications"].append((day, "alice", key, None))
        return day, (2031, 2035), {}, rows

    def test_same_day_retains_rows_and_deduplicates_reordered_lists(self):
        day = "2035-01-01"
        self.merge(self.snapshot(day))
        self.merge(self.snapshot(day, revised=True))
        self.merge(self.snapshot(day, revised=True))
        self.merge(self.snapshot("2035-01-02", revised=True))
        self.assertEqual(self.query(
            "SELECT CONCAT(name, ':', title) FROM faculty WHERE snapshot_date='2035-01-01' ORDER BY faculty_id"
        ).splitlines(), ["alice:Professor", "bob:Professor", "old:Assistant Professor"])
        self.assertEqual(self.query(
            "SELECT evidence_text FROM faculty_research_evidence WHERE snapshot_date='2035-01-01' ORDER BY source_position"
        ).splitlines(), ["Original", "Existing", "Additional"])
        self.assertEqual(self.query(
            "SELECT notice_year FROM faculty_admission_notices WHERE snapshot_date='2035-01-01' ORDER BY source_position"
        ).splitlines(), ["2037", "2038", "2039"])
        self.assertEqual(self.query(
            "SELECT dblp_key FROM faculty_publications WHERE snapshot_date='2035-01-01' ORDER BY dblp_key"
        ).splitlines(), ["conf/new", "conf/old", "conf/shared"])
        self.assertEqual(self.query("SELECT COUNT(*) FROM faculty_snapshots"), "2")

    def test_microelectronics_cannot_replace_or_supersede_cs(self):
        self.merge(self.snapshot("2035-01-01"))
        for day in ("2035-01-01", "2035-01-02"):
            other = self.snapshot(day, revised=True)
            other[2]["discipline"] = "microelectronics"
            with self.assertRaisesRegex(ValueError, "非 CS"):
                self.merge(other)
        self.assertEqual(self.query("SELECT snapshot_date FROM faculty_snapshots"), "2035-01-01")
        self.assertEqual(self.query("SELECT title FROM faculty WHERE faculty_id = 'alice'"), "Assistant Professor")

    def test_error_rolls_back_updates_and_inserts(self):
        self.merge(self.snapshot("2035-01-01"))
        broken = self.snapshot("2035-01-01", revised=True)
        broken[3]["faculty_publications"].append(("2035-01-01", "missing", "conf/new", None))
        with self.assertRaises(subprocess.CalledProcessError):
            self.merge(broken)
        self.assertEqual(self.query("SELECT title FROM faculty WHERE faculty_id = 'alice'"), "Assistant Professor")
        self.assertEqual(self.query("SELECT COUNT(*) FROM faculty"), "2")
        self.assertEqual(self.query("SELECT COUNT(*) FROM faculty_research_evidence"), "2")

    def test_concurrent_imports_share_the_same_evidence_identity(self):
        day = "2035-01-01"
        releases = [self.snapshot(day), self.snapshot(day, revised=True)]
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(self.merge, releases))
        self.assertEqual(self.query("SELECT COUNT(*) FROM faculty"), "3")
        self.assertEqual(self.query("SELECT COUNT(*) FROM faculty_research_evidence"), "3")
        self.assertEqual(self.query("SELECT COUNT(*) FROM faculty_admission_notices"), "3")

    def merge(self, snapshot):
        import_to_mysql(self.command, self.database, snapshot, initialize_schema=False)


if __name__ == "__main__":
    unittest.main()
