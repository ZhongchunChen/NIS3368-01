"""Validate an extracted microelectronics export, then append it atomically."""
import argparse
import hashlib
import json
import re
import subprocess
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryFile

from database.init_mysql import json_text, sql_value, write_inserts

TOPICS = set("analog digital eda devices process memory power photonics mems ic".split())
COLUMNS = {
    "snapshots": "observed_on manifest coverage",
    "schools": "school_key school_name",
    "faculty": "faculty_id school_key name title profile_url tier research dossier",
    "faculty_topics": "faculty_id topic_code",
    "research_evidence": "faculty_id seq evidence",
    "admissions": "faculty_id seq notice",
    "publications": "work_id",
    "faculty_publications": "faculty_id work_id publication_year kind title url tags attribution",
    "citation_observations": "faculty_id provider total observed_on url",
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def records(root, name):
    path = root / name
    check(not path.is_symlink() and path.is_file() and path.stat().st_size <= 512 << 20, name)
    with path.open("rb") as stream:
        while line := stream.readline((8 << 20) + 1):
            check(len(line) <= 8 << 20, "oversized record")
            yield json.loads(line)


def metadata(root, name):
    path = root / name
    check(not path.is_symlink() and path.is_file() and path.stat().st_size <= 32 << 20, name)
    return json.loads(path.read_bytes())


def tags(values):
    check(isinstance(values, list) and len(set(values)) == len(values)
          and set(values) <= TOPICS, "invalid topic codes")
    return sorted(values)


def load(root):
    manifest = metadata(root, "覆盖与来源.json")
    report = metadata(root, "覆盖率.json")
    check(manifest["discipline"] == "microelectronics" and report["profiles_only"] is False,
          "expected a full microelectronics export")
    day = date.fromisoformat(manifest["as_of"])
    check(1904 <= day.year <= 2200 and all(isinstance(v, str) and v.strip()
          for v in report["labels"].values()), "invalid year or topic labels")
    check(report["day"] == day.isoformat() and set(report["labels"]) == TOPICS, "coverage mismatch")
    check(manifest["sources"]["publication_window"] == f"{day.year-4}_{day.year}", "window mismatch")
    rows = {name: [] for name in COLUMNS}
    rows["snapshots"].append((day.isoformat(), json_text(manifest), json_text(report)))
    schools = {}
    for s in manifest["schools"]:
        key = s["school_key"]
        check(key not in schools and s["as_of"] == report["day"] and re.fullmatch("[a-z0-9_-]{1,64}", key),
              "invalid school")
        schools[key] = s
        rows["schools"].append((key, s["school"]))
    check(len(schools) == manifest["school_count"] and set(schools) == set(report["schools"]), "schools")
    owners, counts, papers = {}, Counter(), Counter()
    for p in records(root, "faculty.jsonl"):
        fid, k, m = p["id"], p["school_key"], p["microelectronics"]
        check(re.fullmatch("[a-z0-9_-]{1,64}", fid) and fid not in owners and k in schools
              and p["name"].strip() and p["as_of"] == report["day"], "invalid appointment")
        check(m["tier"] in ("both", "direct", "papers", "label") and m["tags"], "unselected faculty")
        owners[fid] = k
        counts[k] += 1
        topics = tags(m["tags"])
        rows["faculty_topics"].extend((fid, t) for t in topics)
        text = [report["labels"][t] for t in topics]
        for i, e in enumerate(m["evidence"]):
            rows["research_evidence"].append((fid, i, json_text(e)))
            if e["terms"]:
                text.append(e["excerpt"])
        rows["faculty"].append((fid, k, p["name"], p["title"]["value"], p.get("official_profile"),
                                m["tier"], " · ".join(dict.fromkeys(text))[:2400], json_text(p)))
        for i, notice in enumerate(p["admissions"]["verified_notices"]):
            check(type(notice["year"]) is int and 1900 <= notice["year"] <= 2200 and
                  all(isinstance(notice[field], str) for field in ("degree", "status", "source"))
                  and (notice.get("year_basis") is None or isinstance(notice["year_basis"], str)),
                  "invalid admission")
            rows["admissions"].append((fid, i, json_text(notice)))
        for provider, obs in p["verified_counts"].items():
            observed = obs["date"]
            check(provider in ("Google Scholar", "OpenAlex", "Semantic Scholar")
                  and type(obs["value"]) is int and obs["value"] >= 0
                  and (observed is None or date.fromisoformat(observed) <= day), "invalid citation")
            rows["citation_observations"].append((fid, provider, obs["value"], observed, obs["url"]))
    works, links = set(), set()
    school_works = {k: set() for k in schools}
    topical = 0
    for w in records(root, "publications.jsonl"):
        fid, wid = w["faculty_id"], w["work_id"]
        check(fid in owners and wid and (fid, wid) not in links, "orphan or duplicate attribution")
        check(day.year - 4 <= w["year"] <= day.year and w["kind"] in ("published", "preprint", "other")
              and w["title"].strip() and w["evidence"] and all(e["source"] for e in w["evidence"]),
              "invalid publication evidence")
        school_works[owners[fid]].add(wid)
        topical += bool(w["microelectronics_tags"])
        works.add(wid)
        links.add((fid, wid))
        papers[owners[fid]] += 1
        rows["faculty_publications"].append((fid, wid, w["year"], w["kind"], w["title"], w.get("url"),
                                             json_text(tags(w["microelectronics_tags"])), json_text(w)))
    rows["publications"] = [(wid,) for wid in sorted(works)]
    for k, school in schools.items():
        check(len(school_works[k]) == school.get("distinct_unified_works", len(school_works[k])),
              "distinct school works mismatch")
        check(counts[k] == school["coverage"]["personnel"] == report["schools"][k]["count"]
              and papers[k] == school["unified_author_work_rows"], "school totals mismatch")
    check(topical == report.get("topical_associations", topical), "topic attribution mismatch")
    totals = manifest["totals"]
    check(owners and len(owners) == report["count"] == totals["personnel"]
          and len(works) == report["distinct_works"] == totals["distinct_unified_works"]
          and len(links) == report["associations"] == totals["unified_author_work_rows"], "global totals")
    digest = hashlib.sha256(b"microelectronics-v1")
    for name, group in rows.items():
        digest.update(name.encode())
        for row in group:
            digest.update(json_text(row).encode())
    return digest.hexdigest(), rows


def audit(sid, rows):
    """Counts only. No researcher text or personal identifiers in the report."""
    by_school = {key: {"faculty": 0, "works": set(), "attributions": 0}
                 for key, _ in rows["schools"]}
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
    coverage = json.loads(rows["snapshots"][0][2])
    return {
        "snapshotId": sid,
        "rows": {k: len(v) for k, v in rows.items()},
        "schools": by_school,
        "tiers": Counter(row[5] for row in rows["faculty"]),
        "topics": Counter(row[1] for row in rows["faculty_topics"]),
        "datedCitations": Counter(r[1] for r in rows["citation_observations"] if r[3]),
        "sourceWarnings": len(coverage.get("source_warnings", [])),
    }


def verify(command, sid, rows, *, env=None):
    queries = [f"SELECT COUNT(*) FROM micro_{name} WHERE snapshot_id={sql_value(sid)}"
               for name in COLUMNS]
    result = subprocess.check_output(command + ["-NBe", ";".join(queries)], env=env)
    check(list(map(int, result.split())) == [len(rows[name]) for name in COLUMNS],
          "stored batch differs from input")


def insert(command, sid, rows, *, env=None):
    lookup = f"SELECT 1 FROM micro_snapshots WHERE snapshot_id={sql_value(sid)}"
    if subprocess.check_output(command + ["--batch", "--skip-column-names", "-e", lookup], env=env).strip():
        return False
    with TemporaryFile() as sql:
        sql.write(b"SET SESSION sql_mode='STRICT_ALL_TABLES'; START TRANSACTION;\n")
        for name, columns in COLUMNS.items():
            write_inserts(sql, "micro_" + name, ["snapshot_id", *columns.split()],
                          ((sid, *r) for r in rows[name]))
        sql.write(b"COMMIT;\n")
        sql.seek(0)
        subprocess.run(command, stdin=sql, check=True, env=env)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--database", default="jiaoliu")
    parser.add_argument("--login-path", default="micro")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    sid, rows = load(args.directory)
    print(json_text(audit(sid, rows)))
    if args.apply:
        cmd = ["mysql", "--no-defaults", "--login-path=" + args.login_path, "--binary-mode",
               "--default-character-set=utf8mb4", "--database=" + args.database]
        imported = insert(cmd, sid, rows)
        verify(cmd, sid, rows)
        print("imported and verified" if imported else "already imported and verified")
