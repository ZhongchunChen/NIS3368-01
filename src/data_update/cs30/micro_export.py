"""Offline subject release with source trails, a separate review queue and optional CS overlap."""

from __future__ import annotations

import csv
import json
import re
import zipfile
from collections import Counter, defaultdict

from .engine import CODE
from .evidence import names_for, normname
from .link_review import canonical
from .microelectronics import LABELS
from .net import weburl, writejson
from .profile_fields import same_name

TIERS = {
    "both": "页面与论文同向",
    "direct": "页面明确",
    "papers": "多篇论文支持",
    "label": "短标签待复核",
    "review": "待核",
    "outside": "未入选",
}
ROLES = {
    "visiting_or_on_leave": "访问或休假岗位",
    "program_faculty_unspecified": "项目教师，职级未列",
    "professorial_or_core": "教授序列",
    "teaching_or_practice": "教学或实践",
    "research_appointment": "研究岗位",
    "affiliate_or_adjunct": "关联或兼职",
}
COMPARE = {
    "strong": "同校标识一致",
    "name": "同校姓名相符",
    "ambiguous": "可能重合",
    "unmatched": "同校未匹配",
    "none": "未对照",
}
SELECT = {"both", "direct", "papers", "label"}


def ids(p):
    for key, field in (("dblp", "pid"), ("google_scholar", "url")):
        if uid := (p.get(key) or {}).get(field):
            yield (key, uid)
    oa = p.get("citation_metrics", {}).get("openalex", {})
    if oa.get("status") == "verified" and oa.get("author_id"):
        yield ("openalex", oa["author_id"])
    for k in ("personal_homepage", "official_profile"):
        if weburl(p.get(k)):
            yield ("site", canonical(p[k]))


def index(baseline, schools):
    """Only identities are read. Baseline titles, publications and topics cannot enter the cohort."""
    registry = json.loads((baseline / "覆盖与来源.json").read_bytes())
    lookup = {}
    for sc in registry["schools"]:
        k = sc["school_key"]
        if k not in schools:
            continue
        with zipfile.ZipFile(baseline / "分校压缩包" / sc["package"]) as z:
            records = [
                json.loads(line)
                for line in z.read("faculty.jsonl").splitlines()
                if line
            ]
        by_id = defaultdict(set)
        names = []
        for p in records:
            for v in ids(p):
                by_id[v].add(p["id"])
            for n in names_for(p):
                names.append((p["id"], n, normname(n)))
        lookup[k] = (by_id, names, len(records))
    if set(lookup) != set(schools):
        raise ValueError("Missing schools from comparison release")
    return lookup


def overlap(p, lookup):
    if not lookup:
        return "none", []
    by_id, other, _ = lookup[p["school_key"]]
    strong = {rid for uid in ids(p) for rid in by_id.get(uid, ())}
    exact = {
        rid
        for n in names_for(p)
        for rid, m, norm in other
        if norm and normname(n) == norm
    }
    if len(strong | exact) > 1:
        return "ambiguous", sorted(strong | exact)
    if strong:
        return "strong", sorted(strong)
    if exact:
        return "name", sorted(exact)
    possible = {rid for n in names_for(p) for rid, m, _ in other if same_name(n, m)}
    return ("ambiguous" if possible else "unmatched"), sorted(possible)


def readings(p):
    values = {}
    for label, key in (
        ("OpenAlex", "openalex"),
        ("Google Scholar", "google_scholar"),
        ("Semantic Scholar", "semantic_scholar"),
    ):
        m = (
            p.get("google_scholar", {})
            if key == "google_scholar"
            else p.get("citation_metrics", {}).get(key, {})
        )
        if (
            not m
            or type(m.get("total_citations")) is not int
            or not weburl(m.get("url"))
        ):
            continue
        if key == "google_scholar":
            if not m.get("identity_source") or m.get("measurement_source") not in (
                "scholar_profile",
                "linked_profile_widget",
            ):
                continue
        elif m.get("status") != "verified":
            continue
        values[label] = {
            "value": m["total_citations"],
            "url": weburl(m["url"]),
            "date": m.get("observed_at"),
        }
    return values


