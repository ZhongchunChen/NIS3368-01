"""Collect and validate independent faculty batches. No database access until sync."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

from database import import_bio, import_micro
from database.init_mysql import import_to_mysql, load_snapshot

from .biology import passed, history
from .biology.directory_index import RULES
from .biology.sources import SOURCES
from .cs30 import discipline
from .cs30.engine import CODE, TITLE
from .cs30.net import writejson
from .cs30.runner import isolated, locked, run
from .cs30.verify import verify
from .math_pilot import database, pipeline
from .math_pilot.__main__ import collect_and_write
from .subjects import PREFIXES, SUBJECTS

LOG = logging.getLogger(__name__)


def read(path):
    return json.loads(path.read_bytes())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def single(root, pattern):
    matches = list(root.glob(pattern))
    require(len(matches) == 1, f"Expected exactly one {pattern} under {root}")
    return matches[0]


def collect_bio(root, *, resume=False):
    def invoke(module, *args):
        subprocess.run([sys.executable, "-u", "-m", module, *args], cwd=CODE, check=True,
                       env={**os.environ, "JIAOLIU_BIO_OUTPUT": str(root)})

    if resume:
        single(root, "*/coverage.json")
        directory = single(root, "directory-*")
        require(directory.is_dir() and not directory.is_symlink(), "Invalid directory batch")
        invoke("biology.directory_index", "--resume", directory)
    else:
        invoke("biology", "--all-profiles")
        invoke("biology.directory_index")
    directory = single(root, "directory-*")
    check_directories(directory, allow_failed=True)
    invoke("biology.profiles", "--directory", directory, "--batch", root / "profiles", "--full")


def check_directories(directory, *, allow_failed=False):
    report = read(directory / "report.json")
    require(set(report) == set(RULES), "Missing biology directories")
    for key, count in report.items():
        if allow_failed and isinstance(count, dict) and count.get("error"):
            require(not (directory / f"{key}.jsonl").exists(), f"Unexpected failed directory data: {key}")
            continue
        require(type(count) is int and count > 0, f"Biology directory failed: {key}")
        require(sum(1 for _ in import_bio.read_jsonl(directory / f"{key}.jsonl")) == count,
                f"Biology directory count mismatch: {key}")
    return report


def load_bio(root, *, retain=False):
    pilot = single(root, "*/coverage.json").parent
    full = root / "profiles/full"
    directories = check_directories(single(root, "directory-*"), allow_failed=retain)
    coverage = read(pilot / "coverage.json")
    reports = coverage["schools"]
    require(coverage["limit_per_school"] is None and "replayed_from" not in coverage
            and len(reports) == len(SOURCES) and {r["school_key"] for r in reports} == set(SOURCES),
            "Expected a full, live MIT/Stanford batch")
    expected, failed = {}, set()
    for r in reports:
        key = r["school_key"]
        if r["status"] in ("failed", "partial"):
            failed.add(key)
            continue
        require(r["status"] == "ok" and not r["sample_limited"] and r["sample_size"] == r["directory_unique"] > 0,
                f"Incomplete biology profiles: {key}")
        expected[key] = r["sample_size"]
    manifest = read(full / "manifest.json")
    schools = set(manifest["schools"])
    require(manifest["stage"] == "full" and schools <= set(RULES)
            and len(schools) == len(manifest["schools"]), "Invalid biology full manifest")
    for key, n in directories.items():
        if isinstance(n, dict):
            require(key not in schools, f"Unexpected full data for failed directory: {key}")
            failed.add(key)
            continue
        if key not in schools:
            require(retain, f"Missing biology school: {key}")
            pilot_stats = read(root / "profiles/pilot/manifest.json")["counts"][key]
            require(pilot_stats["requested"] == min(n, 20) and not passed(pilot_stats), f"Missing successful biology school: {key}")
            failed.add(key)
            continue
        stats = manifest["counts"][key]
        require(stats["requested"] == n and n >= stats["downloaded"] >= stats["matched"] >= 0,
                f"Biology counts inconsistent: {key}")
        if not passed(stats) or (root / "profiles/cache" / key / "paused.txt").exists():
            failed.add(key)
            continue
        expected[key] = stats["matched"]
    require(expected, "No fresh biology schools")
    if failed:
        require(retain, f"Biology schools require published history: {sorted(failed)}")
        command, env = mysql("bio")
        command.append("--database=" + os.getenv("MYSQL_DATABASE", "jiaoliu"))
        with TemporaryDirectory() as tmp:
            roots, counts = history.restore(command, env, failed, Path(tmp))
            expected.update(counts)
            sid, rows = import_bio.load(pilot, full, *roots,
                                        exclude_by_root={pilot: failed, full: failed})
        LOG.warning("Retained published biology schools: %s", sorted(failed))
    else:
        sid, rows = import_bio.load(pilot, full)
    actual = import_bio.audit(sid, rows)["schools"]
    require({k: v["faculty"] for k, v in actual.items()} == expected, "Biology roster mismatch")
    return sid, rows


def collect(config, subject, root):
    if subject == "cs":
        fresh = isolated(dict(config, history_dir=root))
        run(fresh)
    elif subject == "math":
        collect_and_write(SimpleNamespace(output=root, cache_dir=None, cache_hours=24,
                                         cache_only=False, publication_pages=100, profile_limit=10000))
    elif subject == "microelectronics":
        discipline.run(config, root / "export", CODE / "microelectronics_sources.json")
    elif subject == "bio":
        collect_bio(root)
    else:
        raise ValueError(subject)


def validate(subject, root, *, retain=False):
    if subject == "cs":
        release = single(root, "isolated/*/history/versions/*")
        verify(release)
        require(not read(release / "质量监控.json")["critical"], "Critical CS coverage loss")
        snapshot = load_snapshot(release / TITLE)
        return snapshot, {"date": str(snapshot[0]), "faculty": len(snapshot[3]["faculty"])}
    if subject == "math":
        payload = read(single(root, "snapshots/*/snapshot.json"))
        pipeline.check(payload)
        require(payload["works"] and {a["school_key"] for a in payload["appointments"]}
                == set(read(pipeline.SETTINGS)["schools"]), "Missing math schools or journal works")
        return payload, {"snapshotId": payload["snapshot_id"], **payload["quality"]["totals"],
                         "completeQueries": payload["quality"]["complete_publication_queries"]}
    if subject == "microelectronics":
        sid, rows = import_micro.load(root / "export/微电子导师库")
        require({key for key, _ in rows["schools"]} == set(read(CODE / "microelectronics_sources.json")),
                "Incomplete microelectronics school set")
        report = read(root / "export/微电子导师库/覆盖率.json")
        require(all(s["cards"] > 0 for s in report["schools"].values()),
                "Missing microelectronics directory cards")
        return (sid, rows), import_micro.audit(sid, rows)
    if subject == "bio":
        sid, rows = load_bio(root, retain=retain)
        summary = import_bio.audit(sid, rows)
        summary["retainedSchools"] = sorted(k for batch in json.loads(rows["snapshots"][0][2])
                                            if batch.get("stage") == "retained" for k in batch["schools"])
        return (sid, rows), summary
    raise ValueError(subject)


def mysql(subject):
    prefix = PREFIXES[subject] if subject != "cs" else None
    user = os.getenv(f"{prefix}_MYSQL_USER") if prefix else None
    password = os.environ[f"{prefix}_MYSQL_PASSWORD" if user else "MYSQL_PASSWORD"]
    ca = os.getenv("MYSQL_SSL_CA")
    tls = ["--ssl-mode=VERIFY_IDENTITY", "--ssl-ca=" + ca] if ca else ["--ssl-mode=REQUIRED"]
    command = [
        os.getenv("MYSQL_CLIENT", "mysql"), "--no-defaults", "--default-character-set=utf8mb4",
        "--binary-mode", "--connect-timeout=10", "--protocol=TCP", *tls,
        "--host=" + os.getenv("MYSQL_HOST", "mysql"), "--port=" + os.getenv("MYSQL_PORT", "3306"),
        "--user=" + (user or os.getenv("MYSQL_USER", "jiaoliu")),
    ]
    return command, {**os.environ, "MYSQL_PWD": password}


HEARTBEAT_SECONDS = 60
_INCOMPLETE = {"collecting", "collection_failed", "collection_interrupted"}
_PHASES = _INCOMPLETE | {"heartbeat", "collected", "invalid", "pending", "import_failed", "imported"}


def record_event(subject, batch, phase, scheduled):
    """Send only fixed event labels. Telemetry cannot change a publish decision."""
    if os.getenv("COLLECTION_METRICS", "").lower() != "true":
        return
    if (subject not in SUBJECTS or phase not in _PHASES
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", batch)):
        return
    try:
        command, env = mysql(subject)
        # Every string interpolated below is restricted to a fixed alphabet.
        sql = ("INSERT INTO ops_collection_events(discipline_id,batch,phase,scheduled) "
               f"VALUES('{subject}','{batch}','{phase}',{int(bool(scheduled))})")
        subprocess.run([*command, "--database=" + os.getenv("MYSQL_DATABASE", "jiaoliu")],
                       input=sql.encode(), env=env, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, timeout=5)
    except (KeyError, OSError, subprocess.SubprocessError):
        LOG.warning("collection telemetry unavailable for %s", subject)


@contextmanager
def collection_heartbeat(subject, batch, scheduled, *, online=True):
    """Keep long crawls visible. Always finish the last write before the next phase."""
    if not online or os.getenv("COLLECTION_METRICS", "").lower() != "true":
        yield
        return
    stopped = Event()

    def pulse():
        while not stopped.wait(HEARTBEAT_SECONDS):
            record_event(subject, batch, "heartbeat", scheduled)

    thread = Thread(target=pulse, name=f"{subject}-heartbeat", daemon=True)
    try:
        thread.start()
    except RuntimeError:
        LOG.warning("could not start collection heartbeat for %s", subject)
        yield
        return
    try:
        yield
    finally:
        stopped.set()
        thread.join()


def publish(subject, data):
    command, env = mysql(subject)
    name = os.getenv("MYSQL_DATABASE", "jiaoliu")
    if subject == "cs":
        import_to_mysql(command, name, data, initialize_schema=False, env=env)
        return
    command = [*command, "--database=" + name]
    if subject == "math":
        database.publish_snapshot(command, env, data)
        return
    importer = {"bio": import_bio, "microelectronics": import_micro}[subject]
    importer.insert(command, *data, env=env)
    importer.verify(command, *data, env=env)


def workspace(config, subject):
    parent = config["data_parent"] if "data_parent" in config else config["history_dir"]
    return parent / "jobs" / subject


def job(config, subject, action, *, cycle=None, interval=1, pending_only=False):
    """Separate scheduled batches from manual ones. A failed attempt never selects an older batch."""
    base = workspace(config, subject)
    journal = base / ("schedule.json" if cycle else "manual.json")
    with locked(base / ".lock"):
        state = read(journal) if journal.exists() else {}
        if cycle:
            if state.get("phase") in ("collected", "pending"):
                action = "sync"
            elif pending_only:
                return
            elif state.get("cycle"):
                elapsed = (cycle - datetime.fromisoformat(state["cycle"]).date()).days
                if elapsed < (interval if state["phase"] == "imported" else 1):
                    return

        def checkpoint():
            writejson(journal, state)
            # Offline collect and verify commands must never contact MySQL.
            if action in ("run", "sync"):
                record_event(subject, state["batch"], state["phase"], cycle)

        if action == "resume":
            require(subject in ("microelectronics", "bio") and not cycle
                    and state.get("phase") in _INCOMPLETE
                    and re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{8}", state.get("batch", "")),
                    "Expected an interrupted manual microelectronics or biology batch")
            root = base / state["batch"]
            require(root.resolve().parent == base.resolve() and not root.is_symlink()
                    and not (root / "verified.json").exists(), "Invalid interrupted batch")
        elif action in ("collect", "run"):
            batch = datetime.now(ZoneInfo(config["timezone"])).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
            state = {"batch": batch, "phase": "collecting", "cycle": cycle.isoformat() if cycle else None}
            root = base / batch
            root.mkdir()
        if action in ("collect", "run", "resume"):
            state["phase"] = "collecting"
            checkpoint()
            LOG.info("%s collecting in %s", subject, root)
            try:
                with collection_heartbeat(subject, state["batch"], cycle, online=action == "run"):
                    if action == "resume" and subject == "bio":
                        collect_bio(root, resume=True)
                    elif action == "resume":
                        discipline.run(config, root / "export", CODE / "microelectronics_sources.json", resume=True)
                    else:
                        collect(config, subject, root)
            except (Exception, KeyboardInterrupt, SystemExit) as exc:
                state["phase"] = "collection_failed" if isinstance(exc, Exception) else "collection_interrupted"
                checkpoint()
                raise
            state["phase"] = "collected"
            checkpoint()
        else:
            require(state and state["phase"] not in _INCOMPLETE,
                    f"No completed {subject} batch in {journal}")
            root = base / state["batch"]
            require(root.resolve().parent == base.resolve() and not root.is_symlink(), "Invalid batch path")
        try:
            if subject == "bio" and action in ("run", "sync"):
                data, summary = validate(subject, root, retain=True)
            else:
                data, summary = validate(subject, root)
        except Exception:
            state["phase"] = "invalid"
            checkpoint()
            raise
        writejson(root / "verified.json", summary)
        LOG.info("%s verified %s", subject, root)
        if action in ("run", "sync"):
            state["phase"] = "pending"
            checkpoint()
            try:
                publish(subject, data)
            except Exception:
                record_event(subject, state["batch"], "import_failed", cycle)
                LOG.error("Import pending for %s at %s", subject, root)
                raise
            state["phase"] = "imported"
        elif state["phase"] != "imported":
            state["phase"] = "verified"
        checkpoint()
        LOG.info("%s %s %s", subject, state["phase"], state["batch"])


def dispatch(config, subjects, action):
    failures = []
    for subject in subjects:
        try:
            if action == "status":
                base = workspace(config, subject)
                scheduled = (config["history_dir"] / "database-update.json"
                             if subject == "cs" else base / "schedule.json")
                for path in (base / "manual.json", scheduled):
                    print(subject, path.name, read(path) if path.exists() else "idle")
            else:
                job(config, subject, action)
        except Exception:
            LOG.exception("%s %s failed", subject, action)
            failures.append(subject)
    if failures:
        raise SystemExit("Failed: " + ", ".join(failures))
