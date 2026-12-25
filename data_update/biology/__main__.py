"""Explicit, standalone biology pilot. Never publishes to the CS worker or SQL."""
import argparse
import json
import time
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urljoin
import re
from urllib.robotparser import RobotFileParser

import requests

from cs30.net import atomic, soup, writejson
from .records import apply_recruiting, directory, enrich, key, recruiting_link
from .stanford import supplement
from .sources import SOURCES, TOPICS
from .facets import annotate, program, FACETS

ROOT = Path(__file__).resolve().parents[1]
AGENT = "JiaoliuFaculty/1.0"
MAX_PAGE = 5 * 1024 * 1024


class TemporarySourceError(ValueError):
    """An upstream gateway failure, never a permission or policy response."""


class CaltechProfileRedirect(ValueError):
    """A named Caltech department must check its own robots rules before use."""

    def __init__(self, target):
        super().__init__("Caltech department profile")
        self.target = target


def department_target(url, location):
    """Only the known campus profile routes may move. Never send a plain HTTP request."""
    src = urlsplit(url)
    dest = urlsplit(urljoin(url, location))
    if not location or dest.query or dest.fragment or src == dest:
        raise ValueError("unsafe profile redirect")
    if (src.netloc == "www.bbe.caltech.edu"
            and re.fullmatch(r"/people/[\w-]+/?", src.path)
            and dest.netloc in {"www.cce.caltech.edu", "www.gps.caltech.edu", "www.hss.caltech.edu",
                                "cce.caltech.edu", "eas.caltech.edu"}
            and (dest.scheme == "https" or (dest.netloc == "www.hss.caltech.edu" and dest.scheme == "http"))
            and re.fullmatch(r"/(?:people|faculty)/[\w-]+/?", dest.path)):
        raise CaltechProfileRedirect(dest._replace(scheme="https").geturl())
    route = r"/biological-sciences/bio/[\w-]+/?"
    if (src.netloc == "as.vanderbilt.edu" and dest.netloc == src.netloc and dest.scheme == "https"
            and re.fullmatch(route, src.path) and re.fullmatch(route, dest.path)):
        return dest.geturl()
    raise ValueError("unsafe profile redirect")


class Reader:
    def __init__(self, origin):
        self.session = requests.Session()
        self.host = urlsplit(origin).netloc
        self.delay = 10.0 if self.host == "biology.washington.edu" else 2.0
        self.last = 0.0
        self.rules = RobotFileParser()
        try:
            robots = self.get("https://" + self.host + "/robots.txt", robots=True)
        except (requests.RequestException, ValueError):
            self.session.close()
            raise
        self.rules.parse(robots.decode("utf-8", "replace").splitlines())
        self.delay = max(self.delay, self.rules.crawl_delay(AGENT) or 0)
        rate = self.rules.request_rate(AGENT)
        if rate and rate.requests > 0:
            self.delay = max(self.delay, rate.seconds / rate.requests)
        self.blocked = False

    def get(self, url, robots=False, redirects=0):
        # Re-open a broken connection without retrying a denial, a rate limit,
        # or an invalid document. Every attempt still goes through the crawl delay.
        for attempt in range(3):
            try:
                return self._read(url, robots, redirects)
            except (requests.ConnectionError, requests.Timeout,
                    requests.exceptions.ChunkedEncodingError, TemporarySourceError):
                self.session.close()
                if attempt == 2:
                    raise
                time.sleep(2 ** (attempt + 1))

    def _read(self, url, robots, redirects):
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc != self.host:
            raise ValueError("not a configured department URL")
        if not robots and (self.blocked or not self.rules.can_fetch(AGENT, url)):
            raise ValueError("site policy or rate limit")
        time.sleep(max(0.0, self.last + self.delay - time.monotonic()))
        self.last = time.monotonic()
        with self.session.get(url, timeout=(8, 18), headers={"User-Agent": AGENT},
                          allow_redirects=False, stream=True) as res:
            if robots and res.status_code in (404, 410):
                return b""
            if (not robots and not redirects and res.status_code in (301, 302, 307, 308)
                    and self.host in ("www.bbe.caltech.edu", "as.vanderbilt.edu")
                    and re.fullmatch(r"/(?:people|biological-sciences/bio)/[\w-]+/?", parts.path)
                    and parts.path.rstrip("/") != "/people/faculty"):
                target = department_target(url, res.headers.get("Location", ""))
                res.close()
                return self._read(target, False, redirects + 1)
            if (self.host == "profiles.utsouthwestern.edu" and not robots and redirects < 2
                    and res.status_code in (301, 308)):
                target = urljoin(url, res.headers.get("Location", ""))
                if (not re.fullmatch(r"/profile/\d+/?", parts.path)
                        or not re.fullmatch(re.escape(url.rstrip("/")) + r"/(?:[\w-]+\.html)?", target)
                        or target == url):
                    raise ValueError("unsafe profile redirect")
                res.close()
                return self._read(target, False, redirects + 1)
            if (self.host == "profiles.stanford.edu" and not robots and redirects < 3
                    and res.status_code in (301, 302, 303, 307, 308)):
                target = urljoin(url, res.headers.get("Location", ""))
                dest = urlsplit(target)
                if (dest.scheme != "https" or dest.netloc != self.host or target == url
                        or not re.fullmatch(r"/[\w.-]+/?", dest.path)
                        or dest.path.strip("/") in (".", "..", "search", "proxy")):
                    raise ValueError("invalid profile redirect")
                res.close()
                return self._read(target, False, redirects + 1)
            if res.status_code in (403, 429):
                self.blocked = True
            if res.status_code in (502, 503, 504) and "Retry-After" in res.headers:
                self.blocked = True
                raise ValueError("upstream requested pause")
            if res.status_code in (502, 503, 504):
                raise TemporarySourceError(f"HTTP {res.status_code}")
            if res.status_code != 200:
                raise ValueError(f"HTTP {res.status_code}")
            mime = res.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if (robots and mime != "text/plain") or (not robots and mime not in ("text/html", "application/xhtml+xml")):
                raise ValueError("unexpected response type")
            body = bytearray()
            for chunk in res.iter_content(65536):
                body.extend(chunk)
                if len(body) > MAX_PAGE:
                    raise ValueError("response too large")
            return bytes(body)

    def __call__(self, url):
        return soup(self.get(url))