def row(p, v, school, match):
    photo = p.get("portrait_check") or {}
    oa = p.get("citation_metrics", {}).get("openalex", {})
    citations = oa.get("total_citations") if oa.get("status") == "verified" else None
    page = p.get("official_profile")
    sources = readings(p)
    p["verified_counts"] = sources
    lab_sections = sorted(
        {
            q["section"]
            for x in p.get("laboratory_links", [])
            for q in x.get("pages", [])
        }
    )
    verified = bool(p.get("named_school_page")) or bool(
        page
        and any(
            canonical(page) == canonical(u)
            for u in p["refresh"].get("named_profile_pages", [])
        )
    )
    quotes = []
    seen = set()
    for e in sorted(
        v["evidence"], key=lambda x: (not bool(x["terms"]), x["kind"] == "area")
    ):
        if e["excerpt"].casefold() in seen:
            continue
        seen.add(e["excerpt"].casefold())
        quotes.append([e["excerpt"], weburl(e["source"]), list(e["terms"])])
    papers = [
        [w["year"], w["title"], weburl(w["url"]), list(w["terms"]), w["kind"]]
        for w in v["topical_papers"]
    ]
    return {
        "id": p["id"],
        "school": school["short"],
        "k": p["school_key"],
        "name": p["name"],
        "title": p["title"]["value"],
        "role": "任职待核"
        if v.get("role_review")
        else ROLES.get(p["role_group"], "其他"),
        "tier": v["tier"],
        "tags": v["tags"],
        "related": v["related"],
        "proof": quotes,
        "papers": papers,
        "total": (p.get("paper_evidence") or {}).get("total", 0),
        "profile": weburl(page),
        "named": verified,
        "home": weburl(p.get("personal_homepage")),
        "labs": p.get("laboratory_links", []),
        "roster": weburl(p["current_appointment"]["source"]),
        "photo": weburl(photo.get("source"))
        if photo.get("status") == "image"
        else None,
        "citations": citations,
        "oa": weburl(oa.get("url")) if citations is not None else None,
        "match": match,
        "readings": sources,
        "sections": lab_sections,
        "has_pi_evidence": any(
            bool(x.get("investigator")) for x in p.get("laboratory_links", [])
        ),
        "published": (p.get("paper_evidence") or {}).get("published", 0),
        "rank_source": p.get("role_group"),
        "groups": p.get("roster_categories", []),
    }


def save_csv(path, head, rows):
    def safe(v):
        if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + v
        return v

    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(head)
        writer.writerows([safe(v) for v in r] for r in rows)


def faculty_csv(path, rows):
    head = [
        "学校",
        "姓名",
        "职称",
        "岗位",
        "入选依据",
        "方向",
        "交叉方向线索",
        "任职出处",
        "名录所链页面",
        "已核名",
        "个人主页",
        "实验室入口",
        "实验室出处",
        "照片",
        "近五年论文",
        "方向命中篇数",
        "OpenAlex 作者总引用",
        "引用出处",
        "CS 对照",
        "方向原文",
        "方向出处",
        "相关论文示例",
        "论文链接",
        "ID",
        "Google Scholar 总引用",
        "Semantic Scholar 总引用",
        "所有引用出处",
        "已核实验室页面",
        "院系与项目",
        "有发表标记论文",
    ]

    def fields(r):
        q = next(iter(r["proof"]), ["", ""])
        w = next(iter(r["papers"]), [None, "", ""])
        return [
            r["school"],
            r["name"],
            r["title"],
            r["role"],
            TIERS[r["tier"]],
            " / ".join(LABELS[t] for t in r["tags"]),
            " / ".join(r["related"]),
            r["roster"],
            r["profile"],
            "是" if r["named"] else "否",
            r["home"],
            " | ".join(v["url"] for v in r["labs"]),
            " | ".join(v["source"] for v in r["labs"]),
            r["photo"],
            r["total"],
            len(r["papers"]),
            r["citations"],
            r["oa"],
            COMPARE[r["match"]],
            q[0],
            q[1],
            w[1],
            w[2],
            r["id"],
            r["readings"].get("Google Scholar", {}).get("value"),
            r["readings"].get("Semantic Scholar", {}).get("value"),
            " | ".join(k + " " + v["url"] for k, v in r["readings"].items()),
            " | ".join(
                q["url"]
                for lab in r["labs"]
                for q in lab.get("pages", [])
                if q["section"] != "home"
            ),
            " | ".join(r["groups"]),
            r["published"],
        ]

    save_csv(path, head, map(fields, rows))


