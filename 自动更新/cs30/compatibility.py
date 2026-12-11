"""Compare the deliverable's external file layout and mandatory schema with an earlier release."""

import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile

from .engine import TITLE
from .faculty import blank
from .formatting import filename


def demand(value, msg):
    if not value:
        raise ValueError("旧版兼容性检查失败：" + msg)


def compatibility(folder, baseline, *, direct=True):
    root = folder / TITLE
    if not (baseline / "覆盖与来源.json").is_file():
        raise ValueError("基线参数应指向含覆盖与来源.json的解压目录")
    old = json.loads((baseline / "覆盖与来源.json").read_bytes())
    new = json.loads((root / "覆盖与来源.json").read_bytes())
    old_map = {x["school_key"]: x["package"] for x in old["schools"]}
    new_map = {x["school_key"]: x["package"] for x in new["schools"]}
    demand(old_map == new_map and len(old_map) == 30, "分校文件名或学校集合改变")
    totals = dict(
        school_packages=0, retained_faculty_files=0, added_faculty=0, removed_faculty=0, legacy_attachments=0
    )
    added = set()
    removed = set()
    contract = blank("school", {"name": "School"}, "Faculty Member", "2000-01-01")
    contract["current_appointment"] = dict.fromkeys(
        ("as_of", "status", "title", "quote", "source", "school", "method", "corroborating_sources")
    )
    for k, package in old_map.items():
        with ZipFile(baseline / "分校压缩包" / package) as a, ZipFile(root / "分校压缩包" / package) as b:

            def normal(members):
                return {
                    re.sub(r"^publications_\d{4}_\d{4}\.jsonl$", "publications_WINDOW.jsonl", s)
                    for s in members
                    if not s.startswith("people/")
                }

            demand(normal(a.namelist()) <= normal(b.namelist()), package + " 院校包缺原有文件")
            for member in ("coverage.json", "programs.json", "sources.json", "csrankings_coverage.json"):
                left = json.loads(a.read(member))
                right = json.loads(b.read(member))
                demand(type(left) is type(right), package + " 数据容器 " + member)
                if isinstance(left, dict):
                    demand(left.keys() <= right.keys(), package + " 文件字段 " + member)
            prior = {p["id"]: p for p in map(json.loads, a.read("faculty.jsonl").splitlines())}
            current = {p["id"]: p for p in map(json.loads, b.read("faculty.jsonl").splitlines())}
            demand(bool(prior) and bool(current), package + " 空学校")
            for rid in prior.keys() & current.keys():
                demand(filename(prior[rid]) == filename(current[rid]), rid + " 个人文件路径改变")
            for section in (None, "group", "admissions", "google_scholar", "current_appointment"):

                def sub(p):
                    return p[section] if section else p

                keys = set(sub(contract))
                demand(
                    all(keys <= sub(p).keys() for p in prior.values()),
                    package + " 基线与旧版核心格式不符 " + str(section),
                )
                demand(
                    all(keys <= sub(p).keys() for p in current.values()),
                    package + " 个人必需字段缺失 " + str(section),
                )
            added.update(current.keys() - prior.keys())
            removed.update(prior.keys() - current.keys())
            totals["retained_faculty_files"] += 2 * len(current.keys() & prior.keys())
            totals["school_packages"] += 1
            totals["legacy_attachments"] += sum(f.startswith("group-evidence/") for f in a.namelist())
    legacy_paths = {
        p.relative_to(baseline).as_posix()
        for p in baseline.rglob("*")
        if p.is_file() and not any(part.startswith(".") for part in p.relative_to(baseline).parts)
    }
    with ZipFile(folder / (TITLE + "-完整资料.zip")) as pack:
        demand(all(TITLE + "/" + path in pack.namelist() for path in legacy_paths), "完整包缺原目录成员")
    totals["change_log_compared"] = direct
    if direct:
        events = json.loads((folder / "变更.json").read_bytes())["events"]
        demand(
            added == {e["id"] for e in events if e["type"] == "first_verified_in_directory"},
            "新增人员与变更不一致",
        )
        demand(removed == {e["id"] for e in events if e["type"] == "appointment_ended"}, "移出人员与变更不一致")
    totals.update(
        added_faculty=len(added), removed_faculty=len(removed), legacy_complete_archive_files=len(legacy_paths)
    )
    return totals


def verify_reference(folder, baseline):
    # Change events describe exactly one update. A historical reference still supports a format comparison.
    receipt = json.loads((folder / "发布校验.json").read_bytes())
    reference = baseline / "覆盖与来源.json"
    stamp = receipt.get("baseline_index_sha256")
    if not stamp:
        previous = Path(receipt["baseline"]) / "覆盖与来源.json"
        stamp = hashlib.sha256(previous.read_bytes()).hexdigest() if previous.is_file() else None
    return compatibility(
        folder, baseline, direct=bool(stamp and stamp == hashlib.sha256(reference.read_bytes()).hexdigest())
    )
