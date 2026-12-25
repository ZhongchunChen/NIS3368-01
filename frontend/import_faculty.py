"""Project the upstream faculty release into the public catalogue used by the UI."""

import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile


FIELD_ALIASES = {
    "大语言模型": ("large language model", "large language models", "foundation model", "foundation models", "llm", "llms", "大语言模型"),
    "自然语言处理": ("natural language", "nlp", "computational linguistics", "自然语言处理"),
    "多模态": ("multimodal", "vision language", "vision-language", "多模态"),
    "人工智能": ("artificial intelligence", "machine learning", "deep learning", "人工智能", "机器学习"),
}


def clean(value, limit=512):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def metric(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def https_url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(c.isspace() for c in value):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.hostname and not parts.username and not parts.password:
            return value
    except ValueError:
        pass
    return None


def member(archive, name, limit):
    info = archive.getinfo(name)
    if info.file_size > limit:
        raise ValueError(f"{name} exceeds the allowed size")
    return archive.read(info)


def json_lines(archive, name):
    for line in member(archive, name, 64 * 1024 * 1024).splitlines():
        if line.strip():
            yield json.loads(line)


def public_profile(profile, school, works, first_year, last_year):
    official_topics = [clean(topic.get("value")) for topic in profile.get("official_topics", [])]
    official_topics.extend((profile.get("public_registry") or {}).get("keywords", []))
    official_topics.extend((profile.get("scholar_interests") or {}).get("topics", []))
    inferred_topics = [clean(topic.get("label")) for topic in profile.get("recent_topic_evidence", [])]
    conferences = [clean(topic.get("label")) for topic in (profile.get("csrankings") or {}).get("conference_topics", [])]
    topics = list(dict.fromkeys(label for label in official_topics + inferred_topics + conferences if label))
    statements = [clean(item.get("quote"), 2000) for item in profile.get("research_statements", [])]
    curated = clean((profile.get("curated_research") or {}).get("summary"), 2000)
    searchable = " ".join(topics + statements + [curated]).casefold()
    groups = [
        name for name, aliases in FIELD_ALIASES.items()
        if any(re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", searchable) for alias in aliases)
    ]
    scholar = profile.get("google_scholar") or {}
    annual = Counter(paper["year"] for paper in works)
    dblp = profile.get("dblp") or {}
    known_counts = bool(works) or metric(dblp.get("indexed_total")) is not None
    recent = sorted(works, key=lambda paper: (-paper["year"], paper.get("work_id") or paper["dblp_key"]))[:5]
    papers = [
        {"title": clean(item["title"]), "year": item["year"], "url": https_url(item.get("url")),
         **({"kind": item["kind"], "sources": sorted({e["source"] for e in item["evidence"]})} if "kind" in item else {})}
        for item in recent
    ]
    notices = []
    for notice in (profile.get("admissions") or {}).get("verified_notices", []):
        if type(notice.get("year")) is int:
            notices.append({
                "year": notice["year"], "degree": clean(notice.get("degree"), 30),
                "yearBasis": clean(notice.get("year_basis"), 40), "status": clean(notice.get("status"), 40),
                "plannedMin": metric(notice.get("planned_min")), "plannedMax": metric(notice.get("planned_max")),
                "url": https_url(notice.get("source")),
            })
    name = clean(profile["name"], 255)
    if not name:
        raise ValueError("Faculty name is empty")
    official = https_url(profile.get("official_profile"))
    citation_sources = []
    for provider, data in [("Google Scholar", scholar), ("OpenAlex", profile.get("citation_metrics", {}).get("openalex",{})),
                           ("Semantic Scholar", profile.get("citation_metrics", {}).get("semantic_scholar",{}))]:
        value=metric(data.get("total_citations"))
        status=data.get("status","observed")
        if value is not None and (provider=="Google Scholar" or status in {"verified","retained"}):
            citation_sources.append(dict(provider=provider,total=value,observedAt=clean(data.get("observed_at"),10),url=https_url(data.get("url")), status=status))
    return {
        "id": profile["id"], "name": name,
        "initials": "".join(word[:1] for word in name.split()[:2]).upper(),
        "school": clean(school["school"], 255), "college": "", "majors": ["计算机科学"], "region": "美国",
        "directions": " · ".join(topics[:3]) or next((s[:300] for s in [*statements, curated] if s), "未收录研究方向"),
        "academicField": topics[0] if topics else "未收录",
        "publications": sum(annual.values()) if known_counts else None,
        "recentPublications": sum(annual[year] for year in range(max(first_year, last_year - 1), last_year + 1)) if known_counts else None,
        "citations": metric(scholar.get("total_citations")),
        "citationSources":citation_sources,
        "citationObservedAt": clean(scholar.get("observed_at"), 30),
        "paper": papers[0]["title"] if papers else "",
        "paperYear": papers[0]["year"] if papers else None, "papers": papers, "admissions": notices,
        "hasProfile": bool(official), "officialProfile": official,
        "portraitUrl": https_url((profile.get("portrait") or {}).get("url")),
        "languages": ["全部方向", *groups], "tags": [*topics[:30], *groups],
        "searchEvidence": searchable[:8000], "outreach": topics[0] if topics else "your group’s research",
    }


def load_release(source):
    manifest_path = source / "覆盖与来源.json"
    if manifest_path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Release manifest is too large")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    snapshot = date.fromisoformat(manifest["as_of"])
    first_year, last_year = snapshot.year - 4, snapshot.year
    schools = manifest["schools"]
    if not isinstance(schools, list) or not 1 <= len(schools) <= 100 or len(schools) != manifest["school_count"]:
        raise ValueError("Unexpected number of schools")
    ledger = f"publications_{first_year}_{last_year}.jsonl"
    advisors, ids, packages = [], set(), set()
    for school in schools:
        package = school["package"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+\.zip", package) or package in packages:
            raise ValueError(f"Invalid or duplicate school package: {package!r}")
        packages.add(package)
        with ZipFile(source / "分校压缩包" / package) as archive:
            profiles = {}
            for profile in json_lines(archive, "faculty.jsonl"):
                faculty_id = profile["id"]
                if not re.fullmatch(r"[a-z0-9_-]{1,64}", faculty_id) or faculty_id in ids:
                    raise ValueError(f"Invalid or duplicate faculty ID: {faculty_id!r}")
                if profile["school_key"] != school["school_key"]:
                    raise ValueError(f"Faculty school does not match the release: {faculty_id}")
                ids.add(faculty_id)
                profiles[faculty_id] = (profile, {})
            multi = "unified_author_work_rows" in school
            for work in json_lines(archive, ledger.replace("publications_", "works_") if multi else ledger):
                if work["faculty_id"] not in profiles or not first_year <= work["year"] <= last_year:
                    raise ValueError(f"Publication association is inconsistent in {package}")
                _, works = profiles[work["faculty_id"]]
                works[work["work_id" if multi else "dblp_key"]] = work
            if len(profiles) != school["coverage"]["personnel"]:
                raise ValueError(f"Faculty count does not match the manifest: {package}")
            advisors.extend(
                public_profile(profile, school, list(works.values()), first_year, last_year)
                for profile, works in profiles.values()
            )
    if not advisors or len(advisors) != manifest["totals"]["personnel"]:
        raise ValueError("Faculty total does not match the release manifest")
    return {"snapshotDate": snapshot.isoformat(), "firstYear": first_year, "lastYear": last_year, "advisors": advisors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path, help="Extracted release directory containing 覆盖与来源.json")
    parser.add_argument("--output", default=Path("faculty-catalog.local.json"), type=Path)
    args = parser.parse_args()
    try:
        snapshot = load_release(args.release)
        if args.output.exists():
            parser.error(f"Output already exists: {args.output}. Choose a fresh file for the new snapshot.")
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=args.output.parent, delete=False
            ) as temporary:
                temporary_path = Path(temporary.name)
                json.dump(snapshot, temporary, ensure_ascii=False, separators=(",", ":"))
            temporary_path.replace(args.output)
        finally:
            if temporary_path:
                temporary_path.unlink(missing_ok=True)
    except (OSError, BadZipFile, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(f"Imported {len(snapshot['advisors'])} advisors for snapshot {snapshot['snapshotDate']}.")


if __name__ == "__main__":
    main()
