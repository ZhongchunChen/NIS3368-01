"""Build the original per-school format, offline index, complete download and change report."""

from __future__ import annotations

import base64
import copy
import gzip
import json
import shutil
from collections import Counter, defaultdict
from contextlib import nullcontext
from datetime import date
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from .engine import CODE, TITLE
from .evidence import normname
from .formatting import counts, filename, human
from .net import writejson

ROLES = {
    "professorial_or_core": "教授、副教授或助理教授",
    "affiliate_or_adjunct": "联聘或兼职教授",
    "teaching_or_practice": "教学、临床或实践教授",
    "research_appointment": "研究教授",
    "visiting_or_on_leave": "访问教授或在休假",
}
LABELS = {
    "research_statements_changed": "研究陈述更新",
    "scholar_citations_changed": "Google Scholar 总引用更新",
    "alumni_history_updated": "毕业生经历证据更新",
    "group_statistics_changed": "公开的组级统计更新",
    "first_verified_in_directory": "首次在该校核实",
    "appointment_ended": "原校任职结束",
    "title_changed": "职称变更",
    "research_topics_changed": "官网列出的方向更新",
    "recruitment_found": "新核实的招生说明",
    "recruitment_changed": "招生说明或名额变更",
    "no_longer_on_intake_list": "从该期招生名单移出",
    "summer_notice": "暑研公告",
    "summer_recruitment_closed": "暑研招募结束",
    "paper_indexed": "已有作者新收录的论文记录",
    "paper_metadata_changed": "论文元数据修订",
    "paper_no_longer_indexed": "从作者索引移出的论文记录",
    "paper_profile_linked": "首次核实的 DBLP 作者档案",
    "recruitment_unconfirmed": "原招生公告待重新核实",
    "research_topics_documented": "首次提取具名页面研究方向",
    "photo_changed": "头像链接更新",
    "profile_link_changed": "具名主页链接更新",
}
QUALITY = {
    "read": "所列来源已读取",
    "partial": "部分来源有缺口",
    "unavailable": "本轮名录不可用",
}


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def pretty(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def pack(data):
    return base64.b64encode(
        gzip.compress(compact(data).encode(), compresslevel=6, mtime=0)
    ).decode()


def update_state(state, people, events, rosters):
    for k, records in people.items():
        dec = state[k]["decisions"]
        for rid, p in records.items():
            ap = p["current_appointment"]
            dec[rid] = {
                **dec.get(rid, {}),
                "name": p["name"],
                "names": p["also_listed_as"],
                "profile": p.get("official_profile"),
                "old_title": ap["title"],
                "source": ap["source"],
                "result": "keep",
            }
        known_names = {normname(p["name"]) for p in records.values()}
        for card in rosters[k]:
            name = normname(card["name"])
            if name in known_names:
                titles = state[k]["seen"].setdefault(name, [])
                title = card.get("title") or ""
                if title not in titles:
                    titles.append(title)
    for e in events:
        if e["type"] == "appointment_ended":
            state[e["school"]]["decisions"][e["id"]].update(
                result=e["reason"], source=e["source"], note=e["evidence"]
            )


def search_entry(p, works):
    a = p["admissions"]
    db = p["dblp"] or {}
    gs = p["google_scholar"]
    ap = p["current_appointment"]
    return dict(
        k=p["school_key"],
        id=p["id"],
        n=p["name"],
        al=p["also_listed_as"],
        t=ap["title"],
        role=p["role_group"],
        app_note=ap.get("note"),
        a=[x["value"] for x in p["official_topics"]]
        + (p.get("public_registry") or {}).get("keywords", [])
        + (p.get("scholar_interests") or {}).get("topics", []),
        q=[x["quote"] for x in p["research_statements"]],
        tr=[x["label"] for x in p["recent_topic_evidence"]],
        areas=[
            x["label"] for x in (p["csrankings"] or {}).get("conference_topics", [])
        ],
        cv=(p["curated_research"] or {}).get("summary"),
        ro=ap["source"],
        h=p["personal_homepage"]
        or (p["person_pages_read"] or [p.get("official_profile")])[0],
        d=db.get("url"),
        pub=db.get("indexed_total"),
        pp=[
            [w["title"], w.get("dblp_key"), w["year"], w["url"]]
            + (
                [w["kind"], sorted({e["source"] for e in w["evidence"]})]
                + (
                    [w.get("linked_version"), len(w.get("versions", []))]
                    if w.get("linked_version") or w.get("versions")
                    else []
                )
                if "work_id" in w
                else []
            )
            for w in works
        ],
        **({"guidance": a["guidance"]} if a.get("guidance") else {}),
        gs=gs["total_citations"],
        **({"citations": p["citation_metrics"]} if "citation_metrics" in p else {}),
        gurl=gs["url"],
        ad=a["verified_notices"],
        su=a["summer_or_visiting"],
        m=len(p["group"]["members_listed"]),
        com=p["community_notes"],
        f=filename(p) + ".md",
        v=bool(p["person_pages_read"]),
        ch=p.get("refresh", {}).get("change_types", []),
    )


def quality(pages):
    if not any(x.get("entries", 0) > 0 for x in pages):
        return "unavailable"
    if any(x.get("error") or x.get("warning") for x in pages):
        return "partial"
    return "read"


def review_stats(state, people, labels):
    decisions = Counter(d["result"] for d in state["decisions"].values())
    return dict(
        input_school_person_records=sum(decisions.values()),
        kept=len(people),
        excluded={reason: decisions[reason] for reason in labels},
        evidence_types=dict(
            Counter(r["current_appointment"]["method"] for r in people)
        ),
    )


def field_coverage(totals, people):
    fields = (
        "personnel",
        "research",
        "dblp",
        "scholar_link",
        "scholar_count",
        "scholar_fresh",
        "alumni_named_faculty",
        "alumni_named_records",
        "former_phd_records",
        "phd_with_experiences",
        "alumni_verified_careers",
        "alumni_with_reported_outcomes",
        "asian_headcount_published",
        "asian_paper_series_published",
        "historical_planned",
        "confirmed_season_note",
    )
    rows = [p for records in people.values() for p in records.values()]
    return {
        **{k: totals[k] for k in fields},
        "scholar_status": dict(
            Counter(p["google_scholar"]["check"]["status"] for p in rows)
        ),
        "demographics_status": dict(
            Counter(p["group"]["evidence_check"]["demographics_status"] for p in rows)
        ),
        "alumni_status": dict(
            Counter(p["group"]["evidence_check"]["alumni_status"] for p in rows)
        ),
        "student_search_status": dict(
            Counter(a["status"] for p in rows for a in p["group"]["alumni_profiles"])
        ),
    }


def report_files(
    folder, reg, events, review, failures, source, day, previous, metrics, people
):
    event_counts = Counter(e["type"] for e in events)
    kinds = {}
    for kind in ("paper_indexed", "paper_metadata_changed", "paper_no_longer_indexed"):
        kinds[kind] = len(
            {
                (e.get("paper") or e.get("after") or {})["dblp_key"]
                for e in events
                if e["type"] == kind
            }
        )
    meta = dict(
        as_of=day,
        previous=previous,
        school_count=30,
        faculty_count=reg["totals"]["personnel"],
        field_coverage=field_coverage(reg["totals"], people),
        event_counts=dict(event_counts),
        distinct_publications=kinds,
        review_count=len(review),
        sources=source,
        directory_status_counts=dict(
            Counter(s["refresh"]["directory_status"] for s in reg["schools"])
        ),
        named_profiles_read=sum(
            m.get("people_with_read_pages", 0) for m in metrics.values()
        ),
        paper_profiles_checked=sum(
            m.get("verified_paper_profiles", 0) for m in metrics.values()
        ),
    )
    writejson(
        folder / "变更.json",
        {
            **meta,
            "events": events,
            "review": review,
            "source_problems": failures,
            "schools": {s["school_key"]: s["refresh"] for s in reg["schools"]},
        },
    )
    rendered = [
        f"# 30 校导师更新 · {day}",
        (f"与 {previous} 的上次发布比较。" if previous else "首次从院校官网采集。")
        + f"本次收录 {meta['faculty_count']:,} 条学校与导师记录。读取到 {meta['named_profiles_read']:,} 人的具名个人页，核对 {meta['paper_profiles_checked']:,} 份 DBLP 作者档案。",
        "## 人员、招生与论文",
    ]
    for kind, label in LABELS.items():
        number = event_counts[kind]
        if kind in kinds:
            rendered.append(
                f"- {label}共 {number:,} 条作者关联，按 DBLP 键去重为 {kinds[kind]:,} 篇。"
            )
        elif number or kind in (
            "first_verified_in_directory",
            "appointment_ended",
            "recruitment_changed",
        ):
            rendered.append(f"- {label} {number} 条。")
    c = meta["field_coverage"]
    n = c["personnel"]
    records = [p for group in people.values() for p in group.values()]
    direct = sum(
        bool(p["official_topics"] or p["research_statements"]) for p in records
    )
    photos = sum(bool(p["portrait"]) for p in records)
    with (folder / "字段缺口.jsonl").open("w", encoding="utf-8") as out:
        for p in records:
            gs = p["google_scholar"]
            missing = [
                field
                for field, absent in (
                    ("portrait", not p["portrait"]),
                    (
                        "first_party_research",
                        not (p["official_topics"] or p["research_statements"]),
                    ),
                    ("scholar_link", not gs["url"]),
                    ("total_citations", gs["total_citations"] is None),
                    (
                        "all_citation_sources",
                        gs["total_citations"] is None
                        and not any(
                            x.get("total_citations") is not None
                            for x in p.get("citation_metrics", {}).values()
                        ),
                    ),
                    (
                        "photo_response",
                        bool(
                            p.get("portrait_check")
                            and p["portrait_check"].get("status") != "image"
                        ),
                    ),
                )
                if absent
            ]
            if missing or gs["check"]["status"] in {
                "conflicting_profile_ids",
                "name_mismatch",
                "redirected_to_different_profile",
            }:
                out.write(
                    compact(
                        dict(
                            id=p["id"],
                            name=p["name"],
                            school=p["school_key"],
                            missing=missing,
                            official=p["official_profile"],
                            home=p["personal_homepage"],
                            attempts=p["refresh"]["source_attempts"],
                            scholar=gs["check"],
                            additional_citations={
                                k: v["status"]
                                for k, v in p.get("citation_metrics", {}).items()
                            },
                            portrait_check=p.get("portrait_check"),
                        )
                    )
                    + "\n"
                )
    health = {}
    for key, group in people.items():
        faculty = list(group.values())
        health[key] = {
            "records": len(faculty),
            "photo_urls": sum(bool(p["portrait"]) for p in faculty),
            "direct_research": sum(
                bool(p["research_statements"] or p["official_topics"]) for p in faculty
            ),
            "no_confirmed_page": sum(
                not any(
                    v.get("identity_confirmed")
                    for v in p["refresh"]["source_attempts"].values()
                )
                for p in faculty
            ),
            "scholar_links": sum(bool(p["google_scholar"]["url"]) for p in faculty),
            "citation_values_including_history": sum(
                p["google_scholar"]["total_citations"] is not None for p in faculty
            ),
            "scholar_checks": dict(
                Counter(p["google_scholar"]["check"]["status"] for p in faculty)
            ),
            "dblp_profiles": sum(bool(p["dblp"]) for p in faculty),
            "source_attempts": dict(
                Counter(
                    v["result"]
                    for p in faculty
                    for v in p["refresh"]["source_attempts"].values()
                )
            ),
            "similar_names_for_review": sum(
                e["school"] == key and e["reason"] == "possible_name_variant"
                for e in review
            ),
        }
    writejson(folder / "逐校采集诊断.json", health)
    rendered.extend(
        [
            "## 字段覆盖",
            "逐校采集诊断.json 列出具名页、头像、研究陈述、作者链接、引用读数、失败原因及待核姓名变体。按人统计的字段覆盖与按网址统计的访问次数分开记录。",
            f"头像 URL {photos:,}/{n:,} 份，名录或具名页直接列出研究方向 {direct:,}/{n:,} 份。缺失项和读取状态见同目录的 字段缺口.jsonl。",
            f"有研究方向证据 {c['research']:,}/{n:,} 份，有具名 DBLP 作者档案 {c['dblp']:,}/{n:,} 份。",
            f"有 Scholar 总引用数 {c['scholar_count']:,}/{n:,} 份，其中本轮读到具名档案 All 栏 {c['scholar_fresh']:,} 份。逐人附网页观测日期。另有个人档案链接但引用读数可能缺失。",
            f"从 {c['alumni_named_faculty']:,}/{n:,} 份导师档案取得 {c['alumni_named_records']:,} 条导师／课题组与校友关联，{c['alumni_with_reported_outcomes']:,} 条有名单原文标注的去向，{c['alumni_verified_careers']:,} 条有学生资料中的学历或任职经历。其中明确为博士的关联 {c['former_phd_records']:,} 条，有具名经历 {c['phd_with_experiences']:,} 条。",
            f"可核实组级亚裔学生人数的导师档案 {c['asian_headcount_published']:,}/{n:,} 份；至少一年有亚裔学生署名论文数的档案 {c['asian_paper_series_published']:,}/{n:,} 份。未披露的年份存为 null。共组、共同指导可能产生多条关联。",
            f"历史名额至少有一条明确计划的档案 {c['historical_planned']:,}/{n:,} 份。详见个人招生字段中的招生年度、学位、证据及人数上下限。",
            "变更.json 的 field_coverage 给出 Scholar、组级资料与校友检索各个状态的数量。",
        ]
    )
    rendered.append("## 逐校结果")
    for sc in reg["schools"]:
        r = sc["refresh"]
        c = r["changes"]
        rendered.append(
            f"- **{sc['name_zh']}**　{QUALITY[r['directory_status']]}，现任档案 {sc['coverage']['personnel']}，首次核实 {c.get('first_verified_in_directory', 0)}，任职结束 {c.get('appointment_ended', 0)}，招生变动 {sum(c.get(x, 0) for x in ('recruitment_found', 'recruitment_changed', 'no_longer_on_intake_list', 'summer_notice', 'summer_recruitment_closed', 'recruitment_unconfirmed'))} 条，新增作者与论文关联 {c.get('paper_indexed', 0)} 条。"
        )
    highlights = [
        e
        for e in events
        if e["type"]
        not in (
            "paper_indexed",
            "paper_metadata_changed",
            "paper_no_longer_indexed",
            "research_topics_changed",
            "research_topics_documented",
            "research_statements_changed",
            "photo_changed",
            "alumni_history_updated",
            "scholar_citations_changed",
            "group_statistics_changed",
        )
    ]
    if highlights:
        rendered.append("## 具名变更")
        names = {s["school_key"]: s["short"] for s in reg["schools"]}
        for e in highlights:
            info = e.get("after") or {}
            info = (
                info.get("note") or info.get("quote") or info.get("author_name") or ""
                if isinstance(info, dict)
                else str(info)
            )
            if e["type"] == "title_changed":
                info = f"{e['before']} → {e['after']}"
            rendered.append(
                f"- {names[e['school']]} · {e['name']} · {LABELS[e['type']]}。{info} [来源]({e['source']})"
            )
    rendered.extend(
        [
            "## 覆盖与待核",
            f"有 {len(review):,} 项待核线索。同一人可以有多项。逐条证据、原值与新值、来源失败和分校统计见同目录的变更.json。",
            "首次核实记录的是进入本资料库的时间。只有聘任来源明确给出日期时才记录到任日。DBLP 的新增按相邻快照的作者与论文键比较，也包括补录的往年论文。院系目录未列出一人、个人网站超时或论文作者同名时，保留上次有依据的资料。",
        ]
    )
    (folder / "本轮更新.md").write_text("\n\n".join(rendered) + "\n")
    return meta


def build(
    folder,
    baseline,
    reg,
    people,
    works,
    rosters,
    pages,
    refs,
    csr_ok,
    state,
    events,
    review,
    metrics,
    failures,
    source,
    day,
    cycle,
    files,
    unified=None,
):
    root = folder / TITLE
    packs = root / "分校压缩包"
    packs.mkdir(parents=True)
    tools = baseline / "申请工具" if baseline else None
    if tools and tools.is_dir():
        shutil.copytree(tools, root / "申请工具")
    previous = reg["as_of"]
    year = date.fromisoformat(day).year
    ledger = f"publications_{year - 4}_{year}.jsonl"
    oldaudit = copy.deepcopy(reg["appointment_review"])
    reg.setdefault("initial_appointment_review", oldaudit)
    changed = defaultdict(set)
    for e in events:
        changed[e["id"]].add(e["type"])
    for rows in people.values():
        for p in rows.values():
            p["refresh"]["change_types"] = sorted(changed[p["id"]])
    update_state(state, people, events, rosters)
    scopes = oldaudit["reason_labels_zh"]
    reg["as_of"] = day
    all_search = []
    embedded = []
    total = Counter()
    all_paper_keys = set()
    unified_keys = set()
    reg["sources"] = copy.deepcopy(reg["sources"])
    if unified is not None:
        reg["sources"]["publication_sources"] = source.get("publication_sources", {})
    if source.get("dblp"):
        reg["sources"]["dblp"] = source["dblp"]
    if source.get("csrankings"):
        reg["sources"]["csrankings_faculty"] = source["csrankings"]
    labels = Counter()
    methods = Counter()
    scope = "收录有公开任职依据的教授。逐人列出任职来源、任职核验日期及本轮读取情况。"
    for school in reg["schools"]:
        k = school["school_key"]
        pp = sorted(people[k].values(), key=lambda p: (p["name"].casefold(), p["id"]))
        rows = works[k]
        coverage = counts(pp)
        total.update(coverage)
        by_id = defaultdict(list)
        for w in unified[k] if unified is not None else rows:
            by_id[w["faculty_id"]].append(w)
        if unified is not None:
            multi_keys = {w["work_id"] for w in unified[k]}
            unified_keys.update(multi_keys)
            school.update(
                unified_author_work_rows=len(unified[k]),
                distinct_unified_works=len(multi_keys),
            )
            total.update(unified_author_work_rows=len(unified[k]))
        keys = {w["dblp_key"] for w in rows}
        all_paper_keys.update(keys)
        school.setdefault(
            "initial_appointment_review", copy.deepcopy(school["appointment_review"])
        )
        audit = review_stats(state[k], pp, scopes)
        labels.update(audit["excluded"])
        methods.update(audit["evidence_types"])
        events_k = Counter(e["type"] for e in events if e["school"] == k)
        stats = {
            **metrics[k],
            "directory_status": quality(pages[k]),
            "changes": dict(events_k),
            "review_items": sum(e["school"] == k for e in review),
        }
        school.update(
            as_of=day,
            coverage=coverage,
            roles=dict(Counter(p["role_group"] for p in pp)),
            directory_pages=pages[k],
            recent_author_work_rows=len(rows),
            distinct_recent_dblp_works=len(keys),
            appointment_review=audit,
            refresh=stats,
        )
        school.setdefault("initial_coverage_note", school.get("coverage_note", ""))
        school["coverage_note"] = (
            QUALITY[stats["directory_status"]] + "。详见 directory_pages 逐页结果。"
        )
        if csr_ok and refs.get(k):
            names = {c["name"] for c in refs[k]}
            matched = {
                p["csrankings"]["listed_name"] for p in pp if p.get("csrankings")
            } & names
            school.update(
                csrankings_reference_people=len(names),
                csrankings_distinct_names_matched=len(matched),
                csrankings_unresolved=len(names - matched),
                csrankings_as_of=day,
            )
        total.update(
            recent_author_work_rows=len(rows),
            cs_reference=school["csrankings_reference_people"],
            cs_named_match=school["csrankings_distinct_names_matched"],
        )
        csr = dict(
            reference_people=school["csrankings_reference_people"],
            matched_distinct_names=school["csrankings_distinct_names_matched"],
            unmatched_count=school["csrankings_unresolved"],
            as_of=school.get("csrankings_as_of", previous),
            current_source_read=bool(csr_ok and refs.get(k)),
            reference_scope="CSRankings faculty CSV, exact school affiliation and distinct listed names",
        )
        readme = f"# {school['name_zh']} · CS 师资资料\n\n{school['scope']}。截至 {day} 收录 {len(pp)} 条本校档案。{school['coverage_note']}\n\n打开 people 中的 Markdown 阅读导师档案，同名 JSON 可直接导入。faculty.jsonl 是全校索引，{ledger} 按导师与论文展开，可按 dblp_key 去重。\n\ncoverage.json 包含逐页读取状态、本轮变化和既有任职审核。programs.json 含学位与暑研入口。sources.json 与 csrankings_coverage.json 附数据来源和对照口径。申请模板与离线检索页在完整包。\n"
        details = {}
        if unified is not None:
            readme += (
                "\n多源论文见 works_"
                + str(year - 4)
                + "_"
                + str(year)
                + ".jsonl。按 work_id 去重，evidence 保留本人的来源依据。published 表示有发表标记，preprint 表示预印本，other 表示发表状态未定。此表为检索结果，不能据此断定全部发文数。\n"
            )
        with (
            ZipFile(baseline / "分校压缩包" / school["package"])
            if baseline
            else nullcontext() as old,
            ZipFile(packs / school["package"], "w", ZIP_DEFLATED, compresslevel=5) as z,
        ):
            z.writestr("README.md", readme)
            for name, obj in [
                ("coverage.json", school),
                ("programs.json", school["programs"]),
                ("sources.json", reg["sources"]),
                ("csrankings_coverage.json", csr),
            ]:
                z.writestr(name, pretty(obj))
            z.writestr("faculty.jsonl", "".join(compact(p) + "\n" for p in pp))
            z.writestr(ledger, "".join(compact(w) + "\n" for w in rows))
            if unified is not None:
                with z.open(ledger.replace("publications_", "works_"), "w") as stream:
                    for w in unified[k]:
                        stream.write((compact(w) + "\n").encode("utf8"))
            supplemental = files if k == "princeton" else {}
            for name in old.namelist() if old else ():
                if name.startswith("group-evidence/") and name not in supplemental:
                    z.writestr(name, old.read(name))
            for name, b in supplemental.items():
                z.writestr(name, b)
            for p in pp:
                md = human(
                    p, school["name_zh"], ROLES, school["programs"], year - 4, year
                )
                stem = filename(p)
                z.writestr(stem + ".json", pretty(p))
                z.writestr(stem + ".md", md)
                details[p["id"]] = [p, md]
                all_search.append(search_entry(p, by_id[p["id"]]))
        embedded.append(
            f'<script type="application/octet-stream" id="full-{k}">{pack(details)}</script>'
        )
    total["distinct_recent_dblp_works_across_schools"] = len(all_paper_keys)
    if unified is not None:
        total["distinct_unified_works"] = len(unified_keys)
    reg["totals"] = dict(total)
    reg["appointment_review"] = {
        **oldaudit,
        "as_of": day,
        "scope_zh": scope,
        "coverage_denominator": "tracked_school_person_decisions",
        "kept": total["personnel"],
        "input_school_person_records": total["personnel"] + sum(labels.values()),
        "excluded": dict(labels),
        "evidence_types": dict(methods),
    }
    reg["refresh"] = report_files(
        folder, reg, events, review, failures, source, day, previous, metrics, people
    )
    writejson(root / "覆盖与来源.json", reg)
    school_fields = {
        "school_key",
        "name_zh",
        "short",
        "scope",
        "school",
        "rank",
        "row",
        "package",
        "coverage",
        "coverage_note",
        "appointment_review",
        "refresh",
    }
    payload = dict(
        schools=[
            {k: v for k, v in s.items() if k in school_fields} for s in reg["schools"]
        ],
        people=all_search,
        roles=ROLES,
    )
    template = (CODE / "search_template.html").read_text()
    html = (
        template.replace("__CYCLE__", str(cycle))
        .replace("__TOOLS_HIDDEN__", "" if tools and tools.is_dir() else " hidden")
        .replace("__DATE__", day)
        .replace("__FULL_DOSSIERS__", "".join(embedded))
        .replace("__PAYLOAD__", pack(payload))
    )
    (root / "导师检索.html").write_text(html)
    # Keep the historical methodology available with its own original date.
    prior_notes = (baseline / "数据说明.md").read_text() if baseline else ""
    marker = "## 首次人工核验说明（历史快照）"
    historical = prior_notes.split(marker + "\n\n", 1)[-1]
    note = (
        f"# 美国 CS 研究生项目师资资料库\n\n本次运行于 {day}，共 30 校、{total['personnel']:,} 条学校与教授记录。打开 [导师检索](导师检索.html) 或下载 [分校压缩包](分校压缩包/)。每人的最近任职证据、招生原话和论文快照见个人档案。资料库默认显示 {cycle} 入学年度的博士意向。\n\n完整变更记录随版本保存。本轮摘要见 [本轮更新](本轮更新.md)。未公开名额留空，招生意向和可独立指导资格分别核验。CSRankings 使用当期 faculty CSV 全表按学校去重，早期人工快照另有历史口径。课题组校友沿具名名单追溯学历与职业经历，导师 Google Scholar 读取具名档案的全时段引用。亚裔人数及年度发文取课题组公开的自报汇总。各项覆盖见覆盖与来源.json，缺失、访问失败或证据冲突在个人 JSON 中保留状态。\n\n"
        + marker
        + "\n\n"
        + historical
    )
    (root / "数据说明.md").write_text(note)
    shutil.copyfile(folder / "本轮更新.md", root / "本轮更新.md")
    (folder / "核验状态.json.gz").write_bytes(
        gzip.compress(compact(state).encode(), compresslevel=5, mtime=0)
    )
    with ZipFile(
        folder / (TITLE + "-完整资料.zip"), "w", ZIP_DEFLATED, compresslevel=5
    ) as archive:
        for file in sorted(root.rglob("*")):
            if file.is_file():
                archive.write(
                    file,
                    file.relative_to(folder).as_posix(),
                    compress_type=ZIP_STORED if file.suffix == ".zip" else ZIP_DEFLATED,
                )
    return reg["refresh"]