def coverage(rows):
    fields = {
        "name": lambda r: r["name"], "official_profile": lambda r: r["official_profile"],
        "title": lambda r: r["title"], "portrait": lambda r: r.get("portrait"),
        "official_topics": lambda r: r["official_topics"],
        "subfields": lambda r: r["subfields"],
        "research_statements": lambda r: r["research_statements"],
        "research_any": lambda r: r["research_statements"] or r["official_topics"],
        "lab_link": lambda r: r["group"]["links"],
        "external_profile": lambda r: r.get("external_profile"),
        "profile_papers": lambda r: r["publication_summary"]["listed_count"],
        "verified_recruiting": lambda r: r["admissions"]["verified_notices"],
        "scholar_link": lambda r: r.get("google_scholar"),
        "additional_roles": lambda r: r.get("additional_roles"),
        "education": lambda r: r.get("education"),
        "awards": lambda r: r.get("awards"),
        "identifier_candidates": lambda r: r.get("identifier_candidates"),
    }
    for field in (*FACETS, "lab_url"):
        fields[field] = lambda r, f=field: r.get(f)
    out = {}
    for name, field in fields.items():
        n = sum(bool(field(r)) for r in rows)
        out[name] = {"present": n, "total": len(rows),
                     "percent": round(n * 100 / len(rows), 1) if rows else None}
    return out


def verify(rows, papers):
    ids = {r["id"] for r in rows}
    if len(ids) != len(rows):
        raise ValueError("duplicate appointment")
    pairs = {(p["faculty_id"], p["work_id"]) for p in papers}
    if len(pairs) != len(papers) or any(uid not in ids for uid, _ in pairs):
        raise ValueError("duplicate or unlinked publication")
    counts = Counter(p["faculty_id"] for p in papers)
    for row in rows:
        if (counts[row["id"]] or None) != row["publication_summary"]["listed_count"]:
            raise ValueError("inconsistent selection size")
        for notice in row.get("admissions", {}).get("verified_notices", []):
            if not notice["source"] or not notice["year"]:
                raise ValueError("notice without provenance")


def collect(school, label, day, read, limit, extra_read=None):
    source = SOURCES[school]["directory"]
    page = read(source)
    rows, skipped = directory(school, label, day, page)
    if not rows:
        raise ValueError("no valid faculty cards; check directory layout")
    found = len(rows)
    rows = rows[:limit]
    errors, papers = [], []
    cycle = recruiting_link(page) if school == "stanford" else None
    if cycle:
        try:
            apply_recruiting(rows, read(cycle[0]), *cycle)
        except (requests.RequestException, ValueError) as exc:
            errors.append({"url": cycle[0], "reason": str(exc)})
    print(school, "scheduled", len(rows), flush=True)
    for profile_index, row in enumerate(rows, 1):
        url = row["official_profile"]
        try:
            papers.extend(enrich(row, read(url)))
        except (requests.RequestException, ValueError) as exc:
            row["profile_status"] = "unavailable"
            errors.append({"url": url, "reason": str(exc)})
        if school == "stanford" and row["profile_status"] == "read" and extra_read:
            try:
                papers.extend(supplement(row, extra_read))
                if row["supplement_status"] == "identity_review":
                    errors.append({"url": row["external_profile"], "reason": "secondary identity review"})
            except (requests.RequestException, ValueError) as exc:
                row["supplement_status"] = "unavailable"
                errors.append({"url": row["external_profile"], "reason": str(exc)})
        if row["profile_status"] == "identity_review":
            errors.append({"url": url, "reason": "profile name mismatch or missing"})
        annotate(row)
        print(school, profile_index, "/", len(rows), row["profile_status"], flush=True)
    verify(rows, papers)
    report = {
        "school_key": school, "directory": source, "directory_unique": found,
        "sample_size": len(rows), "sample_limited": found > len(rows),
        "skipped_cards": skipped, "errors": errors, "recruiting_page": cycle[0] if cycle else None,
        "profiles": dict(Counter(r["profile_status"] for r in rows)),
        "coverage": coverage(rows),
        "pmid_present": sum(bool(p["pmid"]) for p in papers), "publication_links": len(papers),
        "unmapped_topics": dict(Counter(
            t["value"] for r in rows for t in r["official_topics"] if key(t["value"]) not in TOPICS)),
        "status": "partial" if errors or skipped else "ok",
    }
    return rows, papers, report


