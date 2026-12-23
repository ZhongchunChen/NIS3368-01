"""Run verified faculty refreshes and merge the resulting releases into MySQL."""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from database.init_mysql import import_to_mysql, load_snapshot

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
    report=release/"质量监控.json"
    if report.is_file() and json.loads(report.read_bytes()).get("critical"):
        raise ValueError(f"Coverage gate blocked automatic MySQL import. Review {report}")
    database = os.environ.get("MYSQL_DATABASE", "jiaoliu")
    user = os.environ.get("MYSQL_USER", "jiaoliu")
    host = os.environ.get("MYSQL_HOST", "mysql")
    port = os.environ.get("MYSQL_PORT", "3306")
    command = [
        os.environ.get("MYSQL_CLIENT", "mysql"), "--no-defaults",
        "--default-character-set=utf8mb4", "--binary-mode", "--connect-timeout=10",
        "--protocol=TCP", "--ssl-mode=REQUIRED", f"--host={host}", f"--port={port}", f"--user={user}",
    ]
    env = {**os.environ, "MYSQL_PWD": os.environ["MYSQL_PASSWORD"]}
    snapshot = load_snapshot(release / TITLE)
    import_to_mysql(command, database, snapshot, initialize_schema=False, env=env)
    day, _, _, rows = snapshot
    LOG.info(
        "Merged snapshot %s (%d schools, %d faculty, %d publications, %d author-work links)",
        day, len(rows["schools"]), len(rows["faculty"]), len(rows["publications"]),
        len(rows["faculty_publications"]),
    )


def checked_source(release):
    report = release / "质量监控.json"
    if not report.is_file() or json.loads(report.read_bytes()).get("critical") is not False:
        raise ValueError("missing or failed coverage gate")
    return release / TITLE


def publish_pending(release, state, journal, *, force=False, strict=False):
    if not release or not os.getenv("V2_PUBLISH_TOKEN"):
        return
    marker = [release.name, os.environ["EMBEDDING_MODEL"]]
    if not force and state.get("published") == marker and state.get("retry_marker") != marker:
        return
    if not force and state.get("retry_marker") == marker and state.get("retry_publish_at", 0) > time.time():
        return
    from .publish import publish
    try:
        key = publish(checked_source(release))
    except Exception as exc:
        state["retry_marker"] = marker
        state["retry_publish_at"] = int(time.time()) + RETRY_SECONDS
        writejson(journal, state)
        LOG.error("V2 publication failed (%s), keeping previous release", type(exc).__name__)
        if strict:
            raise
        return
    state.update(published=marker, release_id=key)
    state.pop("retry_publish_at", None)
    state.pop("retry_marker", None)
    writejson(journal, state)


def update(config, *, cycle=None, sync_only=False, force=False, strict=False):
    history = config["history_dir"]
    journal = history / "database-update.json"
    with locked(history / ".database-update.lock"):
        state = read_state(journal)
        release = latest_release(history)
        pending = state.get("pending")
        # A published but uncommitted release survives process and MySQL failures.
        if release and (force or release.name != state.get("imported")):
            merge_release(release)
            state["imported"] = release.name
            if pending and release.name == pending["version"]:
                if pending["cycle"]:
                    state["completed_cycle"] = pending["cycle"]
                state.pop("pending")
                if pending["cycle"] == cycle and not sync_only:
                    writejson(journal, state)
                    publish_pending(release, state, journal, strict=strict)
                    return
            writejson(journal, state)

        if sync_only:
            publish_pending(release, state, journal, force=force, strict=strict)
            if force and release is None:
                raise ValueError("No verified faculty release is available to import.")
            return
        if cycle and state.get("completed_cycle", "") >= cycle:
            return

        def record_start(version):
            state["pending"] = {"cycle": cycle, "version": version}
            writejson(journal, state)

        result = run(config, on_start=record_start)
        release = Path(result["release"])
        merge_release(release)
        state["imported"] = release.name
        state.pop("pending")
        if cycle:
            state["completed_cycle"] = cycle
        writejson(journal, state)
        publish_pending(release, state, journal, strict=strict)


def daily_window(now, start_time):
    today = datetime.combine(now.date(), start_time, tzinfo=now.tzinfo)
    if now < today:
        return today - timedelta(days=1), today
    return today, today + timedelta(days=1)


def schedule(config):
    zone = ZoneInfo(config["timezone"])
    start_time = datetime.strptime(config["schedule"]["time"], "%H:%M").time()
    history = config["history_dir"]
    journal = history / "database-update.json"
    with locked(history / ".database-update.lock"):
        state = read_state(journal)
        if "schedule_active_since" not in state:
            state["schedule_active_since"] = datetime.now(zone).isoformat()
            writejson(journal, state)
        active_since = datetime.fromisoformat(state["schedule_active_since"])
    now = datetime.now(zone)
    _, upcoming = daily_window(now, start_time)
    LOG.info("Daily MySQL update at %s %s. Next scheduled time: %s", start_time.strftime("%H:%M"), zone, upcoming.isoformat())
    while True:
        try:
            update(config, sync_only=True)
            now = datetime.now(zone)
            due, upcoming = daily_window(now, start_time)
            if due >= active_since:
                update(config, cycle=due.date().isoformat())
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError):
            LOG.exception("Faculty update failed. Retrying in %d seconds", RETRY_SECONDS)
            time.sleep(RETRY_SECONDS)
            continue
        time.sleep(max(0.1, min(60, (upcoming - datetime.now(zone)).total_seconds())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CODE / "settings.json")
    parser.add_argument("command", choices=("schedule", "run", "sync"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = settings(args.config.resolve())
    if args.command == "schedule":
        schedule(config)
    else:
        syncing = args.command == "sync"
        update(config, sync_only=syncing, force=syncing, strict=True)


if __name__ == "__main__":
    main()