def totals(rows):
    n = len(rows)
    counts = {
        "appointment": sum(bool(r["roster"]) for r in rows),
        "official_profile": sum(bool(r["profile"]) for r in rows),
        "named_profile": sum(r["named"] for r in rows),
        "photo": sum(bool(r["photo"]) for r in rows),
        "lab": sum(bool(r["labs"]) for r in rows),
        "home_or_lab": sum(bool(r["labs"] or r["home"]) for r in rows),
        "personal_homepage": sum(bool(r["home"]) for r in rows),
        "direct_topic": sum(r["tier"] in ("both", "direct", "label") for r in rows),
        "publications": sum(bool(r["total"]) for r in rows),
        "topical_publications": sum(bool(r["papers"]) for r in rows),
        "openalex": sum(r["citations"] is not None for r in rows),
        "citation_any": sum(bool(r["readings"]) for r in rows),
        "google_scholar": sum("Google Scholar" in r["readings"] for r in rows),
        "semantic_scholar": sum("Semantic Scholar" in r["readings"] for r in rows),
        "published": sum(bool(r["published"]) for r in rows),
        "lab_person": sum(r["has_pi_evidence"] for r in rows),
        **{
            "lab_" + section: sum(section in r["sections"] for r in rows)
            for section in ["publications", "research", "people", "join", "pi"]
        },
    }
    return {
        "count": n,
        "fields": counts,
        "percent": {k: round(100 * v / n, 1) if n else None for k, v in counts.items()},
        "evidence": dict(Counter(r["tier"] for r in rows)),
        "roles": dict(Counter(r["role"] for r in rows)),
        "vs_cs": dict(Counter(r["match"] for r in rows)),
        "tracks": dict(Counter(t for r in rows for t in r["tags"])),
    }


def public_locators(work):
    """Publisher download signatures expire. Keep the stable DOI or unsigned path."""

    def clean(node):
        if isinstance(node, list):
            for item in node:
                clean(item)
        if isinstance(node, dict):
            for k, v in node.items():
                if (
                    isinstance(v, str)
                    and v.startswith(("https://", "http://"))
                    and re.search(
                        r"[?&](?:access_token|token|signature|x-amz-signature|api_key)=",
                        v,
                        re.IGNORECASE,
                    )
                ):
                    doi = node.get("doi") or work.get("doi")
                    node[k] = "https://doi.org/" + doi if doi else v.split("?", 1)[0]
                elif isinstance(v, (list, dict)):
                    clean(v)

    clean(work)


