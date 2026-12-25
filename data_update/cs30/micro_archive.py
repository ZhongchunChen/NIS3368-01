"""Produce the per-school archives expected by database.init_mysql.load_snapshot."""

from __future__ import annotations

import json
from collections import defaultdict
from zipfile import ZIP_DEFLATED, ZipFile

from .bootstrap import RANK_SOURCE, SCHOOL_METADATA
from .formatting import counts, filename
from .microelectronics import LABELS
from .net import writejson


def lines(items):
    return "".join(
        json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in items
    )


def brief(p):
    v = p["microelectronics"]
    title = p["title"]
    a = p["current_appointment"]
    out = [
        "# " + p["name"],
        "",
        p["school"] + " · " + title["value"],
        "",
        f"[学校任职依据]({a['source']}) · {a['as_of']}",
        "",
        "## 研究方向",
        "",
        "、".join(LABELS[t] for t in v["tags"]),
        "",
    ]
    seen = set()
    for r in v["evidence"]:
        if not r["terms"] or r["excerpt"] in seen:
            continue
        seen.add(r["excerpt"])
        out.append(f"- {r['excerpt']} [原文]({r['source']})")
    out.extend(["", "## 主页与课题组", ""])
    for t, u in [
        ("名录链接", p.get("official_profile")),
        ("个人主页", p.get("personal_homepage")),
        ("照片", (p.get("portrait") or {}).get("url")),
    ]:
        if u:
            out.append(f"- [{t}]({u})")
    for lab in p.get("laboratory_links", []):
        out.append(f"- [{lab['title']}]({lab['url']}) · [入口出处]({lab['source']})")
        for item in lab.get("pages", []):
            key = {
                "publications": "论文",
                "research": "研究",
                "people": "成员",
                "join": "加入说明",
                "pi": "负责人",
            }.get(item["section"])
            if key:
                out.append(f"  - [{key}]({item['url']})")
    out.extend(["", "## 引用与论文", ""])
    for k, c in p.get("verified_counts", {}).items():
        out.append(f"- [{k}]({c['url']})　{c['value']:,}")
    if not p.get("verified_counts"):
        out.append("尚无归属明确的引用总量。")
    if "paper_evidence" not in p:
        return "\n".join(out + ["本轮仅采集主页，未查论文。"]) + "\n"
    out.extend(
        [
            "",
            f"近五年收录 {p['paper_evidence']['total']} 篇，其中方向题名命中 {len(v['topical_papers'])} 篇。",
            "",
        ]
    )
    for w in v["topical_papers"][:20]:
        out.append(f"- {w['year']}　[{w['title']}]({w['url']})")
    out.extend(["", "岗位、研究组入口及论文只能作为联系线索，具体招生信息须另核。"])
    return "\n".join(out) + "\n"


