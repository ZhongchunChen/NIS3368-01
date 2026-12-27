"""Run verified faculty refreshes and merge the resulting releases into MySQL."""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from database.init_mysql import load_snapshot

from . import jobs, rankings
from .subjects import scheduled
from .cs30.engine import CODE, TITLE
from .cs30.net import writejson
from .cs30.runner import locked, run, settings

LOG = logging.getLogger(__name__)
RETRY_SECONDS = 300


def read_state(path):
    return json.loads(path.read_text()) if path.exists() else {}


def latest_release(history):
    latest = history / "latest"
    if not latest.is_symlink() and not latest.exists():
        return None
    release = latest.resolve(strict=True)
    if not latest.is_symlink() or release.parent != (history / "versions").resolve():
        raise ValueError(f"Invalid release pointer: {latest}")
    return release


def merge_release(release):
    report = release / "质量监控.json"
    if report.is_file() and json.loads(report.read_bytes()).get("critical"):
        raise ValueError(f"Coverage gate blocked automatic MySQL import. Review {report}")
    snapshot = load_snapshot(release / TITLE)
    jobs.publish("cs", snapshot)
    day, _, _, rows = snapshot
    LOG.info(
        "Merged snapshot %s (%d schools, %d faculty, %d publications, %d author-work links)",
        day, len(rows["schools"]), len(rows["faculty"]), len(rows["publications"]),
        len(rows["faculty_publications"]),
    )


def monitored_merge(release, cycle):
    jobs.record_event("cs", release.name, "pending", cycle)
    try:
        merge_release(release)
    except Exception:
        jobs.record_event("cs", release.name, "import_failed", cycle)
        raise
    jobs.record_event("cs", release.name, "imported", cycle)


def update(config, *, cycle=None, sync_only=False, force=False):
    history = config["history_dir"]
    journal = history / "database-update.json"
    with locked(jobs.workspace(config, "cs") / ".lock"), locked(history / ".database-update.lock"):
        state = read_state(journal)
        release = latest_release(history)
        pending = state.get("pending")
        # A published but uncommitted release survives process and MySQL failures.
        if release and (force or release.name != state.get("imported")):
            monitored_merge(release, cycle or (pending or {}).get("cycle"))
            state["imported"] = release.name
            if pending and release.name == pending["version"]:
                if pending["cycle"]:
                    state["completed_cycle"] = pending["cycle"]
                state.pop("pending")
                if pending["cycle"] == cycle and not sync_only:
                    writejson(journal, state)
                    return
            writejson(journal, state)

        if sync_only:
            if force and release is None:
                raise ValueError("No verified faculty release is available to import.")
            return
        if cycle and state.get("completed_cycle", "") >= cycle:
            return

        started = None

        def record_start(version):
            nonlocal started
            state["pending"] = {"cycle": cycle, "version": version}
            writejson(journal, state)
            started = version
            jobs.record_event("cs", version, "collecting", cycle)
            monitors.enter_context(jobs.collection_heartbeat("cs", version, cycle))

        try:
            with ExitStack() as monitors:
                result = run(config, on_start=record_start)
        except (Exception, KeyboardInterrupt, SystemExit) as exc:
            if started:
                phase = "collection_failed" if isinstance(exc, Exception) else "collection_interrupted"
                jobs.record_event("cs", started, phase, cycle)
            raise
        release = Path(result["release"])
        monitored_merge(release, cycle)
        state["imported"] = release.name
        state.pop("pending")
        if cycle:
            state["completed_cycle"] = cycle
        writejson(journal, state)


def daily_window(now, start_time):
    today = datetime.combine(now.date(), start_time, tzinfo=now.tzinfo)
    if now < today:
        return today - timedelta(days=1), today
    return today, today + timedelta(days=1)


