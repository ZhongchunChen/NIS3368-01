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
        raise ValueError("请检查并发数、请求间隔和超时配置")
    return s


@contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as out:
        try:
            fcntl.flock(out, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"已有更新任务运行中，锁文件位于 {path}") from None
        try:
            yield
        finally:
            fcntl.flock(out, fcntl.LOCK_UN)


def log(text):
    print(text, flush=True)


def run(s, *, http_run_id=None):
    from .engine import TITLE

    history = s["history_dir"]
    cache = s["cache_dir"]
    with ExitStack() as stack:
        for p in sorted({history / ".更新锁", cache / ".缓存锁"}):
            stack.enter_context(locked(p))
        now = datetime.now(ZoneInfo(s["timezone"]))
        day = now.date().isoformat()
        tag = now.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        latest = history / "最新"
        versions = history / "版本"
        versions.mkdir(exist_ok=True)
        if latest.exists() or latest.is_symlink():
            if not latest.is_symlink() or not (latest / TITLE / "覆盖与来源.json").is_file():
                raise RuntimeError("最新指针异常，请核对 " + str(latest))
            baseline = (latest / TITLE).resolve()
        else:
            baseline = s["data_parent"] / TITLE
            bundled = engine.CODE / "基线" / TITLE
            if not baseline.exists() and bundled.is_dir() and s["data_parent"] == engine.CODE.parent:
                baseline = bundled
            if not (baseline / "覆盖与来源.json").is_file():
                raise ValueError(
                    "首次运行需要旧版 30 校基线，可直接使用附带基线的导师自动更新.pyz，或在 settings.json 的 data_parent 指向原资料库所在目录。"
                )
        stage = versions / (".准备-" + tag)
        ready = versions / tag
        stage.mkdir()
        pending = history / (".最新-" + tag)
        progress = "读取上次版本"
        try:
            reg, pp, prior_works = engine.dataset(baseline)
            state = engine.read_state(baseline)
            schools = json.loads((engine.CODE / "学校来源.json").read_bytes())
            workers = s["workers"]
            if set(schools) != set(pp):
                raise ValueError("校源表与基线的 30 所学校不一致")
            client = Client(
                cache,
                http_run_id or tag,
                timeout=s["http_timeout_seconds"],
                gap=s["per_host_interval_seconds"],
                max_age_seconds=60 * s.get("http_cache_minutes", 0),
            )
            stack.callback(client.db.close)
            progress = "复查 30 校的官方名录和 CSRankings"
            log(progress)
            rosters, pages = directories.collect(schools, client, workers)
            refs, csr_error = directories.csrankings(schools, client)
            new, marks = michigan.supplement(
                client, pp["michigan"], refs.get("michigan", []), state["michigan"], day, workers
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
                raise RuntimeError("本轮未读到任何校方名录，保留上一版本")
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
            progress = "核对具名个人页及招生说明"
            log(progress)
            people, events, review, linked, metrics = engine.scan(
                schools, pp, rosters, pages, refs, state, client, workers, day
            )
            feeds, errors, files = programs.named_lists(client)
            failures.extend(dict(kind="program_list", **e) for e in errors)
            programs.apply_lists(people, feeds, day, events)
            progress = "核对课题组、毕业生经历、公开组级统计及 Scholar 引用"
            log(progress)
            events.extend(enrichment.enrich(people, client, day, workers))
            progress = "核对 DBLP 官方快照及作者变更"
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
                log("DBLP 本轮不可用，保留原有论文证据")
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
            progress = "生成 30 个分校包、离线网页与完整资料包"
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
            progress = "校验所有压缩包、个人档案及网页数据"
            log(progress)
            receipt = verify(stage)
            receipt["format_compatibility"] = compatibility(stage, baseline)
            writejson(
                stage / "发布校验.json",
                {
                    "version": tag,
                    "baseline": str(baseline),
                    "baseline_index_sha256": hashlib.sha256(
                        (baseline / "覆盖与来源.json").read_bytes()
                    ).hexdigest(),
                    "checked": receipt,
                },
            )
            os.replace(stage, ready)
            pending.symlink_to(ready.relative_to(history), target_is_directory=True)
            os.replace(pending, latest)
            return {
                "version": tag,
                "latest": str(latest),
                "checks": receipt,
                "changes": summary["event_counts"],
                "directory_status": summary["directory_status_counts"],
            }
        except Exception as e:
            writejson(
                history / "日志" / (tag + "-失败.json"),
                dict(version=tag, stage=progress, error=type(e).__name__, message=str(e)),
            )
            raise
        finally:
            if stage.exists():
                shutil.rmtree(stage)
            pending.unlink(missing_ok=True)
