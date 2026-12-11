"""Validate agreement between every released file and the offline website."""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from zipfile import ZipFile

from .engine import TITLE
from .formatting import counts, filename
from .release import field_coverage, search_entry


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_enrichment(person, year):
    rid = person["id"]
    group = person["group"]
    gs = person["google_scholar"]
    check = gs["check"]
    require(check["checked_at"] and check["status"], "Scholar 检查状态缺失 " + rid)
    if gs["total_citations"] is not None:
        require(
            type(gs["total_citations"]) is int and gs["total_citations"] >= 0 and gs["observed_at"] and gs["url"],
            "Scholar 引用缺少读数来源或日期 " + rid,
        )
    if check["status"] == "verified":
        require(
            check.get("metric") == "Citations / All"
            and check.get("profile_name")
            and check.get("source")
            and gs["total_citations"] is not None,
            "Scholar 读数依据错误 " + rid,
        )
    evidence = group["evidence_check"]
    require(
        evidence["checked_at"]
        and evidence["alumni_status"]
        and evidence["demographics_status"]
        and isinstance(evidence["sources"], dict),
        "课题组检查状态缺失 " + rid,
    )
    for a in group["alumni_profiles"]:
        require(
            a["name"]
            and a["status"]
            and a["roster_evidence"]
            and all(e["source"] and e["quote"] for e in a["roster_evidence"]),
            "校友名单来源缺失 " + rid,
        )
        if a.get("experiences"):
            require(
                a.get("profile")
                and a.get("evidence_observed_at")
                and all(e["source"] and e["quote"] and e["kind"] for e in a["experiences"]),
                "校友履历来源缺失 " + rid,
            )
    series = group["asian_student_papers_by_year"]
    require(set(series) == {str(y) for y in range(year - 4, year + 1)}, "组级统计年份错误 " + rid)
    for kind, data in [("students", group["asian_student_headcount"]), *(("papers", v) for v in series.values())]:
        if data is None:
            continue
        require(data["sources"], "组级统计缺少来源 " + rid)
        if data["status"] == "published_aggregate":
            require(
                any(
                    o["metric"] == kind
                    and o["year"] == data["year"]
                    and o["count"] == data["count"]
                    and o["source"] in data["sources"]
                    and o["quote"]
                    for o in group["demographic_observations"]
                ),
                "组级数字未经来源支持 " + rid,
            )


