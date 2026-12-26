"""Original faculty dossier format and field coverage definitions."""

import re
import unicodedata
from urllib.parse import urlencode, urlsplit


def link(t, u):
    return (
        "["
        + t.replace("[", "(").replace("]", ")")
        + "]("
        + u.replace(" ", "%20").replace(")", "%29")
        + ")"
        if u
        else t
    )


def filename(r):
    lab = re.sub(
        "[^A-Za-z0-9-]",
        "-",
        unicodedata.normalize("NFKD", r["name"]).encode("ascii", "ignore").decode(),
    )
    return (
        "people/" + re.sub("-+", "-", lab).strip("-") + "--" + r["id"].rsplit("-", 1)[1]
    )


def gmd(g):
    if "years" in g:
        return ["组页收录范围为 " + g["scope"], link("组论文来源", g["source"])] + [
            str(v["year"])
            + " 年，导师署名 "
            + str(v["pi_coauthored"])
            + " / 组页列出 "
            + str(v["listed_works"])
            + " 篇。"
            for v in g["years"]
            if v["listed_works"] is not None
        ]
    return [g["scope"], link("共享组论文页", g["source"])] + [
        str(v["year"])
        + " 年，导师个人页 "
        + str(v["pi_page_titles"])
        + " 篇；共享组页 "
        + (
            "分母待核"
            if v["group_page_titles"] is None
            else str(v["group_page_titles"])
            + " 篇，Tianyu Gao 署名 "
            + str(v["group_page_with_tianyu_gao"])
            + " 篇"
        )
        + "。"
        for v in g["annual"]
    ]


