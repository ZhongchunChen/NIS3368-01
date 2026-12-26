"""Validate one or more biology export batches, then append them atomically."""
import argparse
import hashlib
import json
import re
import subprocess
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryFile
from urllib.parse import urlsplit

from database.init_mysql import json_text, sql_value, write_inserts

FACET_VALUES = {
    "model_organisms": {
        "小鼠", "斑马鱼", "果蝇", "秀丽隐杆线虫", "拟南芥", "酵母", "大鼠", "非洲爪蟾",
    },
    "biological_systems": {
        "细胞", "干细胞", "基因", "基因组", "蛋白质", "RNA", "DNA", "酶",
        "神经系统", "免疫系统", "植物", "染色体", "心脏", "组织", "种群",
        "生态系统", "微生物群落",
    },
    "research_methods": {
        "结构生物学", "生物信息学", "计算生物学", "计算建模", "数学建模",
        "显微成像", "系统生物学", "野外研究", "统计分析",
    },
    "disease_focus": {
        "感染性疾病", "肿瘤", "神经退行性疾病", "糖尿病", "心血管疾病",
        "自身免疫疾病", "成瘾", "抑郁症", "遗传性疾病",
    },
    "subfields": {
        "生物化学、生物物理与结构生物学", "生物化学与分子生物学", "细胞生物学与生物物理学",
        "发育生物学与神经科学", "生态与环境科学", "进化生物学", "整合与个体生物学",
        "细胞生物学", "肿瘤生物学", "计算生物学", "遗传学", "人类疾病研究",
        "免疫学", "微生物学", "神经生物学", "干细胞与发育生物学", "植物生物学",
        "基因组学", "生物信息学", "发育生物学", "结构生物学", "生态学",
        "神经科学", "生物化学",
    },
}
ROLE_GROUPS = {"professorial_or_core", "emeritus", "affiliate_or_adjunct", "unclassified"}
COLUMNS = {
    "snapshots": "observed_on manifest coverage",
    "schools": "school_key school_name department program_url rotation_policy",
    "faculty": "faculty_id school_key name title role_group department profile_url lab_url portrait_url research dossier",
    "faculty_facets": "faculty_id facet_kind facet_value",
    "research_evidence": "faculty_id seq evidence_kind evidence",
    "admissions": "faculty_id seq notice",
    "publications": "work_id",
    "faculty_publications": "faculty_id work_id pmid doi publication_year title venue url citation attribution",
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read_json(path):
    check(not path.is_symlink() and path.is_file() and path.stat().st_size <= 32 << 20, str(path))
    return json.loads(path.read_bytes())


def read_jsonl(path):
    check(not path.is_symlink() and path.is_file() and path.stat().st_size <= 512 << 20, str(path))
    with path.open("rb") as stream:
        while line := stream.readline((8 << 20) + 1):
            check(len(line) <= 8 << 20, "oversized record")
            if line.strip():
                yield json.loads(line)


def https_url(raw):
    if not raw or not isinstance(raw, str):
        return None
    u = urlsplit(raw.strip())
    if u.scheme != "https" or not u.hostname or u.username or u.password:
        return None
    return raw.strip()


def extract_title(raw):
    if raw is None:
        return ""
    if isinstance(raw, dict):
        value = raw.get("value")
        check(value is None or isinstance(value, str), "invalid title object")
        return (value or "").strip()[:512]
    check(isinstance(raw, str), "invalid title type")
    return raw.strip()[:512]


def discover_batch(root):
    """Return (observed_on, batch_meta, school_keys) for either biology export layout."""
    check(root.is_dir() and not root.is_symlink(), f"invalid batch directory: {root}")
    cov_path = root / "coverage.json"
    man_path = root / "manifest.json"
    if cov_path.is_file():
        meta = read_json(cov_path)
        check(meta.get("schema") == "biology-v3", "expected biology-v3 coverage.json")
        check(meta.get("discipline", "bio") == "bio", "non-biology discipline")
        day = date.fromisoformat(meta["as_of"])
        schools = [s["school_key"] for s in meta.get("schools", []) if s.get("status") != "failed"]
        return day, meta, schools
    if man_path.is_file():
        meta = read_json(man_path)
        check(meta.get("schema") == "biology-v3" and meta.get("discipline") == "bio",
              "expected biology-v3 manifest.json")
        day = date.fromisoformat(meta["observed_on"])
        schools = list(meta.get("schools", []))
        return day, meta, schools
    raise ValueError(f"missing biology coverage.json or manifest.json in {root}")


def load(*roots, exclude_by_root=None):
    check(bool(roots), "at least one biology batch directory is required")
    rows = {name: [] for name in COLUMNS}
    schools_seen = {}
    owners = {}
    paper_counts = Counter()
    works = set()
    links = set()
    batch_manifests = []
    batch_coverages = []
    observed_days = []

    batches = [(root, *discover_batch(root)) for root in map(Path, roots)]
    for root, day, meta, school_keys in sorted(batches, key=lambda batch: sorted(batch[3])):
        excluded = (exclude_by_root or {}).get(root, set())
        if excluded:
            school_keys = [key for key in school_keys if key not in excluded]
            if not school_keys:
                continue
        check(1904 <= day.year <= 2200, "invalid observed year")
        observed_days.append(day)
        batch_manifests.append({"observed_on": day.isoformat(), "schools": sorted(school_keys)})
        batch_coverages.append(meta)

        for school_key in sorted(school_keys):
            check(re.fullmatch("[a-z0-9_-]{1,64}", school_key), f"invalid school_key: {school_key}")
            school_dir = root / school_key
            check(school_dir.is_dir() and not school_dir.is_symlink(), f"missing school dir: {school_key}")
            program_url = None
            rotation_policy = None
            programs_file = school_dir / "programs.json"
            if programs_file.is_file():
                programs = read_json(programs_file)
                if isinstance(programs, list) and programs:
                    program_url = https_url(programs[0].get("url"))
                    rotation_policy = programs[0].get("rotation_policy")

            school_people = list(read_jsonl(school_dir / "faculty.jsonl"))
            for p in school_people:
                fid = p.get("id", "")
                check(re.fullmatch("[a-z0-9_-]{1,64}", fid) and fid not in owners, f"invalid or duplicate faculty_id: {fid}")
                check(p.get("school_key") == school_key, f"school_key mismatch for {fid}")
                check("bio" in (p.get("discipline_codes") or []), f"non-bio record: {fid}")
                name = (p.get("name") or "").strip()
                check(bool(name) and len(name) <= 255, f"invalid name for {fid}")
                profile_url = https_url(p.get("official_profile"))
                check(bool(profile_url), f"invalid official_profile for {fid}")
                role_group = p.get("role_group") or "unclassified"
                check(role_group in ROLE_GROUPS, f"invalid role_group for {fid}")
                title = extract_title(p.get("title"))
                dept = (p.get("department") or "").strip()[:255]
                school_name = (p.get("school") or school_key).strip()[:255]

                if school_key not in schools_seen:
                    schools_seen[school_key] = (
                        school_key, school_name, dept, program_url,
                        json_text(rotation_policy) if rotation_policy is not None else None,
                    )

                owners[fid] = (school_key, p.get("publication_summary") or {})
                lab_url = https_url(p.get("lab_url") or (p.get("group") or {}).get("links", {}).get("lab"))
                portrait = p.get("portrait")
                portrait_url = https_url(portrait.get("url") if isinstance(portrait, dict) else portrait)

                research_parts = []
                seq = 0
                for item in p.get("official_topics") or []:
                    val = (item.get("value") or "").strip()
                    check(bool(val) and bool(item.get("source")), f"invalid topic evidence for {fid}")
                    rows["research_evidence"].append((fid, seq, "topic", json_text(item)))
                    seq += 1
                    research_parts.append(val)
                for stmt in p.get("research_statements") or []:
                    quote = (stmt.get("quote") or "").strip()
                    check(bool(quote) and bool(stmt.get("source")), f"invalid statement evidence for {fid}")
                    rows["research_evidence"].append((fid, seq, "statement", json_text(stmt)))
                    seq += 1
                    research_parts.append(quote)
                for ev in p.get("facet_evidence") or []:
                    check(ev.get("field") in FACET_VALUES and ev.get("value") in FACET_VALUES[ev["field"]]
                          and bool(ev.get("source")), f"invalid facet_evidence for {fid}")
                    rows["research_evidence"].append((fid, seq, "facet", json_text(ev)))
                    seq += 1

                for kind, allowed in FACET_VALUES.items():
                    vals = p.get(kind) or []
                    check(isinstance(vals, list), f"invalid facet list {kind} for {fid}")
                    seen_vals = set()
                    for val in vals:
                        check(val in allowed, f"unknown {kind} value {val!r} for {fid}")
                        if val not in seen_vals:
                            seen_vals.add(val)
                            rows["faculty_facets"].append((fid, kind, val))
                            research_parts.append(val)

                if p.get("admissions"):
                    p["admissions"].pop("review", None)
                research_text = " · ".join(dict.fromkeys(research_parts))[:2400]
                rows["faculty"].append((
                    fid, school_key, name, title, role_group, dept,
                    profile_url, lab_url, portrait_url, research_text, json_text(p),
                ))

                notices = (p.get("admissions") or {}).get("verified_notices") or []
                for idx, notice in enumerate(notices):
                    check(
                        type(notice.get("year")) is int and 1900 <= notice["year"] <= 2200
                        and all(isinstance(notice.get(f), str) and notice[f].strip() for f in ("degree", "status", "source"))
                        and (notice.get("year_basis") is None or isinstance(notice.get("year_basis"), str)),
                        f"invalid admission notice for {fid}",
                    )
                    rows["admissions"].append((fid, idx, json_text(notice)))

            pub_file = school_dir / "publications.jsonl"
            if pub_file.is_file():
                for w in read_jsonl(pub_file):
                    fid = w.get("faculty_id", "")
                    wid = (w.get("work_id") or "").strip()
                    check(fid in owners and owners[fid][0] == school_key, f"orphan publication faculty_id: {fid}")
                    check(bool(wid) and len(wid) <= 128 and (fid, wid) not in links, f"invalid/duplicate work_id: {wid}")
                    citation = (w.get("citation") or "").strip()
                    check(bool(citation), f"missing citation text for {fid}/{wid}")
                    year = w.get("year")
                    check(year is None or (type(year) is int and 1900 <= year <= 2200), f"invalid paper year for {wid}")
                    pmid = (w.get("pmid") or "").strip() or None
                    check(pmid is None or re.fullmatch(r"\d{1,16}", pmid), f"invalid pmid: {pmid}")
                    doi = (w.get("doi") or "").strip()[:256] or None
                    title = (w.get("title") or "").strip() or None
                    venue = (w.get("venue") or "").strip()[:255] or None
                    url = https_url(w.get("url"))
                    works.add(wid)
                    links.add((fid, wid))
                    paper_counts[fid] += 1
                    rows["faculty_publications"].append((
                        fid, wid, pmid, doi, year, title, venue, url, citation, json_text(w),
                    ))

    check(bool(owners), "empty biology batch")
    for fid, (_, summary) in owners.items():
        expected = summary.get("listed_count")
        actual = paper_counts[fid] or None
        check(expected == actual, f"listed_count mismatch for {fid}: expected={expected} actual={actual}")

    rows["schools"] = [schools_seen[k] for k in sorted(schools_seen)]
    rows["faculty"].sort(key=lambda r: r[0])
    rows["faculty_facets"].sort()
    rows["research_evidence"].sort(key=lambda r: (r[0], r[1]))
    rows["admissions"].sort(key=lambda r: (r[0], r[1]))
    rows["publications"] = [(wid,) for wid in sorted(works)]
    rows["faculty_publications"].sort(key=lambda r: (r[0], r[1]))

    observed_on = max(observed_days).isoformat()
    combined_manifest = {"schema": "biology-v3", "discipline": "bio", "observed_on": observed_on, "batches": batch_manifests}
    rows["snapshots"].append((observed_on, json_text(combined_manifest), json_text(batch_coverages)))

    digest = hashlib.sha256(b"biology-v1")
    for name, group in rows.items():
        digest.update(name.encode())
        for row in group:
            digest.update(json_text(row).encode())
    return digest.hexdigest(), rows


def audit(sid, rows):
    """Counts only. No researcher text or personal identifiers in the report."""
    by_school = {row[0]: {"faculty": 0, "works": set(), "attributions": 0} for row in rows["schools"]}
    owners = {}
    for fid, school, *_ in rows["faculty"]:
        owners[fid] = school
        by_school[school]["faculty"] += 1
    for fid, wid, *_ in rows["faculty_publications"]:
        group = by_school[owners[fid]]
        group["works"].add(wid)
        group["attributions"] += 1
    for group in by_school.values():
        group["works"] = len(group["works"])
    facets = Counter(f"{kind}:{val}" for _, kind, val in rows["faculty_facets"])
    return {
        "snapshotId": sid,
        "observedOn": rows["snapshots"][0][0],
        "rows": {k: len(v) for k, v in rows.items()},
        "schools": by_school,
        "roleGroups": Counter(row[4] for row in rows["faculty"]),
        "facetCounts": Counter(kind for _, kind, _ in rows["faculty_facets"]),
        "distinctFacets": len(facets),
    }


def verify(command, sid, rows, *, env=None):
    queries = [f"SELECT COUNT(*) FROM bio_{name} WHERE snapshot_id={sql_value(sid)}" for name in COLUMNS]
    result = subprocess.check_output(command + ["-NBe", ";".join(queries)], env=env)
    check(list(map(int, result.split())) == [len(rows[name]) for name in COLUMNS],
          "stored batch differs from input")


def insert(command, sid, rows, *, env=None):
    lookup = f"SELECT 1 FROM bio_snapshots WHERE snapshot_id={sql_value(sid)}"
    if subprocess.check_output(command + ["--batch", "--skip-column-names", "-e", lookup], env=env).strip():
        return False
    with TemporaryFile() as sql:
        sql.write(b"SET SESSION sql_mode='STRICT_ALL_TABLES'; START TRANSACTION;\n")
        for name, columns in COLUMNS.items():
            write_inserts(sql, "bio_" + name, ["snapshot_id", *columns.split()],
                          ((sid, *r) for r in rows[name]))
        sql.write(b"COMMIT;\n")
        sql.seek(0)
        subprocess.run(command, stdin=sql, check=True, env=env)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", nargs="+", type=Path, help="One or more biology batch directories to merge atomically.")
    parser.add_argument("--database", default="jiaoliu")
    parser.add_argument("--login-path", default="bio")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    sid, rows = load(*args.directories)
    print(json_text(audit(sid, rows)))
    if args.apply:
        cmd = ["mysql", "--no-defaults", "--login-path=" + args.login_path, "--binary-mode",
               "--default-character-set=utf8mb4", "--database=" + args.database]
        imported = insert(cmd, sid, rows)
        verify(cmd, sid, rows)
        print("imported and verified" if imported else "already imported and verified")