def verify(folder):
    root = folder / TITLE
    reg = json.loads((root / "覆盖与来源.json").read_bytes())
    schools = reg["schools"]
    require(len(schools) == len({s["school_key"] for s in schools}) == 30, "学校数或标识错误")
    packages = root / "分校压缩包"
    require({p.name for p in packages.glob("*.zip")} == {s["package"] for s in schools}, "分校压缩包集合不一致")
    html = (root / "导师检索.html").read_text()
    blocks = dict(re.findall(r'<script type="application/octet-stream" id="([^"]+)">([^<]+)</script>', html))

    def unpack(key):
        return json.loads(gzip.decompress(base64.b64decode(blocks.pop(key), validate=True)))

    index = unpack("compressed")
    search = {p["id"]: p for p in index["people"]}
    display = {s["school_key"]: s for s in index["schools"]}
    require(len(search) == len(index["people"]), "网页重复 ID")
    n = wcount = 0
    seen = set()
    papers = set()
    coverage_totals = Counter()
    status_counts = defaultdict(Counter)
    for sc in schools:
        k = sc["school_key"]
        details = unpack("full-" + k)
        require(
            display[k]["coverage"] == sc["coverage"]
            and display[k]["appointment_review"] == sc["appointment_review"],
            "网页校级计数错误 " + k,
        )
        with ZipFile(packages / sc["package"]) as z:
            require(z.testzip() is None, "分校 ZIP CRC 错误 " + k)
            members = set(z.namelist())
            require(len(members) == len(z.namelist()), "分校 ZIP 重名 " + k)
            for f in (
                "README.md",
                "faculty.jsonl",
                "coverage.json",
                "csrankings_coverage.json",
                "sources.json",
                "programs.json",
            ):
                require(f in members, "缺失 " + f)
            require(json.loads(z.read("coverage.json")) == sc, "覆盖表脱节 " + k)
            require(json.loads(z.read("programs.json")) == sc["programs"], "学校入口脱节 " + k)
            require(json.loads(z.read("sources.json")) == reg["sources"], "来源表脱节 " + k)
            ledger = [f for f in members if re.fullmatch(r"publications_\d{4}_\d{4}\.jsonl", f)]
            require(len(ledger) == 1, "论文文件数错误 " + k)
            y0, y1 = map(int, re.findall(r"\d{4}", ledger[0]))
            require(y1 - y0 == 4 and y1 == int(reg["as_of"][:4]), "论文期次错误 " + k)
            people = [json.loads(row) for row in z.read("faculty.jsonl").splitlines()]
            require(counts(people) == sc["coverage"], "字段覆盖计数错误 " + k)
            for field, value in field_coverage(sc["coverage"], {k: {p["id"]: p for p in people}}).items():
                if isinstance(value, dict):
                    status_counts[field].update(value)
                else:
                    coverage_totals[field] += value
            ids = {p["id"] for p in people}
            require(len(ids) == len(people) and ids == set(details) and not seen & ids, "个人档案标识不一致 " + k)
            by_id = defaultdict(list)
            pairs = set()
            for w in map(json.loads, z.read(ledger[0]).splitlines()):
                rid = w["faculty_id"]
                key = w["dblp_key"]
                require(
                    rid in ids and y0 <= w["year"] <= y1 and (rid, key) not in pairs,
                    "论文记录孤立、重复或年份错误 " + k,
                )
                pairs.add((rid, key))
                by_id[rid].append(w)
                papers.add(key)
            require(len(pairs) == sc["recent_author_work_rows"], "分校论文行数错误 " + k)
            wcount += len(pairs)
            expected_files = set()
            for p in people:
                rid = p["id"]
                verify_enrichment(p, y1)
                path = filename(p)
                md = path + ".md"
                j = path + ".json"
                expected_files.update([md, j])
                require(
                    p["school_key"] == k
                    and p["current_appointment"]["status"] == "current"
                    and p["current_appointment"]["source"],
                    "缺失当前任职依据 " + rid,
                )
                require(
                    details[rid] == [p, z.read(md).decode()] and json.loads(z.read(j)) == p,
                    "网页、个人文件、全校记录脱节 " + rid,
                )
                require(search[rid] == search_entry(p, by_id[rid]), "网页搜索条目脱节 " + rid)
                if p.get("dblp"):
                    annual = Counter(w["year"] for w in by_id[rid])
                    require(
                        all(annual[y] == p["dblp"]["annual"].get(str(y), 0) for y in range(y0, y1 + 1)),
                        "论文年计数错误 " + rid,
                    )
            require({f for f in members if f.startswith("people/")} == expected_files, "多余或缺少个人文件 " + k)
            seen.update(ids)
            n += len(people)
        require(
            sc["csrankings_distinct_names_matched"] + sc["csrankings_unresolved"]
            == sc["csrankings_reference_people"],
            "CSRankings 分母错误 " + k,
        )
    require(not blocks and set(search) == seen, "网页内嵌档案总数错误")
    require(
        n == reg["totals"]["personnel"] == reg["appointment_review"]["kept"]
        and wcount == reg["totals"]["recent_author_work_rows"]
        and len(papers) == reg["totals"]["distinct_recent_dblp_works_across_schools"],
        "总表计数不一致",
    )
    files = {str(p.relative_to(folder)): p for p in root.rglob("*") if p.is_file()}
    with ZipFile(folder / (TITLE + "-完整资料.zip")) as archive:
        require(
            set(archive.namelist()) == set(files) and len(archive.namelist()) == len(files), "完整包成员不匹配"
        )
        for key, path in files.items():
            require(
                hashlib.sha256(archive.read(key)).digest() == hashlib.sha256(path.read_bytes()).digest(),
                "完整包成员不匹配 " + key,
            )
    state = json.loads(gzip.decompress((folder / "核验状态.json.gz").read_bytes()))
    require(
        {rid for st in state.values() for rid, v in st["decisions"].items() if v["result"] == "keep"} == seen,
        "下轮基线与已发布姓名不一致",
    )
    changes = json.loads((folder / "变更.json").read_bytes())
    require(
        changes["faculty_count"] == n
        and changes["event_counts"] == dict(Counter(x["type"] for x in changes["events"])),
        "变更计数错误",
    )
    require(
        changes["field_coverage"] == {**coverage_totals, **{k: dict(v) for k, v in status_counts.items()}},
        "字段覆盖汇总与个人记录脱节",
    )
    return dict(
        schools=len(schools),
        faculty=n,
        author_work_records=wcount,
        distinct_works=len(papers),
        archives=len(schools) + 1,
    )