def human(r, school_zh, roletext, programs, start_year, end_year):
    b = r["dblp"]
    g = r["group"]
    a = r["admissions"]
    gs = r["google_scholar"]
    ti = r["title"]
    sl = r["roster_sources"]
    ll = [
        "# " + r["name"],
        school_zh + " · " + roletext[r["role_group"]] + " · 采集于 " + r["as_of"],
    ]
    ap = r["current_appointment"]
    ll.append("**现任依据**　" + ap["as_of"] + " · " + link("任职来源", ap["source"]))
    if ap.get("quote"):
        ll.append("来源原文　" + ap["quote"])
    if ap.get("note"):
        ll.append(ap["note"])
    if ap.get("corroborating_sources"):
        ll.append(
            "交叉来源　"
            + " · ".join(
                link("依据 " + str(i + 1), u)
                for i, u in enumerate(ap["corroborating_sources"])
            )
        )
    refresh = r.get("refresh") or {}
    if refresh:
        ll.append(
            "本轮检查于 "
            + refresh["attempted_on"]
            + "。"
            + (
                "本轮校方名录列名。"
                if refresh["official_directory_seen"]
                else "其上次具名任职依据见上。"
            )
        )
    if ti:
        ll.append(
            "**公开职称**　" + ti["value"] + "　" + link("职称来源", ti["source"])
        )
    for secondary in r.get("other_official_titles", []):
        if secondary != ti:
            ll.append(
                "**校级档案另列**　"
                + secondary["value"]
                + "　"
                + link("校级职称来源", secondary["source"])
            )
    if r.get("appointment_status"):
        status = r["appointment_status"]
        ll.append(status["note"] + "　" + link("任职时间来源", status["source"]))
    if r["roster_categories"]:
        ll.append("**名录分类**　" + " / ".join(r["roster_categories"]))
    if r["roster_snapshot"]:
        ll.append("院系名录快照日期为 " + r["roster_snapshot"] + "。")
    if r["also_listed_as"]:
        ll.append("**公开姓名写法**　" + " / ".join(r["also_listed_as"]))
    ll.append(" · ".join(link("名录 " + str(i + 1), u) for i, u in enumerate(sl)))
    if r["person_pages_read"]:
        ll.append(
            "**已读个人页面**　"
            + " · ".join(
                link(urlsplit(u).hostname or "主页", u)
                for u in r["person_pages_read"][:7]
            )
        )
    if r["portrait"]:
        ll.append(
            link("头像原始 URL", r["portrait"]["url"])
            + " · "
            + link("图片所在页", r["portrait"]["source"])
        )
        if r.get("portrait_check") and r["portrait_check"]["status"] != "image":
            ll.append(
                "本轮未确认图片可读取，状态为 " + r["portrait_check"]["status"] + "。"
            )
    else:
        ll.append("头像 URL 待核。")
    ll += ["## 研究方向与近期论文"]
    if r["curated_research"]:
        ll.append(
            r["curated_research"]["summary"]
            + "　"
            + " · ".join(
                link("依据 " + str(i + 1), u)
                for i, u in enumerate(r["curated_research"]["sources"] or [])
            )
        )
    for topic_src in dict.fromkeys(t["source"] for t in r["official_topics"]):
        ll.append(
            "**官网列出的方向**　"
            + " / ".join(
                q["value"] for q in r["official_topics"] if q["source"] == topic_src
            )
            + "　"
            + link("来源", topic_src)
        )
    for v in r["research_statements"]:
        ll.append(v["quote"] + "　" + link("原页", v["source"]))
    for item, key, label in [
        (r.get("public_registry"), "keywords", "ORCID 关键词"),
        (r.get("scholar_interests"), "topics", "Scholar 研究兴趣"),
    ]:
        if item and item.get(key):
            ll.append(link(label, item["source"]) + "　" + " / ".join(item[key]))
    if r["recent_topic_evidence"]:
        ll.append(
            "**近年论文题名中的主题**　"
            + "，".join(
                x["label"] + "（" + str(x["matched_titles"]) + " 篇）"
                for x in r["recent_topic_evidence"]
            )
            + "。匹配词可重叠；具体论文键见个人 JSON。"
        )
    pe = r.get("paper_evidence") or {}
    if pe.get("total"):
        labels = {
            "published": "有发表标记",
            "preprint": "预印本",
            "other": "发表状态待核",
        }
        ll.append(
            f"**近五年去重检索结果**　共 {pe['total']} 篇，其中 {pe['published']} 篇有发表标记，{pe['preprints']} 篇预印本，{pe['unclassified']} 篇状态待核。完整的逐篇来源见分校 works 文件。"
        )
        ll.append(
            "\n".join(
                f"- {w['year']} · {labels[w['kind']]} · "
                + link(w["title"], w["url"])
                + " · "
                + ", ".join(w["sources"])
                + (
                    f" · 合并 {w['version_count']} 条版本记录"
                    if w.get("version_count")
                    else ""
                )
                for w in pe["recent"]
            )
        )
    if b:
        ll.append(
            "**DBLP 收录会议和期刊论文**　累计 "
            + str(b["indexed_total"])
            + " 篇。"
            + "，".join(y + " 年 " + str(v) + " 篇" for y, v in b["annual"].items())
            + "。　"
            + link("具名作者档案", b["url"])
        )
        if b["recent_papers"] and not pe.get("total"):
            ll.append(
                "\n".join(
                    "- "
                    + str(p["year"])
                    + " · "
                    + p["venue"]
                    + " · "
                    + link(p["title"], p["url"])
                    for p in b["recent_papers"]
                )
            )
    else:
        if r.get("dblp_candidate_for_review"):
            check = r["dblp_candidate_for_review"]
            reason = (
                "该 DBLP 条目标为同名消歧页。"
                if check["status"] == "dblp_disambiguation_page"
                else "该姓名条目缺少足够的独立身份依据。"
            )
            ll.append(
                reason
                + "累计篇数与逐年总数待核。　"
                + link("待核 DBLP 条目", check["url"])
            )
        else:
            ll.append("DBLP 作者身份或论文口径待核。")
    if r.get("individual_paper_evidence"):
        ll.append(
            "**能在个人页面单篇复核的论文**　以下列出近年最多十篇，完整单篇记录在 JSON。"
        )
        ll.append(
            "\n".join(
                "- "
                + str(p["year"])
                + " · "
                + link(p["title"], p["url"])
                + " · "
                + link("个人页证据", p["faculty_evidence_url"])
                for p in r["individual_paper_evidence"][:10]
            )
        )
    if b and b.get("first_party_examples"):
        ll.append(
            "**论文归属核对**　"
            + " · ".join(
                link(x["title"], x["faculty_evidence_url"])
                for x in b["first_party_examples"][:2]
            )
        )
    if gs["url"]:
        ll.append(
            "**Google Scholar 总引用**　"
            + (
                str(gs["total_citations"]) + "，读取于 " + gs["observed_at"]
                if gs["total_citations"] is not None
                else "未取得具名档案的总引用数"
            )
            + "。　"
            + link("Google Scholar", gs["url"])
        )
    if gs.get("measurement_evidence"):
        proof = gs["measurement_evidence"]
        ll.append(
            "引用读数来自主页链接的 Scholar 统计组件。"
            + link("读数所在页", proof["source"])
        )
    for report in r.get("refresh", {}).get("citation_reports", []):
        if report["kind"] == "reported_lower_bound":
            ll.append(
                "主页披露的引用下界　"
                + report["quote"]
                + "　"
                + link("原页", report["source"])
            )
    if gs.get("check") and gs["check"]["status"] != "verified":
        ll.append("本轮引用核对状态　" + gs["check"]["status"] + "。")
    if not gs["url"]:
        ll.append("Google Scholar 档案与引用读数待核。")
    for field, label in [
        ("openalex", "OpenAlex"),
        ("semantic_scholar", "Semantic Scholar"),
    ]:
        measurement = r.get("citation_metrics", {}).get(field, {})
        if measurement.get("total_citations") is not None:
            suffix = "（保留历史观测）" if measurement["status"] == "retained" else ""
            ll.append(
                "**"
                + label
                + " 总引用**　"
                + str(measurement["total_citations"])
                + "，读取于 "
                + measurement["observed_at"]
                + suffix
                + "　"
                + link("作者档案", measurement["url"])
            )
            audit = measurement.get("evidence", {}).get("work_check")
            if audit:
                ll.append(
                    f"该来源有 {audit['qualified_works']} 条近年署名符合筛选条件，其中有 {audit['shared_titles']} 个题名能在其他来源核对。累计引用按单个作者档案列出，不能保证涵盖其全部论文。"
                )
    if r.get("citation_review"):
        ll.append("不同来源的读数或作者身份待复核，原因见个人 JSON。")
    if gs.get("faculty_profile_reported_lower_bound"):
        sec = gs["faculty_profile_reported_lower_bound"]
        ll.append(sec["status"] + "　" + link("院校档案", sec["source"]))
    if r["csrankings"] and r["csrankings"].get("conference_topics"):
        ll.append(
            "**CSRankings 会议对应的方向**　"
            + " / ".join(a["label"] for a in r["csrankings"]["conference_topics"])
            + "。"
            + link("会议与作者记录", r["csrankings"]["venue_source"])
        )
    if r["csrankings"]:
        ll.append(
            "**CSRankings**　"
            + r["csrankings"]["listed_name"]
            + " · "
            + r["csrankings"]["affiliation"]
            + "。　"
            + link("作者表", r["csrankings"]["source"])
        )
    ll += ["## 研究组、成员与去向"]
    if g["links"]:
        ll.append(
            " · ".join(
                link(
                    {
                        "lab": "实验室",
                        "members": "成员页",
                        "join": "加入方式",
                        "publications": "发表页",
                    }.get(t, t),
                    u,
                )
                for t, u in g["links"].items()
            )
        )
    if g["members_listed"]:
        ll.append(
            g["member_scope"]
            + "\n\n"
            + "\n".join(
                "- "
                + z["name"]
                + " · "
                + z["listed_role"]
                + "　"
                + link("出处", z["source"])
                for z in g["members_listed"]
            )
        )
    if g["alumni_outcomes"]:
        ll.append(
            "**网页记载的校友去向**\n\n"
            + "\n".join(
                "- "
                + (
                    z.get("quote")
                    or " · ".join(
                        str(v) for v in z.get("details", {}).values() if v is not None
                    )
                )
                + "　"
                + link("出处", z["source"])
                for z in g["alumni_outcomes"]
            )
        )
    if g["group_publication_counts"]:
        ll.extend(gmd(g["group_publication_counts"]))
    if (
        not g["members_listed"]
        and not g["alumni_outcomes"]
        and not g["group_publication_counts"]
    ):
        ll.append("组员、校友去向和全组论文分母待核。")
    for row in g.get("alumni_profiles", []):
        ll.append(
            "**"
            + row["name"]
            + "**　"
            + str(row.get("degree") or "学位待核")
            + "　"
            + link("导师或课题组名单", row["roster_evidence"][0]["source"])
        )
        ll.append(row["roster_evidence"][0]["quote"])
        for evidence in row.get("reported_outcomes", []):
            if evidence["quote"] != row["roster_evidence"][0]["quote"]:
                ll.append(
                    "名单记载的去向　"
                    + evidence["quote"]
                    + "　"
                    + link("出处", evidence["source"])
                )
        if row.get("profile"):
            ll.append(link("具名学生资料", row["profile"]))
        if row.get("retained_history") or row.get("status") == "roster_not_reconfirmed":
            ll.append(
                "以下保留上次证据。最近核实日期 "
                + str(row.get("evidence_observed_at") or "待核")
                + "。"
            )
        if row.get("experiences"):
            ll.extend(
                "- "
                + z["quote"]
                + "　"
                + link("经历来源", z["source"])
                + (
                    "（上次观测 " + str(z.get("observed_at") or "待核") + "）"
                    if z.get("retained_history")
                    else ""
                )
                for z in row["experiences"]
            )
        else:
            ll.append("个人学历及任职经历待核。")
    group_check = g.get("evidence_check", {})
    if group_check:
        ll.append(
            "课题组与毕业生资料本轮检查于 "
            + group_check["checked_at"]
            + "，逐页访问状态见 JSON。"
        )
    head = g.get("asian_student_headcount")
    if head and head.get("count") is not None:
        ll.append(
            "**组内亚裔学生**　"
            + str(head["year"])
            + " 年 "
            + str(head["count"])
            + " 人"
            + (
                " / 全组 " + str(head["total"]) + " 名学生"
                if head.get("total") is not None
                else ""
            )
            + "。"
            + link("组级自报统计", head["sources"][0])
        )
    else:
        ll.append("组内亚裔学生人数及占比待核。")
    series = g.get("asian_student_papers_by_year", {})
    if not any(v and v.get("count") is not None for v in series.values()):
        ll.append("近五年亚裔学生署名论文数待核。")
    for year, observation in series.items():
        if observation and observation.get("count") is not None:
            ll.append(
                str(year)
                + " 年亚裔学生署名论文 "
                + str(observation["count"])
                + " 篇"
                + (
                    " / 全组 " + str(observation["total"]) + " 篇"
                    if observation.get("total") is not None
                    else ""
                )
                + "。"
                + link("组级统计来源", observation["sources"][0])
            )
    if gs.get("check") and gs["check"]["status"] != "verified":
        ll.append(
            "Google Scholar 本轮未取得可核实读数。访问与身份核对状态见个人 JSON。"
        )
    ll += ["## 暑研与学位招生"]
    su = a["summer_or_visiting"]
    if su:
        ll.append(
            "**暑研或访问**　"
            + su["note"]
            + "　"
            + link("条件", su["source"])
            + (
                " · " + link("申请入口", su["application_url"])
                if su.get("application_url")
                else ""
            )
        )
    elif not a["visitor_evidence_for_review"]:
        ll.append("导师个人暑研意向待核。学校项目入口见下。")
    for z in a["visitor_evidence_for_review"]:
        ll.append(
            "**待核对周期的访问线索**　" + z["quote"] + "　" + link("原文", z["source"])
        )
    for v in a["verified_notices"]:
        exact = (
            "（"
            + str(v["planned_min"])
            + (
                "–" + str(v["planned_max"])
                if v.get("planned_max") != v["planned_min"]
                and v.get("planned_max") is not None
                else "+ "
                if v.get("planned_max") is None
                else ""
            )
            + " 人）"
            if v.get("planned_min") is not None
            else (
                "（至多 " + str(v["planned_max"]) + " 人）"
                if v.get("planned_max") is not None
                else ""
            )
        )
        if v.get("quota_needs_recheck"):
            exact += "（原公告的名额，本轮未重获数字）"
        if v.get("needs_recheck"):
            exact += "（原公告，本轮未重获）"
        ll.append(
            "**"
            + str(v.get("term_label") or v["year"])
            + " "
            + v["degree"]
            + exact
            + "**　"
            + v["note"]
            + "　"
            + link("原文", v["source"])
        )
    for z in a["dated_evidence_for_review"]:
        ll.append(
            "**带日期的原文线索**　" + z["quote"] + "　" + link("原文", z["source"])
        )
    if a.get("contact"):
        ll.append(
            a["contact"]["policy"] + "　" + link("联系政策", a["contact"]["source"])
        )
    if a.get("guidance"):
        ll.append("**申请指引原文**　请核对适用对象与年份。这些指引不代表当前有名额。")
        for tip in a["guidance"][:5]:
            ll.append(tip["quote"] + "　" + link("原文", tip["source"]))
    ll.append(
        str(start_year)
        + "–"
        + str(end_year)
        + " 各年的博士、硕士计划名额、offers、入学数分别写入个人 JSON。空值表示未核实。"
    )
    for y, h in a["historical_cohorts"].items():
        if h.get("observed_program_or_group_entries_lower_bound"):
            ll.append(str(y) + " 年可核实的入学／组员下限见 JSON 及逐条来源。")
    ll.append(
        "**本校入口**　" + " · ".join(link(x["title"], x["url"]) for x in programs[:5])
    )
    ll.append("## 社区补充")
    if r["community_notes"]:
        for v in r["community_notes"]:
            ll.append(
                v["date"]
                + " · "
                + v["kind"]
                + "。"
                + v["summary"]
                + " "
                + v["verification"]
                + "　"
                + link(v["platform"], v["url"])
            )
    else:
        ll.append("本档案暂无经核对、能归到此人的经历或评价。")
    ll.append(
        link("水源站内按姓名检索", lookup(r["name"]))
        + " · "
        + link(
            "检索一亩三分地的公开索引",
            "https://www.google.com/search?"
            + urlencode({"q": 'site:1point3acres.com/bbs "' + r["name"] + '"'}),
        )
    )
    return "\n\n".join(ll) + "\n"