def save_lines(path, items):
    atomic(path, "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items).encode())


def replay(folder, school, limit):
    """Rebuild facets locally from an earlier pilot. Never re-date evidence."""
    previous = json.loads((folder / "coverage.json").read_text(encoding="utf-8"))
    report = next((r for r in previous["schools"] if r["school_key"] == school), None)
    if not report or report["status"] == "failed":
        raise ValueError("no usable sample for " + school)
    def lines(name):
        with (folder / school / name).open(encoding="utf-8") as fp:
            return [json.loads(line) for line in fp if line.strip()]
    rows = lines("faculty.jsonl")[:limit]
    ids = {r["id"] for r in rows}
    papers = [p for p in lines("publications.jsonl") if p["faculty_id"] in ids]
    for row in rows:
        for field in FACETS:
            row[field] = []
        for item in row["official_topics"]:
            label = TOPICS.get(key(item["value"]))
            if label and label not in row["subfields"]:
                row["subfields"].append(label)
        annotate(row)
    verify(rows, papers)
    report.update(sample_size=len(rows), sample_limited=len(rows) < report["directory_unique"],
                  profiles=dict(Counter(r["profile_status"] for r in rows)), coverage=coverage(rows),
                  publication_links=len(papers), pmid_present=sum(bool(p["pmid"]) for p in papers),
                  unmapped_topics=dict(Counter(t["value"] for r in rows for t in r["official_topics"]
                                               if key(t["value"]) not in TOPICS)))
    return rows, papers, report


def output_root():
    override = os.environ.get("JIAOLIU_BIO_OUTPUT")
    return Path(override).expanduser() if override else ROOT.parent.parent / "交留生物采集" / "批次"


def main():
    parser = argparse.ArgumentParser(description="Biology faculty pilot (no database writes)")
    parser.add_argument("--school", choices=["all", *SOURCES], default="all")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--limit", type=int, default=5, help="profiles per school, default 5")
    size.add_argument("--all-profiles", action="store_true", help="all listed profiles in the pilot directories")
    parser.add_argument("--replay", type=Path, help="offline rebuild from a trusted local pilot directory")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("limit must be positive")
    limit = None if args.all_profiles else args.limit
    stamp = datetime.now(timezone(timedelta(hours=8)))
    day = stamp.date().isoformat()
    location = output_root() / stamp.strftime("%Y%m%d-%H%M%S-%f")
    location.mkdir(parents=True, exist_ok=False)
    print("batch", location.name, flush=True)
    names = json.loads((ROOT / "school_sources.json").read_text(encoding="utf-8"))
    manifest = {"schema": "biology-v3", "discipline": "bio", "as_of": day, "limit_per_school": limit, "schools": []}
    if args.replay:
        manifest["replayed_from"] = args.replay.name
        manifest["as_of"] = json.loads((args.replay / "coverage.json").read_text(encoding="utf-8"))["as_of"]
    for school in (SOURCES if args.school == "all" else [args.school]):
        url = SOURCES[school]["directory"]
        try:
            if args.replay:
                rows, works, report = replay(args.replay, school, limit)
            else:
                reader = Reader(url)
                extra = None
                failed = False

                def profiles(link):
                    nonlocal extra, failed
                    if failed:
                        raise ValueError("supplement source unavailable")
                    if extra is None:
                        try:
                            extra = Reader("https://profiles.stanford.edu/")
                        except (requests.RequestException, ValueError):
                            failed = True
                            raise
                    return extra(link)

                try:
                    rows, works, report = collect(school, names[school]["name"], day, reader, limit, profiles)
                finally:
                    reader.session.close()
                    if extra:
                        extra.session.close()
        except (requests.RequestException, ValueError) as exc:
            report = {"school_key": school, "directory": url, "status": "failed", "reason": str(exc)}
        else:
            writejson(location / school / "programs.json", [program(school, SOURCES[school]["program"])])
            save_lines(location / school / "faculty.jsonl", rows)
            save_lines(location / school / "publications.jsonl", works)
        manifest["schools"].append(report)
        print(school, report["status"], report.get("sample_size", 0), flush=True)
    writejson(location / "coverage.json", manifest)
    print(location)
    return 0 if all(s["status"] == "ok" for s in manifest["schools"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
