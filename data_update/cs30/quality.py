"""Report per-person coverage separately from network reachability and inference."""

from __future__ import annotations

from collections import Counter

from .net import writejson

NAMES = {
    "official_profile": "校方档案网址",
    "personal_homepage": "个人网址（与校方页不同）",
    "verified_page": "本轮确认姓名的页面",
    "photo": "头像网址",
    "photo_readable": "本轮取得有效图片文件头",
    "direct_research": "名录或主页直接研究证据",
    "any_research": "研究证据（含推断）",
    "dblp": "DBLP 作者档案",
    "papers": "近五年有论文（含预印本和状态待核）",
    "published_papers": "近五年至少一篇有正式发表标记",
    "preprints": "近五年有独立预印本记录",
    "dblp_papers": "近五年 DBLP 论文",
    "oa_papers": "近五年 OpenAlex 论文",
    "s2_papers": "近五年 Semantic Scholar 论文",
    "home_papers": "近五年个人网站论文",
    "orcid_papers": "近五年 ORCID 论文",
    "crossref_papers": "近五年 Crossref 出版机构署名",
    "scholar_link": "Google Scholar 作者网址",
    "scholar": "Google Scholar 总引用",
    "openalex": "OpenAlex 总引用",
    "work_backed_citation": "OpenAlex 总引用另有至少两篇作品交叉支持",
    "semantic_scholar": "Semantic Scholar 总引用",
    "any_citation": "至少一个来源有总引用",
    "multiple_citations": "至少两个来源有总引用",
    "unflagged_citation": "有总引用且未触发跨源或共享档案告警",
    "group": "课题组链接",
    "members": "已列组员",
    "alumni": "具名校友",
    "alumni_outcomes": "明确校友去向",
    "career": "校友履历",
    "admissions": "招生说明（含历史）",
    "guidance": "申请或招生指引原文",
    "contact": "申请联系说明",
    "visitor_policy": "实习或访问相关指引",
    "summer": "暑研或访问说明",
    "quota": "历史计划名额",
    "aggregate": "组级自报人数",
    "aggregate_publications": "组级自报年度论文数",
}


def valid_count(x):
    return type(x) is int and x >= 0


