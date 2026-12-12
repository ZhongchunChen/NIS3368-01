"""One refresh transaction. Only a verified version becomes current."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import directories, engine, enrichment, michigan, programs, release
from .bootstrap import initial_state
from .compatibility import compatibility
from .net import Client, writejson
from .verify import verify


def settings(path):
    s = json.loads(path.read_bytes())
    for key in ("data_parent", "history_dir", "cache_dir"):
        s[key] = (path.parent / Path(s[key]).expanduser()).resolve()
    ZoneInfo(s["timezone"])
    if (
        not 1 <= int(s["workers"]) <= 64
        or float(s["per_host_interval_seconds"]) < 0
        or float(s["http_timeout_seconds"]) <= 0
    ):
        raise ValueError("Check worker count, request interval and timeout settings")
    return s


@contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as out:
        try:
            fcntl.flock(out, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"A refresh job already holds the lock at {path}") from None
        try:
            yield
        finally:
            fcntl.flock(out, fcntl.LOCK_UN)


def log(text):
    print(text, flush=True)


def run(s, *, http_run_id=None, on_start=None):
    from .engine import TITLE

    history = s["history_dir"]
    cache = s["cache_dir"]
    with ExitStack() as stack:
        for p in sorted({history / ".refresh.lock", cache / ".cache.lock"}):
            stack.enter_context(locked(p))
        now = datetime.now(ZoneInfo(s["timezone"]))
        day = now.date().isoformat()
        tag = now.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        if on_start is not None:
            on_start(tag)
        latest = history / "latest"
        versions = history / "versions"
        versions.mkdir(exist_ok=True)
        if latest.exists() or latest.is_symlink():
            if not latest.is_symlink() or not (latest / TITLE / "覆盖与来源.json").is_file():
                raise RuntimeError("Invalid latest release pointer: " + str(latest))
            baseline = (latest / TITLE).resolve()
        else:
            baseline = s["data_parent"] / TITLE
            bundled = engine.CODE / "baseline" / TITLE
            legacy = engine.CODE.parent / "导师更新记录" / "最新" / TITLE
            candidates = (baseline, legacy, engine.CODE.parent / TITLE, bundled, engine.CODE / "基线" / TITLE)
            baseline = next((path for path in candidates if (path / "覆盖与来源.json").is_file()), None)
        stage = versions / (".staging-" + tag)
        ready = versions / tag
        stage.mkdir()
        pending = history / (".latest-" + tag)
        progress = "Load the previous release"
        try:
            schools = json.loads((engine.CODE / "school_sources.json").read_bytes())
            if baseline is None:
                reg, pp, prior_works, state = initial_state(schools)
            else:
                reg, pp, prior_works = engine.dataset(baseline)
                state = engine.read_state(baseline)
            workers = s["workers"]
            if set(schools) != set(pp):
                raise ValueError("The configured schools differ from the previous release")
            client = Client(
                cache,
                http_run_id or tag,
                timeout=s["http_timeout_seconds"],
                gap=s["per_host_interval_seconds"],
                max_age_seconds=60 * s.get("http_cache_minutes", 0),
            )
            stack.callback(client.db.close)
            progress = "Read official faculty directories and CSRankings for 30 schools"
            log(progress)
            rosters, pages = directories.collect(schools, client, workers)
            refs, csr_error = directories.csrankings(schools, client)
            new, marks = michigan.supplement(
                client, pp["michigan"], refs.get("michigan", []) + rosters["michigan"],
                state["michigan"], day, workers,
                scan_unseen=reg.get("initialized_from") != "official_faculty_directories",
            )
            rosters["michigan"].extend(new)
            pages["michigan"].extend(marks)
            failures = [
                dict(school=k, kind="directory", **row)
                for k, lst in pages.items()
                for row in lst
                if row.get("error") or row.get("warning")
            ]
            if not any(rosters.values()):
                raise RuntimeError("No official faculty directory was readable")
            if csr_error:
                failures.append(dict(kind="csrankings", source=directories.CSR, reason=csr_error))
            else:
                for k in schools:
                    if not refs.get(k):
                        failures.append(
                            dict(
                                kind="csrankings",
                                school=k,
                                source=directories.CSR,
                                reason="no_matching_affiliation",
                            )
                        )
            progress = "Verify named faculty pages and admissions notices"
            log(progress)
            people, events, review, linked, metrics = engine.scan(
                schools, pp, rosters, pages, refs, state, client, workers, day
            )
            if not any(people.values()):
                raise RuntimeError("No current faculty appointments could be verified.")
            feeds, errors, files = programs.named_lists(client)
            failures.extend(dict(kind="program_list", **e) for e in errors)
            programs.apply_lists(people, feeds, day, events)
            progress = "Verify research groups, alumni history and Scholar citations"
            log(progress)
            events.extend(enrichment.enrich(people, client, day, workers))
            progress = "Verify the DBLP snapshot and author records"
            log(progress)
            works, paper_source, paper_error = engine.update_papers(
                people, prior_works, linked, cache, day, events, review, metrics
            )
            source = {
                "dblp": paper_source,
                "named_intake_lists": {k: dict(year=f[0], source=f[1], names=len(f[3])) for k, f in feeds.items()},
            }
            if paper_error:
                failures.append(dict(kind="dblp", source="https://dblp.org/xml/dblp.xml.gz", reason=paper_error))
                log("DBLP is unavailable. Keeping previously verified publication records.")
            if not csr_error:
                source["csrankings"] = {
                    "url": directories.CSR,
                    "sha256": hashlib.sha256(client.get(directories.CSR).body).hexdigest(),
                    "checked": day,
                }
            for k, records in people.items():
                for p in records.values():
                    for u, v in p["refresh"]["source_attempts"].items():
                        if v["result"] != "read":
                            failures.append(
                                dict(
                                    kind="person_page",
                                    school=k,
                                    id=p["id"],
                                    source=u,
                                    reason=v["result"],
                                    status=v["status"],
                                )
                            )
            cycle = s.get("admissions_year") or (now.year + int(now.month >= 7))
            progress = "Build 30 school archives, the offline search page and the full archive"
            log(progress)
            summary = release.build(
                stage,
                baseline,
                reg,
                people,
                works,
                rosters,
                pages,
                refs,
                not csr_error,
                state,
                events,
                review,
                metrics,
                failures,
                source,
                day,
                cycle,
                files,
            )
            progress = "Verify archives, faculty dossiers and the offline search index"
            log(progress)
            receipt = verify(stage)
            if baseline is not None:
                receipt["format_compatibility"] = compatibility(stage, baseline)
            writejson(
                stage / "发布校验.json",
                {
                    "version": tag,
                    "baseline": str(baseline) if baseline else None,
                    "baseline_index_sha256": (
                        hashlib.sha256((baseline / "覆盖与来源.json").read_bytes()).hexdigest()
                        if baseline else None
                    ),
                    "checked": receipt,
                },
            )
            os.replace(stage, ready)
            pending.symlink_to(ready.relative_to(history), target_is_directory=True)
            os.replace(pending, latest)
            return {
                "version": tag,
                "latest": str(latest),
                "release": str(ready),
                "checks": receipt,
                "changes": summary["event_counts"],
                "directory_status": summary["directory_status_counts"],
            }
        except Exception as e:
            writejson(
                history / "logs" / (tag + "-failed.json"),
                dict(version=tag, stage=progress, error=type(e).__name__, message=str(e)),
            )
            raise
        finally:
            if stage.exists():
                shutil.rmtree(stage)
            pending.unlink(missing_ok=True)