def publish(dest, state, works, details, decisions, schools, specs, baseline=None):
    profiles = {i: p for g in state["people"].values() for i, p in g.items()}
    assert (
        len(profiles) == sum(map(len, state["people"].values()))
        and profiles.keys() == decisions.keys()
    )
    lookup = index(baseline, schools) if baseline else {}
    rows = []
    matches = {}
    for i, p in profiles.items():
        v = decisions[i]
        if v["tier"] == "outside":
            continue
        status, old = overlap(p, lookup)
        matches[i] = {"status": status, "possible_ids": old}
        rows.append(row(p, v, schools[p["school_key"]], status))
    rows.sort(key=lambda r: (list(TIERS).index(r["tier"]), r["school"], r["name"]))
    selected = [r for r in rows if r["tier"] in SELECT]
    review = [r for r in rows if r["tier"] == "review"]
    picked = {r["id"] for r in selected}
    papers = [w for group in works.values() for w in group if w["faculty_id"] in picked]
    for article in papers:
        public_locators(article)
    topic = {
        (r["id"], w["work_id"]): list(w["terms"])
        for r in selected
        for w in decisions[r["id"]]["topical_papers"]
    }
    if Counter(w["faculty_id"] for w in papers) != Counter(
        {r["id"]: r["total"] for r in selected}
    ):
        raise ValueError("Publication ledger mismatch")
    counts = {}
    for k, school in schools.items():
        counts[k] = dict(
            school=school["short"],
            area_only=bool(specs[k].get("area_directory")),
            cards=len(state["rosters"][k]),
            current=len(state["people"][k]),
            review=sum(r["k"] == k for r in review),
            **totals([r for r in selected if r["k"] == k]),
        )
    info = dict(
        day=details["day"],
        profiles_only=details["profiles_only"],
        schools=counts,
        labels=LABELS,
        tiers=TIERS,
        comparison=COMPARE,
        cs_rows=sum(v[-1] for v in lookup.values()) if lookup else None,
        cards=sum(map(len, state["rosters"].values())),
        current=len(profiles),
        review=len(review),
        excluded=len(profiles) - len(rows),
        associations=len(papers),
        distinct_works=len({w["work_id"] for w in papers}),
        topical_associations=len(topic),
        topical_works=len({wid for i, wid in topic}),
        without_short_labels=totals([r for r in selected if r["tier"] != "label"]),
        sources_with_papers=dict(
            Counter(
                source
                for i in picked
                for source, count in (profiles[i].get("paper_evidence") or {})
                .get("sources", {})
                .items()
                if count
            )
        ),
        **totals(selected),
    )
    info["source_warnings"] = [
        m
        for pages in state["pages"].values()
        for m in pages
        if m.get("error")
        or m.get("warning")
        or m.get("original_error")
        or not m.get("entries")
    ]
    dest.mkdir(parents=True, exist_ok=False)
    writejson(dest / "覆盖率.json", info)
    writejson(
        dest / "采集记录.json",
        {"run": details, "directories": state["pages"], "sources": specs},
    )
    faculty_csv(dest / "微电子导师.csv", selected)
    faculty_csv(dest / "排除短标签.csv", [r for r in selected if r["tier"] != "label"])
    faculty_csv(dest / "待核候选.csv", review)
    save_csv(
        dest / "分校覆盖.csv",
        [
            "学校",
            "名录类型",
            "名录卡片",
            "任职初筛通过",
            "入选",
            "待核",
            "页面与论文同向",
            "页面明确",
            "多篇论文支持",
            "短标签待复核",
            "照片",
            "单独主页",
            "实验室",
            "主页或实验室",
            "论文",
            "方向相关论文",
            "OpenAlex 引用",
            "同校CS未匹配",
            "已发表",
            "至少一个总引用",
            "Google Scholar",
            "Semantic Scholar",
            "实验室具名证据",
            "实验室论文页",
            "实验室成员页",
            "实验室方向页",
            "实验室加入页",
        ],
        (
            [
                v["school"],
                "专题" if v["area_only"] else "院系",
                v["cards"],
                v["current"],
                v["count"],
                v["review"],
                *[
                    v["evidence"].get(t, 0)
                    for t in ("both", "direct", "papers", "label")
                ],
                *[
                    v["fields"][k]
                    for k in (
                        "photo",
                        "personal_homepage",
                        "lab",
                        "home_or_lab",
                        "publications",
                        "topical_publications",
                        "openalex",
                    )
                ],
                v["vs_cs"].get("unmatched", 0) if lookup else None,
                *[
                    v["fields"][k]
                    for k in (
                        "published",
                        "citation_any",
                        "google_scholar",
                        "semantic_scholar",
                        "lab_person",
                        "lab_publications",
                        "lab_people",
                        "lab_research",
                        "lab_join",
                    )
                ],
            ]
            for v in counts.values()
        ),
    )

    def ledger(name, records):
        with (dest / name).open("w", encoding="utf-8") as f:
            for item in records:
                f.write(
                    json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n"
                )

    ledger(
        "faculty.jsonl",
        (
            dict(
                profiles[r["id"]],
                microelectronics=decisions[r["id"]],
                cs_comparison=matches[r["id"]],
            )
            for r in selected
        ),
    )
    ledger(
        "publications.jsonl",
        (
            dict(
                w, microelectronics_tags=topic.get((w["faculty_id"], w["work_id"]), [])
            )
            for w in papers
        ),
    )
    ledger("review.jsonl", (dict(r, decision=decisions[r["id"]]) for r in review))
    payload = json.dumps(
        {"info": info, "rows": rows}, ensure_ascii=False, separators=(",", ":")
    ).replace("<", r"\u003c")
    template = (CODE / "microelectronics.html").read_text(encoding="utf-8")
    (dest / "微电子导师检索.html").write_text(
        template.replace("__FACULTY_DATA__", payload), encoding="utf-8"
    )
    return {
        "directory": str(dest),
        "selected": len(selected),
        "review": len(review),
        "fields": info["fields"],
        "warnings": info["source_warnings"],
    }