def flags(p):
    g = p.get("group") or {}
    ad = p.get("admissions") or {}
    gs = p.get("google_scholar") or {}
    rf = p.get("refresh") or {}
    external = p.get("citation_metrics") or {}
    links = g.get("links") or {}
    alumni = g.get("alumni_profiles", [])
    direct = bool(p.get("research_statements") or p.get("official_topics"))
    evidence = p.get("paper_evidence") or {}
    by_source = evidence.get("sources") or {}
    dblp_papers = bool((p.get("dblp") or {}).get("recent_papers"))

    def measured(provider):
        record = external.get(provider, {})
        return valid_count(record.get("total_citations")) and record.get("status") in {
            "verified",
            "retained",
        }

    google = valid_count(gs.get("total_citations")) and (gs.get("check") or {}).get(
        "status"
    ) not in {
        "name_mismatch",
        "redirected_to_different_profile",
        "conflicting_profile_ids",
    }
    oa = measured("openalex")
    ss = measured("semantic_scholar")
    channels = sum([google, oa, ss])
    personal = p.get("personal_homepage") or ""
    return {
        "official_profile": bool(p.get("official_profile")),
        "personal_homepage": bool(
            personal
            and personal.rstrip("/") != (p.get("official_profile") or "").rstrip("/")
        ),
        "verified_page": any(
            a.get("identity_confirmed") and a.get("result") == "read"
            for a in rf.get("source_attempts", {}).values()
        ),
        "photo": bool(p.get("portrait")),
        "direct_research": direct,
        "photo_readable": bool(
            p.get("portrait") and p.get("portrait_check", {}).get("status") == "image"
        ),
        "any_research": direct
        or bool(
            p.get("recent_topic_evidence")
            or p.get("individual_paper_evidence")
            or p.get("curated_research")
            or (p.get("csrankings") or {}).get("conference_topics")
            or (p.get("public_registry") or {}).get("keywords")
            or (p.get("scholar_interests") or {}).get("topics")
        ),
        "dblp": bool(p.get("dblp")),
        "papers": bool(
            evidence.get("total") or dblp_papers or p.get("individual_paper_evidence")
        ),
        "published_papers": bool(evidence.get("published") or dblp_papers),
        "preprints": bool(evidence.get("preprints")),
        "dblp_papers": dblp_papers,
        "oa_papers": bool(by_source.get("openalex")),
        "s2_papers": bool(by_source.get("semantic_scholar")),
        "home_papers": bool(by_source.get("homepage")),
        "orcid_papers": bool(by_source.get("orcid")),
        "crossref_papers": bool(by_source.get("crossref")),
        "scholar_link": bool(gs.get("url")),
        "scholar": google,
        "openalex": oa,
        "work_backed_citation": oa
        and external["openalex"]
        .get("evidence", {})
        .get("work_check", {})
        .get("shared_titles", 0)
        >= 2,
        "semantic_scholar": ss,
        "any_citation": channels > 0,
        "multiple_citations": channels >= 2,
        "unflagged_citation": channels > 0 and not p.get("citation_review"),
        "group": bool(links.get("lab") or links.get("members")),
        "members": bool(g.get("members_listed")),
        "alumni": bool(alumni),
        "alumni_outcomes": any(x.get("reported_outcomes") for x in alumni),
        "career": any(x.get("experiences") for x in alumni),
        "admissions": bool(ad.get("verified_notices")),
        "guidance": bool(ad.get("guidance")),
        "contact": bool(ad.get("contact")),
        "visitor_policy": any(t.get("visiting") for t in ad.get("guidance", [])),
        "summer": bool(ad.get("summer_or_visiting")),
        "quota": any(
            x.get("phd_planned") is not None or x.get("ms_planned") is not None
            for x in ad.get("historical_cohorts", {}).values()
        ),
        "aggregate": (g.get("asian_student_headcount") or {}).get("count") is not None,
        "aggregate_publications": any(
            x and x.get("count") is not None
            for x in g.get("asian_student_papers_by_year", {}).values()
        ),
    }


def totals(records):
    count = Counter()
    for person in records.values():
        count.update(flags(person))
    return {"records": len(records), **{k: count[k] for k in NAMES}}


def audit(people, prior, pages, *, min_people=10, drop=0.20):
    """Guard against a changing roster disguising a real loss of field coverage."""
    alerts = []
    per_school = {}
    for k, records in people.items():
        before = prior.get(k, {})
        counts = totals(records)
        n = len(records)
        overlap = records.keys() & before.keys()

        def alert(reason, critical=False, **kwargs):
            alerts.append(
                dict(
                    school=k,
                    reason=reason,
                    level="critical" if critical else "warn",
                    **kwargs,
                )
            )

        if not n:
            alert("empty_school", True)
        if not any(s.get("entries", 0) for s in pages.get(k, [])):
            alert("directory_unavailable", True)
        elif any(s.get("error") or s.get("warning") for s in pages[k]):
            alert("partial_directory")
        if len(before) >= min_people and n < len(before) * 0.70:
            alert("roster_loss", True, before=len(before), after=n)
        if n >= min_people:
            if not counts["any_citation"]:
                alert("citation_outage", field="any_citation", count=0, n=n)
            for field, threshold in [
                ("verified_page", 0.30),
                ("photo", 0.50),
                ("direct_research", 0.25),
                ("any_citation", 0.20),
            ]:
                if counts[field] < n * threshold:
                    alert("low_coverage", field=field, count=counts[field], n=n)
            checked = [p for p in records.values() if p.get("portrait_check")]
            if len(checked) >= min_people and counts["photo_readable"] < 0.80 * len(
                checked
            ):
                alert(
                    "low_coverage",
                    field="photo_readable",
                    count=counts["photo_readable"],
                    n=len(checked),
                )
        if len(overlap) >= min_people:
            prev = totals({i: before[i] for i in overlap})
            curr = totals({i: records[i] for i in overlap})
            for field in (
                "photo",
                "verified_page",
                "direct_research",
                "any_citation",
                "dblp",
                "scholar",
                "openalex",
                "semantic_scholar",
            ):
                # A newly added provider is allowed a missing historical denominator.
                if prev[field] - curr[field] >= len(overlap) * drop:
                    alert(
                        "same_id_drop",
                        True,
                        field=field,
                        before=prev[field],
                        after=curr[field],
                        n=len(overlap),
                    )
        per_school[k] = dict(**counts, prior_size=len(before), matched_ids=len(overlap))
    counts = Counter()
    for k, v in per_school.items():
        counts.update(v)
    return dict(
        total=dict(counts),
        schools=per_school,
        alerts=alerts,
        critical=any(a["level"] == "critical" for a in alerts),
        thresholds=dict(
            min_people=min_people, drop_points=drop * 100, roster_drop_fraction=0.30
        ),
    )


