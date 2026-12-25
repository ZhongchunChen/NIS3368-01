"""Interrupted manual batches may reuse a recent cache, never a previous export."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from data_update import jobs
from data_update.cs30 import discipline
from data_update.cs30.net import Client, writejson


class Resume(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = {"data_parent": Path(tmp.name), "timezone": "Asia/Shanghai",
                       "per_host_interval_seconds": 0.5, "http_timeout_seconds": 12, "workers": 1}
        self.batch = "20261224-130014-12345678"
        self.root = jobs.workspace(self.config, "microelectronics") / self.batch
        self.journal = self.root.parent / "manual.json"
        self.export = self.root / "export"
        self.cache = self.export / "work/web"
        self.run_id = "micro-" + "5" * 32
        self.cache.mkdir(parents=True)
        writejson(self.journal, {"batch": self.batch, "phase": "collecting", "cycle": None})

    def add_response(self, status, run=None, age=1):
        client = Client(self.cache, run or self.run_id)
        try:
            client.db.execute("INSERT INTO pages(key,run,code,error,checked_at) VALUES(?,?,?,?,?)",
                              (f"https://example.edu/{status}", client.run, status,
                               "" if status == 200 else "failed", time.time() - age))
            client.db.commit()
        finally:
            client.db.close()

    def test_only_incomplete_current_manual_job_resumes_offline(self):
        for phase in ("imported", "pending", "verified", "collected", "invalid"):
            writejson(self.journal, {"batch": self.batch, "phase": phase})
            with self.assertRaises(ValueError):
                jobs.job(self.config, "microelectronics", "resume")
        for batch in ("../outside", self.batch):
            writejson(self.journal, {"batch": batch, "phase": "collecting"})
            with self.assertRaises(ValueError):
                jobs.job(self.config, "microelectronics", "resume")
        with patch.object(discipline, "run") as run, patch.object(jobs, "publish") as publish, \
                patch.object(jobs, "record_event") as metrics, \
                patch.object(jobs, "validate", return_value=(None, {"test": True})) as verify:
            jobs.job(self.config, "microelectronics", "resume")
            run.assert_called_once_with(self.config, self.export, jobs.CODE / "microelectronics_sources.json", resume=True)
            verify.assert_called_once_with("microelectronics", self.root)
            self.assertEqual(jobs.read(self.journal)["phase"], "verified")
            publish.assert_not_called()
            metrics.assert_not_called()

    def test_rejects_stale_mixed_or_already_exported_cache(self):
        self.add_response(200)
        self.assertEqual(discipline.interrupted_run(self.export), (self.run_id, set()))
        with patch.object(discipline.time, "time", return_value=time.time() + 86400):
            with self.assertRaisesRegex(ValueError, "older"):
                discipline.interrupted_run(self.export)
        self.add_response(404, "micro-" + "6" * 32)
        with self.assertRaisesRegex(ValueError, "single"):
            discipline.interrupted_run(self.export)
        (self.export / "微电子导师库").mkdir()
        with self.assertRaisesRegex(ValueError, "without an export"):
            discipline.interrupted_run(self.export)

    def test_respects_denials_and_does_not_import_on_failure(self):
        for status in (200, 403, 429, 502, 0):
            self.add_response(status)

        def check_cache(_specs, _schools, client, *_args, **_kwargs):
            self.assertEqual(client.run, self.run_id)
            self.assertEqual({r[0] for r in client.db.execute("SELECT code FROM pages")}, {200, 403, 429})
            self.assertEqual(client.get("https://example.edu/new").status, 429)
            raise RuntimeError("interrupted again")

        with patch.object(discipline, "collect_data", side_effect=check_cache), \
                patch.object(jobs, "publish") as publish, self.assertRaisesRegex(RuntimeError, "again"):
            jobs.job(self.config, "microelectronics", "resume")
        self.assertEqual(jobs.read(self.journal)["phase"], "collection_failed")
        publish.assert_not_called()
