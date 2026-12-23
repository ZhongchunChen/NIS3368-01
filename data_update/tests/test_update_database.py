"""Cover the daily boundary and retrying a published release after MySQL failure."""

import os
from datetime import datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import call, patch
from zoneinfo import ZoneInfo

from data_update.update_database import daily_window, read_state, schedule, update


class DatabaseUpdate(TestCase):
    def test_daily_window_at_2359_shanghai(self):
        zone = ZoneInfo("Asia/Shanghai")
        scheduled = time(23, 59)
        before = datetime(2026, 12, 11, 23, 58, 59, tzinfo=zone)
        due, upcoming = daily_window(before, scheduled)
        self.assertEqual(due.isoformat(), "2026-12-10T23:59:00+08:00")
        self.assertEqual(upcoming.isoformat(), "2026-12-11T23:59:00+08:00")
        self.assertEqual(daily_window(upcoming, scheduled)[0], upcoming)
        self.assertEqual(daily_window(datetime(2026, 12, 12, tzinfo=zone), scheduled)[0], upcoming)

    def test_scheduler_dispatches_only_after_the_daily_boundary(self):
        class StopSchedule(Exception):
            pass

        zone = ZoneInfo("Asia/Shanghai")
        before = datetime(2026, 12, 11, 23, 58, 59, tzinfo=zone)
        boundary = datetime(2026, 12, 11, 23, 59, tzinfo=zone)
        with (
            TemporaryDirectory() as directory,
            patch("data_update.update_database.datetime", wraps=datetime) as clock,
        ):
            config = {"history_dir": Path(directory), "schedule": {"time": "23:59"}, "timezone": zone.key}
            clock.now.side_effect = [before, before, before, before, boundary, boundary]
            with (
                patch("data_update.update_database.update") as dispatch,
                patch("data_update.update_database.time.sleep", side_effect=[None, StopSchedule]) as wait,
            ):
                with self.assertRaises(StopSchedule):
                    schedule(config)
            self.assertEqual(wait.call_args_list, [call(1), call(60)])
            self.assertEqual(dispatch.call_args_list, [
                call(config, sync_only=True), call(config, sync_only=True), call(config, cycle="2026-12-11"),
            ])

    def test_mysql_failure_retries_the_verified_release_without_crawling_again(self):
        with TemporaryDirectory() as directory:
            history = Path(directory).resolve()
            release = history / "versions" / "verified"
            config = {"history_dir": history}
            cycle = "2026-12-11"

            def crawl(_, *, on_start):
                on_start(release.name)
                release.mkdir(parents=True)
                (history / "latest").symlink_to(release.relative_to(history))
                return {"release": str(release)}

            with (
                patch("data_update.update_database.run", side_effect=crawl) as crawler,
                patch("data_update.update_database.merge_release", side_effect=[OSError("unavailable"), None]) as merge,
            ):
                with self.assertRaises(OSError):
                    update(config, cycle=cycle)
                self.assertEqual(read_state(history / "database-update.json")["pending"]["cycle"], cycle)
                update(config, sync_only=True)
                update(config, cycle=cycle)
                crawler.assert_called_once()
                self.assertEqual(crawler.call_args.args, (config,))
                self.assertEqual([call.args for call in merge.call_args_list], [(release,), (release,)])
                journal = read_state(history / "database-update.json")
                self.assertEqual(journal["completed_cycle"], cycle)
                self.assertEqual(journal["imported"], release.name)
                self.assertNotIn("pending", journal)

    @patch.dict(os.environ, V2_PUBLISH_TOKEN="x"*32, EMBEDDING_MODEL="offline")
    def test_catch_up_already_imported_and_retry_without_reimport(self):
        with TemporaryDirectory() as tmp:
            history = Path(tmp)
            release = history / "versions" / "new"
            release.mkdir(parents=True)
            (history / "latest").symlink_to(release)
            journal = history / "database-update.json"
            journal.write_text('{"imported":"new"}')
            config = {"history_dir": history}
            (release / "质量监控.json").write_text('{"critical":false}')
            with (patch("data_update.update_database.merge_release") as merge,
                  patch("data_update.publish.publish", side_effect=[RuntimeError(), "a"*32]) as publish,
                  patch("data_update.update_database.time.time", return_value=1000) as clock):
                update(config, sync_only=True)
                update(config, sync_only=True)
                publish.assert_called_once()
                self.assertNotIn("published", read_state(journal))
                clock.return_value = 1301
                update(config, sync_only=True)
                update(config, sync_only=True)
                self.assertEqual(publish.call_count, 2)
                self.assertEqual(read_state(journal)["release_id"], "a"*32)
                merge.assert_not_called()

    @patch.dict(os.environ, V2_PUBLISH_TOKEN="x"*32, EMBEDDING_MODEL="offline")
    def test_coverage_gate_prevents_publication(self):
        from data_update.update_database import publish_pending
        with TemporaryDirectory() as tmp, patch("data_update.publish.publish") as publish:
            folder = Path(tmp)
            (folder / "质量监控.json").write_text('{"critical":true}')
            with self.assertRaises(ValueError):
                publish_pending(folder, {}, folder / "state", strict=True)
            publish.assert_not_called()

    def test_cs_never_replaces_joint_or_newer_release(self):
        from data_update.publish import publish
        with (patch.dict(os.environ, EMBEDDING_MODEL="offline"),
              patch("data_update.publish.build", return_value={"snapshotDate": "2026-12-07"}),
              patch("data_update.publish.sql") as sql,
              patch("data_update.publish.index_release") as index):
            for version, day in [("multi-v2.1", "unknown"), ("cs-v2.0", "2026-12-08")]:
                sql.return_value = "a"*32 + "\t" + version + "\t" + day
                with self.assertRaisesRegex(ValueError, "refusing"):
                    publish(None)
            index.assert_not_called()