def archive(dest, specs, schools, state, details, works, bib):
    out = dest / "分校压缩包"
    out.mkdir()
    info = json.loads((dest / "覆盖率.json").read_bytes())
    day = info["day"]
    year = int(day[:4])
    window = f"{year - 4}_{year}"
    people = defaultdict(list)
    ids = set()
    with (dest / "faculty.jsonl").open(encoding="utf8") as fp:
        for line in fp:
            p = json.loads(line)
            people[p["school_key"]].append(p)
            ids.add(p["id"])
    manifest = {
        "as_of": day,
        "school_count": len(schools),
        "discipline": "microelectronics",
        "rank_scope": "School identifiers and ranks refer to the source CS sampling frame only. No microelectronics ranking is implied.",
        "sources": {
            "program_rankings": {
                "url": RANK_SOURCE,
                "edition": 2024,
                "field": "Computer Science",
            },
            "publication_window": window,
        },
        "schools": [],
        "totals": {
            "personnel": len(ids),
            "unified_author_work_rows": info["associations"],
            "distinct_unified_works": info["distinct_works"],
        },
    }
    keys = set()
    for k in schools:
        rank, zh = SCHOOL_METADATA[k]
        group = people[k]
        ledger = [w for w in works[k] if w["faculty_id"] in ids]
        raw = [w for w in bib.get("works", {}).get(k, []) if w["faculty_id"] in ids]
        keys.update(w["dblp_key"] for w in raw)
        meta = info["schools"][k]
        c = counts(group)
        c["microelectronics"] = meta["fields"]
        c["research"] = sum(bool(p["microelectronics"]["tags"]) for p in group)
        sources = state["pages"][k]
        departments = [
            {
                "name": v["unit"],
                "url": v.get("directory") or v["url"],
                "type": "faculty_directory",
            }
            for v in specs[k].get("programs", [])
        ]
        programs = [
            {"name": "EE / ECE", "type": "faculty_directory", "url": v}
            for v in specs[k]["urls"]
        ] + departments
        spec = {
            "as_of": day,
            "school_key": k,
            "school": schools[k]["name"],
            "name_zh": zh,
            "short": schools[k]["short"],
            "rank": rank,
            "row": list(SCHOOL_METADATA).index(k) + 1,
            "rank_source": RANK_SOURCE,
            "rank_scope": "CS sampling frame",
            "package": k + ".zip",
            "scope": "Microelectronics faculty candidates",
            "coverage": c,
            "programs": programs,
            "recent_author_work_rows": len(raw),
            "distinct_recent_dblp_works": len({w["dblp_key"] for w in raw}),
            "unified_author_work_rows": len(ledger),
            "distinct_unified_works": len({w["work_id"] for w in ledger}),
            "directory_pages": sources,
            "roles": meta["roles"],
            "review_count": meta["review"],
        }
        manifest["schools"].append(spec)
        with ZipFile(out / spec["package"], "w", ZIP_DEFLATED, compresslevel=6) as z:
            z.writestr(
                "README.md",
                f"# {zh} · 微电子\\n\\n包含 {len(group)} 条候选。faculty.jsonl 含微电子方向证据，people 目录为单人档案。works_{window}.jsonl 是多源归并账本，publications_{window}.jsonl 是独立 DBLP 账本。学校名次字段仅指原 CS 选校范围。\\n".replace(
                    "\\n", "\n"
                ),
            )
            for path, payload in [
                ("programs.json", programs),
                ("coverage.json", spec),
                ("sources.json", {"directories": sources, "entrypoints": specs[k]}),
                (
                    "csrankings_coverage.json",
                    {
                        "reference_scope": "Bibliographic verification only",
                        "matched_distinct_names": sum(
                            bool(p.get("csrankings")) for p in group
                        ),
                    },
                ),
            ]:
                z.writestr(path, json.dumps(payload, ensure_ascii=False, indent=2))
            z.writestr("faculty.jsonl", lines(group))
            z.writestr(f"publications_{window}.jsonl", lines(raw))
            z.writestr(f"works_{window}.jsonl", lines(ledger))
            for p in group:
                stem = filename(p)
                z.writestr(stem + ".json", json.dumps(p, ensure_ascii=False, indent=2))
                z.writestr(stem + ".md", brief(p))
    manifest["totals"].update(
        recent_author_work_rows=sum(
            s["recent_author_work_rows"] for s in manifest["schools"]
        ),
        distinct_recent_dblp_works_across_schools=len(keys),
    )
    writejson(dest / "覆盖与来源.json", manifest)
    (dest / "导师检索.html").write_bytes((dest / "微电子导师检索.html").read_bytes())
    (dest / "数据说明.md").write_text(
        "# 微电子导师目录\n\n先打开导师检索.html。全量候选和仅保留非短标签的筛选表分别为微电子导师.csv、排除短标签.csv。待核条目单列，未写入教师表。各院校以源 CS 样本的标识和行号对照，未评定微电子名次。programs.json 为学院或研究方向的名录入口。论文窗口为 "
        + window.replace("_", "–")
        + "。同一作品可有多条署名。各家作者总引用口径不同，未累加。详情见采集记录.json 和覆盖率.json。\n",
        encoding="utf8",
    )
    (dest / "本轮更新.md").write_text(
        f"# {day} · 微电子采集\n\n{len(schools)} 校，{len(ids)} 条入选记录，另列 {info['review']} 条复核线索。未继承其他批次的教师记录或网页。\n",
        encoding="utf8",
    )