def counts(rr):
    d = dict(
        personnel=len(rr),
        directory=sum(r["scope_basis"] == "official_directory_or_program" for r in rr),
        supplement=sum(r["scope_basis"] == "self_report_crosscheck" for r in rr),
        title=sum(bool(r["title"]) for r in rr),
        read_person_page=sum(bool(r["person_pages_read"]) for r in rr),
        photo=sum(bool(r["portrait"]) for r in rr),
        research=sum(
            bool(
                r["official_topics"]
                or r["research_statements"]
                or r["recent_topic_evidence"]
                or r.get("individual_paper_evidence")
                or (r.get("public_registry") or {}).get("keywords")
                or (r.get("scholar_interests") or {}).get("topics")
                or r["curated_research"]
                or (r["csrankings"] or {}).get("conference_topics")
            )
            for r in rr
        ),
        dblp=sum(bool(r["dblp"]) for r in rr),
        partial_paper_profiles=sum(
            bool(r.get("individual_paper_evidence")) for r in rr
        ),
        partial_paper_rows=sum(len(r.get("individual_paper_evidence", [])) for r in rr),
        ambiguous_paper_profiles=sum(
            (r.get("dblp_candidate_for_review") or {}).get("status")
            == "dblp_disambiguation_page"
            for r in rr
        ),
        unconfirmed_paper_profiles=sum(
            (r.get("dblp_candidate_for_review") or {}).get("status")
            == "insufficient_independent_identity_evidence"
            for r in rr
        ),
        csrankings=sum(bool(r["csrankings"]) for r in rr),
        scholar_link=sum(bool(r["google_scholar"]["url"]) for r in rr),
        scholar_count=sum(
            r["google_scholar"]["total_citations"] is not None for r in rr
        ),
        lab_members=sum(bool(r["group"]["members_listed"]) for r in rr),
        alumni=sum(bool(r["group"]["alumni_outcomes"]) for r in rr),
        alumni_named_faculty=sum(bool(r["group"].get("alumni_profiles")) for r in rr),
        alumni_named_records=sum(
            len(r["group"].get("alumni_profiles", [])) for r in rr
        ),
        former_phd_records=sum(
            a.get("degree") == "PhD"
            for r in rr
            for a in r["group"].get("alumni_profiles", [])
        ),
        phd_with_experiences=sum(
            a.get("degree") == "PhD" and bool(a.get("experiences"))
            for r in rr
            for a in r["group"].get("alumni_profiles", [])
        ),
        alumni_with_reported_outcomes=sum(
            bool(a.get("reported_outcomes"))
            for r in rr
            for a in r["group"].get("alumni_profiles", [])
        ),
        alumni_verified_careers=sum(
            bool(a.get("experiences"))
            for r in rr
            for a in r["group"].get("alumni_profiles", [])
        ),
        alumni_verified_career_faculty=sum(
            any(a.get("experiences") for a in r["group"].get("alumni_profiles", []))
            for r in rr
        ),
        asian_headcount_published=sum(
            (r["group"].get("asian_student_headcount") or {}).get("count") is not None
            for r in rr
        ),
        asian_paper_series_published=sum(
            any(
                v and v.get("count") is not None
                for v in r["group"].get("asian_student_papers_by_year", {}).values()
            )
            for r in rr
        ),
        scholar_fresh=sum(
            (r["google_scholar"].get("check") or {}).get("status") == "verified"
            for r in rr
        ),
        lab_publications=sum(bool(r["group"]["group_publication_counts"]) for r in rr),
        summer_curated=sum(bool(r["admissions"]["summer_or_visiting"]) for r in rr),
        summer_lead=sum(
            bool(r["admissions"]["visitor_evidence_for_review"]) for r in rr
        ),
        confirmed_season_note=sum(
            bool(r["admissions"]["verified_notices"]) for r in rr
        ),
        historical_planned=sum(
            any(
                h["phd_planned"] or h["ms_planned"]
                for h in r["admissions"]["historical_cohorts"].values()
            )
            for r in rr
        ),
        historical_enrollment_lower_bound=sum(
            any(
                h.get("observed_program_or_group_entries_lower_bound")
                for h in r["admissions"]["historical_cohorts"].values()
            )
            for r in rr
        ),
        community=sum(bool(r["community_notes"]) for r in rr),
    )
    return d


def lookup(name):
    return "https://shuiyuan.sjtu.edu.cn/search?" + urlencode({"q": '"' + name + '"'})
