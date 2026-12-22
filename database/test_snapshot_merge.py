"""Optional MySQL integration coverage for append-only snapshot merges."""

import json
import os
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from database.init_mysql import TABLE_COLUMNS, import_to_mysql, json_text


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

    def test_release_activation_and_rollback(self):
        from database.releases import encode, activate
        day = "2035-01-01"
        self.merge(self.snapshot(day))
        for revision in ("a", "b"):
            key = revision * 32
            checksum, blob = encode({"records": ["work:old"] if revision == "a" else []})
            self.query(f"INSERT INTO data_releases (release_id,snapshot_date,batch_revision,ranking_version,"
                       f"index_collection,projection_checksum,projection) VALUES "
                       f"('{key}','{day}','{revision}','cs-v2.0','jl_{key}','{checksum}',X'{blob.hex()}')")
            self.assertEqual(self.query(activate(key)), key)
        self.assertEqual(self.query(activate("c" * 32)), "b" * 32)
        self.assertEqual(self.query(activate("a" * 32)), "a" * 32)
        self.assertEqual(self.query("SELECT count(*) FROM data_releases"), "2")

    def merge(self, snapshot):
        import_to_mysql(self.command, self.database, snapshot, initialize_schema=False)


if __name__ == "__main__":
    unittest.main()