def persist(folder, people, prior, pages, day, diagnostics):
    report = audit(people, prior, pages)
    report.update(day=day, metrics=NAMES, source_diagnostics=diagnostics)
    writejson(folder / "质量监控.json", report)
    writejson(
        folder / "引用待核.json",
        [
            dict(
                school=k,
                id=i,
                name=p["name"],
                reasons=p["citation_review"],
                google_scholar=p["google_scholar"],
                other=p.get("citation_metrics", {}),
            )
            for k, records in people.items()
            for i, p in records.items()
            if p.get("citation_review")
        ],
    )
    total = report["total"]
    n = total["records"]
    lines = [
        f"# 采集质量 · {day}",
        "",
        f"覆盖 {len(people)} 校、{n:,} 条学校与导师记录。每条记录同一字段最多计一次。链接和读数分开统计。",
        "",
        "| 字段 | 有值 | 覆盖率 |",
        "|---|---:|---:|",
    ]
    lines.extend(
        f"| {label} | {total[field]:,} | {100 * total[field] / max(1, n):.1f}% |"
        for field, label in NAMES.items()
    )
    lines.extend(
        [
            "",
            "## 分校统计",
            "",
            "| 校名键 | 记录 | 具名页 | 头像 | 直接研究方向 | DBLP | Google Scholar | OpenAlex | Semantic Scholar | 任一总引用 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for k, sc in report["schools"].items():
        lines.append(
            "| "
            + k
            + " | "
            + " | ".join(
                str(sc[f])
                for f in (
                    "records",
                    "verified_page",
                    "photo",
                    "direct_research",
                    "dblp",
                    "scholar",
                    "openalex",
                    "semantic_scholar",
                    "any_citation",
                )
            )
            + " |"
        )
    lines.extend(["", "## 需关注的学校", ""])
    reasons = {
        "empty_school": "没有已核实记录",
        "directory_unavailable": "校方名录均未读到",
        "partial_directory": "有部分名录未读取成功",
        "roster_loss": "学校档案减少超过 30%",
        "low_coverage": "字段覆盖率低",
        "same_id_drop": "同批导师字段覆盖下降至少 20 个百分点",
        "citation_outage": "全校无可用引用读数",
    }
    for a in report["alerts"]:
        reason = reasons[a["reason"]]
        detail = NAMES.get(a.get("field"), "")
        value = (
            f" {a['count']}/{a['n']}"
            if "count" in a
            else (f" {a['before']} → {a['after']}" if "before" in a else "")
        )
        lines.append(f"- {a['school']} · {reason}　{detail}{value}")
    if not report["alerts"]:
        lines.append("此次没有触发阈值。")
    lines.extend(
        [
            "",
            "头像地址和图片文件头分开统计，文件头只能确认格式。三种引文索引采用各自的作者总数，按有值的导师取并集，不累加不同来源的引用。查看同目录的质量监控.json 可核查阈值和各来源状态。",
        ]
    )
    (folder / "质量监控.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report
