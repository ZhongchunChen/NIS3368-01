"""Offline coverage of the unified entrypoint and isolated database round trips."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from threading import Event, enumerate as threads
from unittest.mock import patch
from uuid import uuid4

from data_update import jobs, update_database
from data_update.biology import directory_index
from data_update.cs30.net import writejson
from database import test_bio, test_math_release, test_micro, test_snapshot_merge


class Jobs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = dict(data_parent=self.root, timezone="Asia/Shanghai")

    def test_collection_heartbeat_is_scoped_to_online_batch(self):
        seen = Event()

        def write(subject, batch, phase, cycle):
            if phase == "heartbeat":
                seen.set()

        with patch.dict(os.environ, COLLECTION_METRICS="true"), \
                patch.object(jobs, "HEARTBEAT_SECONDS", .01), \
                patch.object(jobs, "record_event", side_effect=write) as events, \
                patch.object(jobs, "collect", side_effect=lambda *_: self.assertTrue(seen.wait(2))), \
                patch.object(jobs, "validate", return_value=(1, {})), patch.object(jobs, "publish"):
            jobs.job(self.config, "math", "run")
        batch = jobs.read(self.root / "jobs/math/manual.json")["batch"]
        self.assertTrue(all(c.args[:2] == ("math", batch) for c in events.call_args_list))
        phases = [c.args[2] for c in events.call_args_list]
        self.assertEqual(phases[0], "collecting")
        self.assertEqual(set(phases[1:-3]), {"heartbeat"})
        self.assertEqual(phases[-3:], ["collected", "pending", "imported"])
        self.assertFalse(any(t.name == "math-heartbeat" for t in threads()))

    def test_scheduled_cs_stops_heartbeat_before_failure(self):
        seen = Event()

        def crawl(_, on_start):
            on_start("cs-test")
            self.assertTrue(seen.wait(2))
            raise OSError("interrupted")

        def write(subject, batch, phase, cycle):
            if phase == "heartbeat":
                seen.set()
            if phase == "collection_failed":
                self.assertFalse(any(t.name == "cs-heartbeat" for t in threads()))

        with patch.dict(os.environ, COLLECTION_METRICS="true"), \
                patch.object(jobs, "HEARTBEAT_SECONDS", .01), \
                patch.object(jobs, "record_event", side_effect=write) as events, \
                patch.object(update_database, "run", side_effect=crawl), self.assertRaises(OSError):
            update_database.update(dict(self.config, history_dir=self.root), cycle="2026-12-26")
        self.assertEqual(events.call_args.args, ("cs", "cs-test", "collection_failed", "2026-12-26"))

    def test_interrupted_batch_cannot_be_imported(self):
        with patch.object(jobs, "collect", side_effect=KeyboardInterrupt()), \
                patch.object(jobs, "record_event") as events, patch.object(jobs, "publish") as publish:
            with self.assertRaises(KeyboardInterrupt):
                jobs.job(self.config, "cs", "run")
            self.assertEqual(events.call_args.args[2], "collection_interrupted")
            self.assertEqual(jobs.read(self.root / "jobs/cs/manual.json")["phase"], "collection_interrupted")
            with self.assertRaisesRegex(ValueError, "No completed"):
                jobs.job(self.config, "cs", "sync")
            publish.assert_not_called()

    def test_events_dont_connect_during_offline_runs_or_interrupt_collection(self):
        with patch.dict(os.environ, COLLECTION_METRICS="true", MYSQL_PASSWORD="disposable"), \
                patch.object(jobs, "collect"), patch.object(jobs, "validate", return_value=(1, {})), \
                patch.object(jobs, "publish") as publish, \
                patch.object(jobs.subprocess, "run", side_effect=OSError()) as send:
            jobs.job(self.config, "math", "collect")
            jobs.job(self.config, "math", "verify")
            jobs.record_event("math", "batch'unsafe", "collecting", None)
            send.assert_not_called()
            with self.assertLogs(jobs.LOG, "WARNING"):
                jobs.job(self.config, "math", "sync")
            publish.assert_called_once()
            self.assertEqual(send.call_count, 2)
            self.assertIn(b"imported", send.call_args.kwargs["input"])

    def test_commands(self):
        with patch.object(jobs, "dispatch") as dispatch, patch.object(update_database, "schedule") as schedule:
            for action in ("collect", "verify", "sync", "run", "status"):
                with patch.object(sys, "argv", ["worker", action, "--all"]):
                    update_database.main()
                    self.assertEqual(dispatch.call_args.args[1:], (jobs.SUBJECTS, action))
            with patch.object(sys, "argv", ["worker", "schedule", "--all"]):
                update_database.main()
                self.assertEqual(schedule.call_args.args[1], jobs.SUBJECTS)
            with patch.object(sys, "argv", ["worker", "collect", "bio"]):
                update_database.main()
                self.assertEqual(dispatch.call_args.args[1:], (("bio",), "collect"))

    def test_scheduled_subset_has_no_effect_on_explicit_manual_jobs(self):
        with patch.dict(os.environ, FACULTY_SCHEDULE_SUBJECTS="cs,Math,cs"), \
                patch.object(jobs, "dispatch") as dispatch, patch.object(update_database, "schedule") as schedule:
            with patch.object(sys, "argv", ["worker", "schedule", "--all"]):
                update_database.main()
                self.assertEqual(schedule.call_args.args[1], ("cs", "math"))
                for invalid in ("cs,unknown", " , "):
                    os.environ["FACULTY_SCHEDULE_SUBJECTS"] = invalid
                    with self.assertRaises(ValueError):
                        update_database.main()
            with patch.object(sys, "argv", ["worker", "collect", "bio"]):
                update_database.main()
                self.assertEqual(dispatch.call_args.args[1:], (("bio",), "collect"))

    def test_due_schedule_dispatches_all_even_if_one_fails(self):
        history = self.root / "history"
        writejson(history / "database-update.json", {"schedule_active_since": "2020-01-01T00:00:00+08:00"})
        config = dict(self.config, history_dir=history, schedule={"time": "23:59"})
        with patch.object(update_database, "update") as cs, \
                patch.object(jobs, "job", side_effect=[ValueError(), None, None]) as job, \
                patch.object(update_database.time, "sleep", side_effect=StopIteration), \
                self.assertLogs(update_database.LOG, "ERROR"), self.assertRaises(StopIteration):
            update_database.schedule(config, jobs.SUBJECTS)
        self.assertEqual(cs.call_count, 2)
        self.assertEqual([call.args[1] for call in job.call_args_list], list(jobs.SUBJECTS[1:]))
        self.assertTrue(all(call.kwargs["cycle"] for call in job.call_args_list))

    def test_per_subject_mysql_account_and_tls(self):
        with patch.dict(os.environ, dict(MYSQL_USER="default", MYSQL_PASSWORD="common",
                                         BIO_MYSQL_USER="biowriter", BIO_MYSQL_PASSWORD="bio"), clear=True):
            command, env = jobs.mysql("bio")
            self.assertIn("--ssl-mode=REQUIRED", command)
            self.assertIn("--user=biowriter", command)
            self.assertEqual(env["MYSQL_PWD"], "bio")
            self.assertEqual(jobs.mysql("math")[1]["MYSQL_PWD"], "common")

    def test_all_continues_on_failure_and_exits_nonzero(self):
        with patch.object(jobs, "job", side_effect=[ValueError(), None, None, None]) as job, \
                self.assertLogs(jobs.LOG, "ERROR"), self.assertRaisesRegex(SystemExit, "cs"):
            jobs.dispatch(self.config, jobs.SUBJECTS, "collect")
        self.assertEqual([call.args[1] for call in job.call_args_list], list(jobs.SUBJECTS))

    def test_separate_manual_and_scheduled_batches_and_pending_retry(self):
        day = date(2026, 12, 23)
        with patch.object(jobs, "collect") as collect, patch.object(jobs, "validate", return_value=(1, {})), \
                patch.object(jobs, "publish", side_effect=[OSError(), None, None, None]) as publish:
            jobs.job(self.config, "math", "collect")
            jobs.job(self.config, "math", "verify")
            publish.assert_not_called()
            with self.assertRaises(OSError), self.assertLogs(jobs.LOG, "ERROR"):
                jobs.job(self.config, "math", "run", cycle=day, interval=7)
            schedule = self.root / "jobs/math/schedule.json"
            manual = self.root / "jobs/math/manual.json"
            self.assertEqual(jobs.read(schedule)["phase"], "pending")
            self.assertNotEqual(jobs.read(schedule)["batch"], jobs.read(manual)["batch"])
            jobs.job(self.config, "math", "run", cycle=day, interval=7)
            self.assertEqual(jobs.read(schedule)["phase"], "imported")
            jobs.job(self.config, "math", "run", cycle=day + timedelta(days=6), interval=7)
            self.assertEqual(collect.call_count, 2)
            jobs.job(self.config, "math", "sync")
            jobs.job(self.config, "math", "run", cycle=day + timedelta(days=7), interval=7)
            self.assertEqual(collect.call_count, 3)
            self.assertEqual(publish.call_count, 4)

    def test_maintenance_restart_retries_pending_only(self):
        day = date(2026, 12, 23)
        with patch.object(jobs, "collect") as collect, patch.object(jobs, "validate", return_value=(1, {})), \
                patch.object(jobs, "publish", side_effect=[OSError(), None]) as publish:
            jobs.job(self.config, "bio", "run", cycle=day, pending_only=True)
            self.assertFalse((self.root / "jobs/bio/schedule.json").exists())
            with self.assertRaises(OSError), self.assertLogs(jobs.LOG, "ERROR"):
                jobs.job(self.config, "math", "run", cycle=day)
            jobs.job(self.config, "math", "run", cycle=day, pending_only=True)
            jobs.job(self.config, "math", "run", cycle=day + timedelta(days=8), pending_only=True)
            self.assertEqual(jobs.read(self.root / "jobs/math/schedule.json")["phase"], "imported")
            self.assertEqual(collect.call_count, 1)
            self.assertEqual(publish.call_count, 2)

    def test_failed_collection_and_invalid_data_cannot_import(self):
        with patch.object(jobs, "collect") as collect, patch.object(jobs, "publish") as publish:
            with self.assertRaises(ValueError):
                jobs.job(self.config, "bio", "run")
            collect.side_effect = OSError()
            with self.assertRaises(OSError):
                jobs.job(self.config, "bio", "collect")
            with self.assertRaisesRegex(ValueError, "No completed"):
                jobs.job(self.config, "bio", "sync")
            publish.assert_not_called()

    def test_resume_biology_retries_only_failed_directories(self):
        directory = self.root / "directory-test"
        report = {key: 1 for key in jobs.RULES}
        report["harvard"] = {"error": "timeout"}
        writejson(directory / "report.json", report)
        for key in jobs.RULES.keys() - {"harvard"}:
            writejson(directory / (key + ".jsonl"), {})
        calls = []

        def fetch(key, url):
            calls.append(key)
            return b"page"

        with patch.object(directory_index, "extract", return_value=[]):
            directory_index.run(directory, fetch, resume=True)
        with self.assertRaisesRegex(ValueError, "failed: harvard"):
            jobs.check_directories(directory)
        with patch.object(directory_index, "extract", return_value=[{"name": "Example"}]):
            directory_index.run(directory, fetch, resume=True)
        self.assertEqual(calls, ["harvard", "harvard"])
        self.assertEqual(jobs.check_directories(directory)["harvard"], 1)

    def test_resume_bio_keeps_batch_and_checks_before_sync(self):
        base = jobs.workspace(self.config, "bio")
        batch = "20261226-113028-1f91f8dd"
        root = base / batch
        writejson(base / "manual.json", {"phase": "collection_failed", "batch": batch})
        writejson(root / "pilot/coverage.json", {})
        directory = root / "directory-test"
        writejson(directory / "report.json", {})
        with patch.object(jobs.subprocess, "run") as run, patch.object(jobs, "publish") as publish:
            with self.assertRaisesRegex(ValueError, "Missing biology directories"):
                jobs.job(self.config, "bio", "resume")
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][-3:], ["biology.directory_index", "--resume", directory])
            self.assertEqual(jobs.read(base / "manual.json")["phase"], "collection_failed")
            with patch.object(jobs, "check_directories"), patch.object(jobs, "validate", return_value=(1, {})):
                jobs.job(self.config, "bio", "resume")
            self.assertIn("biology.profiles", run.call_args.args[0])
            self.assertEqual(jobs.read(base / "manual.json"), {"phase": "verified", "batch": batch})
            publish.assert_not_called()

    def test_biology_full_gate(self):
        pilot = self.root / "pilot"
        full = self.root / "profiles/full"
        directory = self.root / "directory-test"
        test_bio.write_pilot_batch(pilot)
        test_bio.write_profiles_batch(full)
        writejson(directory / "report.json", {"uw": 1})
        writejson(directory / "uw.jsonl", {})
        c = jobs.read(pilot / "coverage.json")
        c.update(limit_per_school=None)
        c["schools"][0].update(directory_unique=1, sample_limited=False)
        writejson(pilot / "coverage.json", c)
        m = jobs.read(full / "manifest.json")
        m["counts"]["uw"].update(downloaded=1, title=1, research_any=1)
        writejson(full / "manifest.json", m)
        with self.assertRaises(ValueError):
            jobs.load_bio(self.root)
        with patch.object(jobs, "RULES", {"uw"}), patch.object(jobs, "SOURCES", {"stanford"}):
            sid, rows = jobs.load_bio(self.root)
            self.assertNotIn("Accepting students", str(rows))
            self.assertEqual(sid, jobs.import_bio.load(full, pilot.rename(self.root / "other"))[0])
            for change in (dict(stage="pilot"), dict(schools=[]), dict(counts={"uw": dict(
                    requested=1, matched=0, downloaded=1, title=0, research_any=0)})):
                writejson(full / "manifest.json", {**m, **change})
                with self.assertRaises(ValueError):
                    jobs.load_bio(self.root)

    def test_bio_sync_retains_only_failed_school(self):
        pilot = self.root / "pilot"
        full = self.root / "profiles/full"
        directory = self.root / "directory-test"
        test_bio.write_pilot_batch(pilot)
        coverage = jobs.read(pilot / "coverage.json")
        coverage.update(limit_per_school=None)
        coverage["schools"][0].update(directory_unique=1, sample_limited=False)
        writejson(pilot / "coverage.json", coverage)
        test_bio.write_profiles_batch(full)
        manifest = jobs.read(full / "manifest.json")
        manifest["counts"]["uw"].update(downloaded=1, title=1, research_any=1)
        writejson(full / "manifest.json", manifest)
        writejson(directory / "report.json", {"uw": 1})
        writejson(directory / "uw.jsonl", {})
        writejson(self.root / "profiles/cache/uw/paused.txt", "HTTP 403")
        person = jobs.read(full / "uw/faculty.jsonl")
        person["name"] = "Retained Name"
        papers = list(jobs.import_bio.read_jsonl(full / "uw/publications.jsonl"))
        history = [[["snapshot", {"batches": [{"schools": ["uw"], "observed_on": "2026-12-01"}]}]],
                   [person], papers, [{"url": None, "rotation_policy": None}]]
        with patch.object(jobs, "RULES", {"uw"}), patch.object(jobs, "SOURCES", {"stanford"}), \
                patch.object(jobs, "mysql", side_effect=lambda _: (["mysql"], {})) as mysql, \
                patch.object(subprocess, "check_output") as query:
            with self.assertRaises(ValueError):
                jobs.validate("bio", self.root)
            mysql.assert_not_called()
            query.return_value = b""
            with self.assertRaisesRegex(ValueError, "No previous"):
                jobs.validate("bio", self.root, retain=True)
            query.side_effect = [b"\n".join(json.dumps(row).encode() for row in group)
                                 for group in history] * 2
            data, audit = jobs.validate("bio", self.root, retain=True)
            self.assertEqual(audit["retainedSchools"], ["uw"])
            self.assertEqual(audit["schools"]["uw"]["attributions"], len(papers))
            self.assertEqual(audit["rows"]["faculty"], 2)
            self.assertIn("Retained Name", str(data))
            self.assertIn("2026-12-01", str(data))
            self.assertEqual(data, jobs.load_bio(self.root, retain=True))

    @unittest.skipUnless(os.getenv("MYSQL_TEST_COMMAND"), "requires disposable MySQL")
    def test_all_importers_same_database(self):
        command = json.loads(os.environ["MYSQL_TEST_COMMAND"])
        name = "jobs_" + uuid4().hex
        self.addCleanup(subprocess.run, command + ["-e", "DROP DATABASE IF EXISTS " + name], check=True)
        test_snapshot_merge.import_to_mysql(command, name)
        for subject in ("math", "micro", "bio"):
            sql = (test_bio.ROOT / f"{subject}_schema.sql").read_bytes()
            subprocess.run(command + [name], input=sql, check=True)
        pilot = self.root / "pilot"
        test_bio.write_pilot_batch(pilot)
        test_micro.fixture(self.root)
        samples = {
            "cs": test_snapshot_merge.SnapshotMergeTest().snapshot("2026-12-23"),
            "math": test_math_release.sample(),
            "microelectronics": jobs.import_micro.load(self.root),
            "bio": jobs.import_bio.load(pilot),
        }
        with patch.object(jobs, "mysql", return_value=(command, os.environ.copy())), \
                patch.dict(os.environ, MYSQL_DATABASE=name):
            for subject, data in samples.items():
                for _ in range(2):
                    jobs.publish(subject, data)
        for table in ("faculty_snapshots", "math_snapshots", "micro_snapshots", "bio_snapshots"):
            count = subprocess.check_output(command + [name, "-NBe", "SELECT COUNT(*) FROM " + table])
            self.assertEqual(count.strip(), b"1")