def schedule(config, subjects=("cs",), *, skip_missed=False):
    zone = ZoneInfo(config["timezone"])
    start_time = datetime.strptime(os.getenv("FACULTY_SCHEDULE_TIME", config["schedule"]["time"]), "%H:%M").time()
    interval = int(os.getenv("FACULTY_INTERVAL_DAYS", "7"))
    if interval < 1:
        raise ValueError("FACULTY_INTERVAL_DAYS must be positive")
    history = config["history_dir"]
    journal = history / "database-update.json"
    with locked(history / ".database-update.lock"):
        state = read_state(journal)
        if "schedule_active_since" not in state:
            state["schedule_active_since"] = datetime.now(zone).isoformat()
            writejson(journal, state)
        active_since = datetime.fromisoformat(state["schedule_active_since"])
    started = datetime.now(zone)
    _, upcoming = daily_window(started, start_time)
    LOG.info("Daily MySQL update at %s %s. Next scheduled time: %s", start_time.strftime("%H:%M"), zone, upcoming.isoformat())
    LOG.info("Scheduled subjects: %s, non-CS interval: %d days", subjects, interval)
    while True:
        now = datetime.now(zone)
        due, upcoming = daily_window(now, start_time)
        # A maintenance restart can deliberately defer new upstream requests.
        # Never advance the journal or abandon a verified import waiting for SQL.
        defer = skip_missed and due < started
        failed = False
        for subject in subjects:
            try:
                if subject == "cs":
                    update(config, sync_only=True)
                    if due >= active_since and not defer:
                        update(config, cycle=due.date().isoformat())
                elif due >= active_since:
                    jobs.job(config, subject, "run", cycle=due.date(), interval=interval,
                             pending_only=defer)
            except Exception:
                LOG.exception("%s scheduled update failed", subject)
                failed = True
        if failed:
            time.sleep(RETRY_SECONDS)
        else:
            time.sleep(max(0.1, min(60, (upcoming - datetime.now(zone)).total_seconds())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CODE / "settings.json")
    parser.add_argument(
        "command",
        choices=("schedule", "run", "collect", "resume", "verify", "sync", "status",
                 "rankings-run", "rankings-poll", "rankings-publish"),
    )
    parser.add_argument("subject", nargs="?", choices=jobs.SUBJECTS)
    parser.add_argument("--all", action="store_true", help="Process all subjects sequentially (schedule honors FACULTY_SCHEDULE_SUBJECTS)")
    parser.add_argument("--skip-missed", action="store_true",
                        help="On schedule restart, retry pending imports but wait for the next window to crawl")
    parser.add_argument("--provider", help="Ranking provider for rankings-run")
    parser.add_argument("--discipline", choices=jobs.SUBJECTS, help="Discipline for rankings-run")
    parser.add_argument("--year", type=int, help="Edition year for rankings-run")
    parser.add_argument("--csv", type=Path, help="Optional CSV file for rankings-run (required for usnews_grad/qs_subject)")
    parser.add_argument("--publish", action="store_true", help="Immediately publish after staging in rankings-run")
    parser.add_argument("--release", help="Staged release_id for rankings-publish")
    args = parser.parse_args()
    if args.skip_missed and args.command != "schedule":
        parser.error("--skip-missed is only for schedule")

    class _JsonLogFormatter(logging.Formatter):
        def format(self, record: logging.LogRecord) -> str:
            payload: dict[str, object] = {
                "ts": datetime.fromtimestamp(record.created, tz=ZoneInfo("UTC")).isoformat(timespec="milliseconds"),
                "level": record.levelname,
                "service": "data-update",
                "msg": record.getMessage(),
            }
            if record.exc_info:
                payload["error_type"] = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
            return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    root_handler = logging.StreamHandler()
    root_handler.setFormatter(_JsonLogFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[root_handler], force=True)
    if args.command == "rankings-poll":
        result = rankings.poll_once()
        print(json.dumps(result or {"status": "idle"}, ensure_ascii=False))
        return
    if args.command == "rankings-publish":
        if not args.release:
            parser.error("rankings-publish requires --release")
        rankings.publish_release(args.release)
        return
    if args.command == "rankings-run":
        if not args.provider or not args.discipline or not args.year:
            parser.error("rankings-run requires --provider, --discipline, and --year")
        csv_text = args.csv.read_text(encoding="utf-8") if args.csv else None
        mode = "csv_import" if csv_text is not None else "collect"
        result = rankings.run_manual(
            args.provider, args.discipline, args.year,
            mode=mode, csv_text=csv_text, publish=args.publish,
        )
        print(json.dumps(result, ensure_ascii=False))
        return
    config = settings(args.config.resolve())
    if args.all and args.subject:
        parser.error("Choose one subject or --all")
    if args.command == "resume" and args.subject not in ("microelectronics", "bio"):
        parser.error("Specify resume microelectronics or resume bio for an interrupted manual collection")
    subjects = jobs.SUBJECTS if args.all or not args.subject else (args.subject,)
    if args.command == "schedule":
        schedule(config, subjects if args.subject else scheduled(os.environ), skip_missed=args.skip_missed)
    elif not args.all and not args.subject and args.command in ("run", "sync"):
        # Existing scripts use the incremental CS journal and latest release.
        syncing = args.command == "sync"
        update(config, sync_only=syncing, force=syncing)
    elif args.all or args.subject or args.command == "status":
        jobs.dispatch(config, subjects, args.command)
    else:
        parser.error("Specify a subject or --all")


if __name__ == "__main__":
    main()
