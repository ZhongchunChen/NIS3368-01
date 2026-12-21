"""Separate author-level citation measurements, with independent identity evidence."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import time
import zlib
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

import requests
from lxml import html

from .alumni import key
from .author_index import school_match
from .evidence import names_for, normname
from .identity import compatible, variants
from .net import atomic, clean, weburl
from .profile_fields import same_name

OA = "https://api.openalex.org/"
S2 = "https://api.semanticscholar.org/graph/v1/"
# OpenAlex institution IDs. The returned affiliation must independently
# match the school name and year. IDs here restrict retrieval only.
INSTITUTION_IDS = {
    "maryland": "I66946132",
    "wisc": "I135310074",
    "cmu": "I74973139",
    "stanford": "I97018004",
    "princeton": "I20089843",
    "nyu": "I57206974",
    "mit": "I63966007",
    "berkeley": "I95457486",
    "chicago": "I40347166",
    "northwestern": "I111979921",
    "michigan": "I27837315",
    "umass": "I24603500",
    "brown": "I27804330",
    "duke": "I170897317",
    "columbia": "I78577930",
    "illinois": "I157725225",
    "uw": "I201448701",
    "caltech": "I122411786",
    "purdue": "I219193219",
    "ne": "I12912129",
    "jhu": "I145311948",
    "harvard": "I136199984",
    "ucla": "I161318765",
    "usc": "I1174212",
    "utexas": "I86519309",
    "gatech": "I130701444",
    "ucsd": "I36258959",
    "penn": "I79576946",
    "cornell": "I205783295",
    "yale": "I32971472",
}
ORCID_PATTERN = re.compile(
    r"^(?:https?://(?:www\.)?orcid\.org/)?(\d{4}-\d{4}-\d{4}-\d{3}[\dX])/?$", re.I
)


def orcid(raw):
    m = ORCID_PATTERN.fullmatch(clean(raw))
    if not m:
        return None
    candidate = m[1].upper()
    digits = candidate.replace("-", "")
    v = 0
    for digit in digits[:-1]:
        v = (v + int(digit)) * 2
    return candidate if digits[-1] == "0123456789X"[(12 - v % 11) % 11] else None


def name_matches(p, values):
    for name in values:
        if not isinstance(name, str) or not name:
            continue
        name = re.sub(r"\s+\d{4}$", "", name).strip()
        if name.count(", ") == 1:
            name = " ".join(reversed(name.split(", ")))
        aliases = [*names_for(p)]
        if registered := (p.get("refresh", {}).get("bibliographic_name") or {}).get(
            "name"
        ):
            aliases.append(registered)
            aliases.extend(p["refresh"]["bibliographic_name"].get("aliases", []))
        for official in (v for n in aliases if n for v in variants(n)):
            if not official or len(official.split()) < 2:
                continue
            if same_name(name, official) or key(official) == key(name):
                return True
            if compatible(name, official):
                return True
    return False


def aliases(p):
    return {normname(n) for n in names_for(p) if n}


def public_ids(p, client):
    """Only identity-confirmed sources. A 'papers' list is not a student author directory."""
    out = defaultdict(dict)
    for url, check in p["refresh"]["source_attempts"].items():
        if not check.get("identity_confirmed") or check.get("result") != "read":
            continue
        reply = client.get(url)
        if not reply.ok or b"<" not in reply.body[:600]:
            continue
        try:
            doc = html.fromstring(
                reply.body, parser=html.HTMLParser(encoding="utf-8", recover=True)
            )
        except (ValueError, html.etree.ParserError):
            continue
        for a in doc.xpath("//a[@href]"):
            target = weburl(reply.url, a.get("href"))
            if not target:
                continue
            u = urlsplit(target)
            host = (u.hostname or "").removeprefix("www.")
            path = unquote(u.path)
            if host in ("orcid.org", "semanticscholar.org", "openalex.org"):
                label = clean(" ".join(a.itertext()))
                if label and not (
                    re.search(
                        r"orcid|semantic\s*scholar|openalex|^publications?$|^https?://",
                        label,
                        re.I,
                    )
                    or orcid(label)
                    or name_matches(p, [label])
                ):
                    continue
                # Do not take a student's identifier from a roster or bibliography.
                if (
                    a.xpath("ancestor::tr|ancestor::li")
                    and not a.xpath("ancestor::nav|ancestor::aside|ancestor::header")
                    and not name_matches(p, [label])
                ):
                    parent = next(iter(a.iterancestors("li", "tr")), None)
                    if (
                        parent is not None
                        and len(clean(" ".join(parent.itertext()))) > len(label) + 20
                    ):
                        continue
                if host == "orcid.org" and (code := orcid(target)):
                    out["orcid"][code] = reply.url
                elif host == "semanticscholar.org" and (
                    m := re.fullmatch(r"/author/(?:[^/]+/)?(\d+)/?", path)
                ):
                    out["semantic_scholar"][m[1]] = reply.url
                elif host == "openalex.org" and re.fullmatch("/[aA][0-9]+/?", path):
                    out["openalex"][path.strip("/").upper()] = reply.url
            elif (
                host in ("doi.org", "dx.doi.org")
                and re.fullmatch(r"/10\.\d{4,9}/\S+", path, re.I)
                and len(path) < 170
            ):
                out["doi"][path[1:].lower()] = reply.url
            elif host == "arxiv.org" and (
                m := re.fullmatch(
                    r"/(?:abs|pdf)/(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?/?", path
                )
            ):
                out["arxiv"][m[1]] = reply.url
    return out


def collect_ids(people, refs, rosters, client):
    by_ref = defaultdict(list)
    for school, rows in refs.items():
        for r in rows:
            if value := orcid(r.get("orcid")):
                by_ref[school, normname(r["name"])].append(
                    (
                        value,
                        "https://github.com/emeryberger/CSrankings/blob/gh-pages/csrankings.csv",
                    )
                )
    for school, rows in rosters.items():
        for r in rows:
            if value := orcid(r.get("orcid")):
                by_ref[school, normname(r["name"])].append((value, r["roster"]))
    ids = {}
    for k, group in people.items():
        for rid, p in group.items():
            a = public_ids(p, client)
            for n in aliases(p):
                for v, url in by_ref[k, n]:
                    a["orcid"].setdefault(v, url)
            proof = p["refresh"].get("dblp_identity") or {}
            registered = p["refresh"].get("bibliographic_name") or {}
            if code := orcid(registered.get("orcid")):
                a["orcid"].setdefault(code, registered["source"])
            if code := orcid(proof.get("orcid")):
                a["orcid"].setdefault(code, proof["record"])
            for work in (p.get("dblp") or {}).get("recent_papers", []):
                if m := re.match(
                    r"https?://(?:dx\.)?doi\.org/(10\.\d{4,9}/[^?#\s]+)",
                    work["url"],
                    re.I,
                ):
                    a["doi"][unquote(m[1]).lower()] = work["url"]
            ids[rid] = {k: dict(list(v.items())[:14]) for k, v in a.items()}
    return ids


def chunks(items, n):
    items = list(items)
    for start in range(0, len(items), n):
        yield items[start : start + n]


def api_key(provider):
    keyname = "OPENALEX_API_KEY" if provider == "openalex" else "S2_API_KEY"
    value = os.getenv(keyname, "").strip()
    if not value and os.getenv(keyname + "_FILE"):
        value = Path(os.environ[keyname + "_FILE"]).read_text().strip()
    return value


class Source:
    """Read public metadata. Only re-use successful batches in this invocation."""

    def __init__(self, provider, client):
        self.provider = provider
        self.client = client
        self.base = OA if provider == "openalex" else S2
        self.directory = (
            client.path
            / "citations"
            / hashlib.sha256(client.run.encode()).hexdigest()[:16]
            / provider
        )
        self.directory.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        secret = api_key(provider)
        self.gap = 0.65 if provider == "openalex" else (1.15 if secret else 20.0)
        self.backoffs = 0
        self.budget = 0.86
        self.next = 0
        self.stop = "http_429" if (self.directory / "rate-limited").exists() else None
        self.calls = Counter()
        if secret:
            if provider == "openalex":
                self.session.headers["Authorization"] = "Bearer " + secret
            else:
                self.session.headers["x-api-key"] = secret
        self.session.headers["User-Agent"] = "FacultyDirectoryResearch/1.0"
        self.observed = None

    def call(self, route, params, payload=None):
        request = json.dumps(
            [route, params, payload], sort_keys=True, ensure_ascii=False
        )
        path = self.directory / (
            hashlib.sha256(request.encode()).hexdigest() + ".json.gz"
        )
        if path.is_file():
            try:
                record = json.loads(gzip.decompress(path.read_bytes()))
                self.observed = record["observed_at"]
                self.calls["same_run"] += 1
                return record["data"]
            except (EOFError, ValueError, KeyError, TypeError, OSError, zlib.error):
                self.calls["corrupt_response"] += 1
        if self.stop:
            return None
        if self.provider == "openalex":
            estimate = (
                0.001
                if ("search" in params or ".search:" in params.get("filter", ""))
                else 0.0001
            )
            if self.budget < estimate:
                self.stop = "free_budget_guard"
                return None
            self.budget -= estimate
        for attempt in range(2):
            time.sleep(max(0, self.next - time.monotonic()))
            self.next = time.monotonic() + self.gap
            try:
                response = self.session.request(
                    "GET" if payload is None else "POST",
                    self.base + route,
                    params=params,
                    json=payload,
                    timeout=(6, 30),
                    allow_redirects=False,
                )
                status = response.status_code
                self.calls[str(status)] += 1
                if self.provider == "openalex":
                    remaining = response.headers.get("X-RateLimit-Remaining-USD")
                    # Leave headroom for all in-flight 0.001 USD queries.
                    if remaining and float(remaining) < 0.01:
                        self.stop = "free_budget_guard"
                if status in (401, 403, 429):
                    if (
                        status == 429
                        and self.provider == "semantic_scholar"
                        and not attempt
                        and self.backoffs < 3
                    ):
                        wait = response.headers.get("Retry-After", "")
                        if not wait or (wait.isdecimal() and int(wait) <= 300):
                            delay = max(180, int(wait or 0))
                            self.backoffs += 1
                            print(
                                "Semantic Scholar rate limit. Pausing",
                                delay,
                                "seconds",
                                flush=True,
                            )
                            self.next = time.monotonic() + delay
                            continue
                    try:
                        code = response.json().get("code")
                    except (ValueError, AttributeError):
                        code = None
                    self.stop = (
                        "key_not_activated"
                        if code == "key_not_activated"
                        else "http_" + str(status)
                    )
                    if status == 429:
                        atomic(self.directory / "rate-limited", b"429\n")
                    return None
                if status >= 500:
                    time.sleep(2)
                    continue
                if status != 200:
                    if self.calls[str(status)] >= 3:
                        self.stop = "http_" + str(status)
                    return None
                data = response.json()
                if not isinstance(data, (dict, list)):
                    return None
                self.observed = datetime.now(timezone.utc).date().isoformat()
                record = dict(data=data, observed_at=self.observed)
                atomic(
                    path,
                    gzip.compress(
                        json.dumps(record, ensure_ascii=False).encode(), mtime=0
                    ),
                )
                return data
            except (requests.RequestException, ValueError):
                self.calls["network_or_parse_error"] += 1
        return None


def author_values(p, provider, item):
    if provider == "openalex":
        names = [
            item.get("display_name"),
            *list(item.get("display_name_alternatives") or []),
        ]
        uid = (item.get("id") or "").split("/")[-1]
        count = item.get("cited_by_count")
        link = "https://openalex.org/" + uid
        if not re.fullmatch("A[0-9]+", uid):
            return None
    else:
        names = [
            item.get("name"),
            *list((item.get("externalIds") or {}).get("DBLP") or []),
        ]
        uid = str(item.get("authorId") or "")
        count = item.get("citationCount")
        link = "https://www.semanticscholar.org/author/" + uid
        if not uid.isdigit():
            return None
    if type(count) is not int or count < 0 or not name_matches(p, names):
        return None
    return dict(total_citations=count, author_id=uid, profile_name=names[0], url=link)


def save(p, api, item, proof):
    if not (vals := author_values(p, api.provider, item)):
        return False
    if api.provider == "openalex":
        # Recent papers can be clean even while the lifetime profile
        # contains older namesakes. Save a compact, auditable summary.
        years = defaultdict(set)
        for row in item.get("affiliations") or []:
            uid = ((row.get("institution") or {}).get("id") or "").rsplit("/", 1)[-1]
            if not uid:
                continue
            for year in row.get("years") or []:
                if isinstance(year, int) and 1800 <= year <= int(api.observed[:4]):
                    years[uid].add(year)
        if years:
            dates = set.union(*years.values())
            campus = years.get(INSTITUTION_IDS.get(p.get("school_key")), set())
            proof = dict(
                proof,
                affiliation_history=dict(
                    first=min(dates),
                    last=max(dates),
                    institutions=len(years),
                    years_at_school=len(campus),
                    distinct_years=len(dates),
                    max_in_one_year=max(
                        sum(t in y for y in years.values()) for t in dates
                    ),
                ),
            )
    p.setdefault("citation_metrics", {})[api.provider] = dict(
        **vals, observed_at=api.observed, status="verified", evidence=proof
    )
    return True


def institution_match(p, author, year):
    for row in author.get("affiliations") or []:
        inst = row.get("institution") or {}
        school = clean(inst.get("display_name")).removeprefix("The ").replace("–", "-")
        if school == "Purdue University West Lafayette":
            school = "Purdue University"
        years = [v for v in row.get("years", []) if type(v) is int and v <= year]
        if years and max(years) >= year - 6 and school_match(p["school_key"], school):
            return dict(
                method="name_and_affiliation",
                school=inst["display_name"],
                year=max(years),
                source=inst.get("id"),
            )


def enrich_openalex(rows, ids, api):
    by_orcid = defaultdict(list)
    for rid, p in rows.items():
        p["refresh"].pop("openalex_work_candidates", None)
        matches = ids[rid].get("orcid", {})
        if len(matches) == 1:
            by_orcid[next(iter(matches))].append(rid)
    fields = (
        "id,display_name,display_name_alternatives,orcid,cited_by_count,affiliations"
    )
    split = set()

    def lookup(batch):
        res = api.call(
            "authors",
            dict(filter="orcid:" + "|".join(batch), select=fields, per_page=100),
        )
        if not res:
            return
        if res.get("meta", {}).get("count", 0) > len(res.get("results", [])):
            if len(batch) > 1:
                mid = len(batch) // 2
                lookup(batch[:mid])
                lookup(batch[mid:])
            return
        authors = defaultdict(list)
        for item in res.get("results", []):
            code = orcid(item.get("orcid"))
            if code in batch:
                authors[code].append(item)
        for code, hits in authors.items():
            if len(by_orcid[code]) != 1:
                split.update(by_orcid[code])
                continue
            rid = by_orcid[code][0]
            if len(hits) != 1:
                split.add(rid)
                for h in hits:
                    if v := author_values(rows[rid], "openalex", h):
                        rows[rid]["refresh"].setdefault("openalex_work_candidates", {})[
                            v["author_id"]
                        ] = "shared_orcid"
                continue
            school = institution_match(rows[rid], hits[0], int(api.observed[:4]))
            save(
                rows[rid],
                api,
                hits[0],
                dict(
                    method="orcid",
                    id=code,
                    source=ids[rid]["orcid"][code],
                    affiliation=school,
                ),
            )

    for batch in chunks(sorted(by_orcid), 60):
        lookup(batch)
    print(
        "OpenAlex ORCID",
        sum("openalex" in p.get("citation_metrics", {}) for p in rows.values()),
        dict(api.calls),
        flush=True,
    )
    # Names only retrieve candidates. Require a recent, explicit affiliation.
    names = defaultdict(lambda: defaultdict(list))
    for rid, p in rows.items():
        if (
            "openalex" in p.get("citation_metrics", {})
            or len(ids[rid].get("orcid", {})) > 1
        ):
            continue
        name = clean(re.sub(r"[^a-zA-ZÀ-ž' -]", " ", p["name"]))
        if len(name.split()) >= 2 and len(name) < 70:
            names[p["school_key"]][name].append(rid)

    def search(school, group):
        if api.stop:
            return
        # Author filters use a pipe, not the boolean syntax of full-text work searches.
        query = (
            "affiliations.institution.id:"
            + INSTITUTION_IDS[school]
            + ",display_name:"
            + "|".join(group)
        )
        res = api.call("authors", dict(filter=query, select=fields, per_page=200))
        if not res:
            return
        if res.get("meta", {}).get("count", 0) > len(res.get("results", [])):
            if len(group) > 1:
                mid = len(group) // 2
                search(school, group[:mid])
                search(school, group[mid:])
            return
        for name in group:
            for rid in names[school][name]:
                p = rows[rid]
                hits = {}
                for author in res.get("results", []):
                    if not author_values(p, "openalex", author):
                        continue
                    value = orcid(author.get("orcid"))
                    if (
                        value
                        and ids[rid].get("orcid")
                        and value not in ids[rid]["orcid"]
                    ):
                        continue
                    proof = institution_match(p, author, int(api.observed[:4]))
                    if proof:
                        hits[author["id"]] = (author, proof)
                if len(hits) == 1 and rid not in split:
                    author, proof = next(iter(hits.values()))
                    save(p, api, author, proof)
                elif hits:
                    for uri in hits:
                        p["refresh"].setdefault("openalex_work_candidates", {})[
                            uri.split("/")[-1]
                        ] = "nonunique_or_split_profile"

    for school in sorted(names):
        if school not in INSTITUTION_IDS:
            continue
        for group in chunks(sorted(names[school]), 24):
            search(school, group)
        print(
            "OpenAlex affiliation",
            school,
            sum("openalex" in p.get("citation_metrics", {}) for p in rows.values()),
            dict(api.calls),
            flush=True,
        )
    for rid in split:
        rows[rid]["refresh"]["openalex_ambiguous_orcid"] = True
    return api.calls


def enrich_semantic(rows, ids, api):
    candidates = defaultdict(dict)
    for rid, p in rows.items():
        explicit = ids[rid].get("semantic_scholar", {})
        if len(explicit) == 1:
            uid, source = next(iter(explicit.items()))
            candidates[rid][uid] = {"method": "linked_profile", "source": source}

    def confirm():
        index = defaultdict(list)
        for rid, by_id in candidates.items():
            if len(by_id) == 1 and "semantic_scholar" not in rows[rid].get(
                "citation_metrics", {}
            ):
                index[next(iter(by_id))].append(rid)
        for batch in chunks(sorted(index), 150):
            result = api.call(
                "author/batch",
                {"fields": "name,externalIds,citationCount,affiliations"},
                {"ids": batch},
            )
            if not result or not isinstance(result, list):
                continue
            for item in result:
                if not item:
                    continue
                uid = str(item.get("authorId", ""))
                if uid not in index or len(index[uid]) != 1:
                    continue
                rid = index[uid][0]
                save(rows[rid], api, item, candidates[rid][uid])

    confirm()
    # The public paper-search endpoint can be throttled independently.
    # Check linked authors first and share the same request pacing.
    if isinstance(api, Source) and api.observed and not api.stop:
        from .publications import semantic_works

        semantic_works(rows, api.client, api.observed[:10], api=api)
    papers = defaultdict(list)
    for rid, a in ids.items():
        # Direct author links are always checked. Spend the limited public
        # paper endpoint on records still missing an author-level measurement.
        if (
            candidates[rid]
            or rows[rid]
            .get("citation_metrics", {})
            .get("openalex", {})
            .get("total_citations")
            is not None
            or rows[rid].get("google_scholar", {}).get("total_citations") is not None
        ):
            continue
        for typ in ("doi", "arxiv"):
            for ref in list(a.get(typ, {}))[:5]:
                papers[typ.upper() + ":" + ref].append(rid)
    seen = defaultdict(lambda: defaultdict(dict))
    for batch in chunks(sorted(papers), 400):
        result = api.call(
            "paper/batch", {"fields": "title,authors,externalIds"}, {"ids": batch}
        )
        if not result or not isinstance(result, list) or len(result) != len(batch):
            continue
        for ref, work in zip(batch, result):
            if not work or not work.get("paperId"):
                continue
            raw = work.get("externalIds") or {}
            if ref.casefold() not in {
                str(k).casefold() + ":" + str(v).casefold() for k, v in raw.items()
            }:
                continue
            for rid in papers[ref]:
                matches = [
                    str(a.get("authorId"))
                    for a in work.get("authors", [])
                    if a.get("authorId") and name_matches(rows[rid], [a.get("name")])
                ]
                if len(matches) == 1:
                    seen[rid][matches[0]][work["paperId"]] = ref
    for rid, choices in seen.items():
        for uid, works in choices.items():
            if len(works) >= 2:
                candidates[rid][uid] = dict(
                    method="two_named_papers", work_ids=sorted(works.values())[:3]
                )
    confirm()
    return api.calls


def openalex_papers(rows, ids, api):
    """Resolve remaining ambiguous names with two distinct matching publication DOIs."""
    pending = defaultdict(set)
    for rid, p in rows.items():
        if (
            "openalex" in p.get("citation_metrics", {})
            or len(ids[rid].get("orcid", {})) > 1
        ):
            continue
        paper_ids = [
            doi for doi in ids[rid].get("doi", {}) if not re.search(r"[|, ]", doi)
        ]
        paper_ids.extend("10.48550/arxiv." + v for v in ids[rid].get("arxiv", {}))
        for doi in list(dict.fromkeys(paper_ids))[:6]:
            pending[doi].add(rid)
    seen = defaultdict(lambda: defaultdict(dict))
    for batch in chunks(sorted(pending), 35):
        res = api.call(
            "works",
            dict(
                filter="doi:" + "|".join(batch),
                select="id,doi,authorships",
                per_page=100,
            ),
        )
        if not res:
            continue
        for work in res.get("results", []):
            doi = (work.get("doi") or "").lower().removeprefix("https://doi.org/")
            if doi not in batch or not work.get("id"):
                continue
            for rid in pending[doi]:
                matched = set()
                for authorship in work.get("authorships", []):
                    a = authorship.get("author") or {}
                    uid = (a.get("id") or "").split("/")[-1]
                    if not re.fullmatch("A[0-9]+", uid):
                        continue
                    if name_matches(
                        rows[rid],
                        [a.get("display_name"), authorship.get("raw_author_name")],
                    ):
                        matched.add(uid)
                if len(matched) == 1:
                    seen[rid][next(iter(matched))][work["id"]] = doi
    owners = defaultdict(list)
    for rid, candidates in seen.items():
        approved = [u for u, works in candidates.items() if len(works) >= 2]
        if len(approved) == 1:
            owners[approved[0]].append(rid)
    for batch in chunks(sorted(owners), 50):
        res = api.call(
            "authors",
            dict(
                filter="openalex:" + "|".join(batch),
                select="id,display_name,display_name_alternatives,orcid,cited_by_count,affiliations",
                per_page=100,
            ),
        )
        if not res:
            continue
        for a in res.get("results", []):
            uid = (a.get("id") or "").split("/")[-1]
            if uid not in batch or len(owners[uid]) != 1:
                continue
            rid = owners[uid][0]
            value = orcid(a.get("orcid"))
            expected = ids[rid].get("orcid", {})
            if expected and value and value not in expected:
                continue
            save(
                rows[rid],
                api,
                a,
                dict(
                    method="two_named_papers",
                    work_ids=sorted(seen[rid][uid].values())[:3],
                ),
            )


def audit_author_links(rows, ids, api, works):
    """Quarantine ORCID-only assignments lacking independent institution or paper support."""
    subset = {}
    for rid, p in rows.items():
        m = p.get("citation_metrics", {}).get("openalex") or {}
        proof = m.get("evidence") or {}
        gs = p.get("google_scholar", {}).get("total_citations")
        total = m.get("total_citations")
        unconfirmed = proof.get("method") == "orcid" and not proof.get("affiliation")
        extreme = (
            type(gs) is int
            and type(total) is int
            and max(gs, total) >= 500
            and max(gs, total) > 10 * max(1, min(gs, total))
        )
        if not (unconfirmed or extreme):
            continue
        subset[rid] = {**p, "citation_metrics": {}}
        for work in works.get(rid, []):
            mdoi = re.match(
                r"https?://(?:dx\.)?doi\.org/(10\.\d{4,9}/[^?#\s]+)",
                work.get("url") or "",
                re.I,
            )
            if mdoi:
                ids[rid].setdefault("doi", {})[unquote(mdoi[1]).lower()] = work["url"]
    openalex_papers(subset, ids, api)
    for rid, checked in subset.items():
        p = rows[rid]
        original = p["citation_metrics"]["openalex"]
        proof = original["evidence"]
        fresh = checked["citation_metrics"].get("openalex")
        if fresh and fresh["author_id"] == original["author_id"]:
            proof["corroborated_work_ids"] = fresh["evidence"]["work_ids"]
        elif fresh or (proof["method"] == "orcid" and not proof.get("affiliation")):
            reason = (
                "conflicting_paper_identity"
                if fresh
                else "orcid_without_affiliation_or_papers"
            )
            p["refresh"]["openalex_hold"] = dict(
                reason=reason, candidate=original, paper_check=fresh
            )
            p["citation_metrics"]["openalex"] = dict(
                status=reason, total_citations=None
            )


def refresh(
    people,
    refs,
    rosters,
    client,
    day,
    *,
    providers=("openalex", "semantic_scholar"),
    works=None,
):
    rows = {i: p for group in people.values() for i, p in group.items()}
    ids = collect_ids(people, refs, rosters, client)
    publications = defaultdict(list)
    for group in (works or {}).values():
        for item in group:
            publications[item["faculty_id"]].append(item)
    for papers in publications.values():
        papers.sort(key=lambda q: (-q["year"], q["title"].casefold(), q["dblp_key"]))
    summary = {}
    for provider in providers:
        api = Source(provider, client)
        history = {
            rid: p.setdefault("citation_metrics", {}).pop(provider, {})
            for rid, p in rows.items()
        }
        try:
            if provider == "openalex":
                enrich_openalex(rows, ids, api)
                openalex_papers(rows, ids, api)
                supplemental_authors(rows, refs, ids, api)
                audit_author_links(rows, ids, api, publications)
            elif provider == "semantic_scholar":
                enrich_semantic(rows, ids, api)
            else:
                raise ValueError("unknown citation provider")
        except (ValueError, TypeError, KeyError, AttributeError, OSError) as err:
            api.stop = "response_error_" + type(err).__name__
        finally:
            api.session.close()
        if provider == "openalex":
            for p in rows.values():
                metric = p["citation_metrics"].get(provider, {})
                proof = metric.get("evidence", {})
                if (
                    proof.get("method") == "orcid"
                    and not proof.get("affiliation")
                    and not proof.get("corroborated_work_ids")
                ):
                    p["citation_metrics"][provider] = dict(
                        status="missing_affiliation", total_citations=None
                    )
        attributed = defaultdict(list)
        for rid, p in rows.items():
            item = p["citation_metrics"].get(provider)
            if item and item.get("author_id"):
                attributed[item["author_id"]].append(rid)
        for uid, members in attributed.items():
            if len(members) > 1:
                strong = [
                    rid
                    for rid in members
                    if rows[rid]["citation_metrics"][provider]["evidence"]["method"]
                    in ("orcid", "linked_profile", "two_named_papers")
                ]
                for rid in members:
                    if len(strong) == 1 and strong[0] == rid:
                        continue
                    rows[rid]["citation_metrics"][provider] = dict(
                        status="shared_author_id", author_id=uid, total_citations=None
                    )
        for rid, p in rows.items():
            if provider in p["citation_metrics"]:
                continue
            before = history[rid]
            status = api.stop or "no_confirmed_author"
            if provider == "semantic_scholar" and status == "http_429":
                status = "source_paused_after_429"
                if not ids[rid].get("semantic_scholar"):
                    if (
                        p.get("citation_metrics", {})
                        .get("openalex", {})
                        .get("total_citations")
                        is not None
                        or p.get("google_scholar", {}).get("total_citations")
                        is not None
                    ):
                        status = "other_index_available"
                    elif not ids[rid].get("doi") and not ids[rid].get("arxiv"):
                        status = "no_author_or_paper_id"
            if provider == "openalex" and p["refresh"].get("openalex_ambiguous_orcid"):
                status = "multiple_authors_for_orcid"
            if (
                type(before.get("total_citations")) is int
                and before.get("evidence")
                and before.get("status") in ("verified", "retained")
                and status.startswith(
                    ("http_", "free_budget", "network_", "key_", "response_error")
                )
            ):
                item = dict(
                    before, status="retained", last_check=status, checked_at=day
                )
            else:
                item = dict(status=status, checked_at=day, total_citations=None)
            p["citation_metrics"][provider] = item
        summary[provider] = dict(
            calls=dict(api.calls),
            stop=api.stop,
            status=dict(
                Counter(
                    p["citation_metrics"][provider]["status"] for p in rows.values()
                )
            ),
            evidence=dict(
                Counter(
                    p["citation_metrics"][provider]["evidence"]["method"]
                    for p in rows.values()
                    if p["citation_metrics"][provider].get("evidence")
                )
            ),
        )
    for p in rows.values():
        review = []
        if p["refresh"].get("openalex_hold"):
            review.append(p["refresh"]["openalex_hold"])
        values = {
            name: metric.get("total_citations")
            for name, metric in p["citation_metrics"].items()
        }
        values["google_scholar"] = p["google_scholar"].get("total_citations")
        measured = {k: n for k, n in values.items() if type(n) is int}
        if (
            len(measured) > 1
            and max(measured.values()) >= 500
            and max(measured.values()) > 10 * max(1, min(measured.values()))
        ):
            review.append(dict(reason="cross_source_difference", observations=measured))
        if any(
            x.get("status") == "shared_author_id"
            for x in p["citation_metrics"].values()
        ):
            review.append(dict(reason="shared_author_id"))
        if review:
            p["citation_review"] = review
        else:
            p.pop("citation_review", None)
    return summary


def supplemental_authors(rows, refs, ids, api):
    """Recover an omitted middle name, or one same-school author on a split ORCID.
    Keep the school roster unchanged and require the returned institution as well.
    """
    from .directories import CSR

    by_school = defaultdict(list)
    for rid, p in rows.items():
        if p.get("refresh", {}).get("official_directory_seen"):
            by_school[p["school_key"]].append(rid)
    links = defaultdict(lambda: defaultdict(set))
    for school, group in by_school.items():
        for entry in refs.get(school, []):
            code = orcid(entry.get("orcid"))
            if not code:
                continue
            name = re.sub(r"\s+\d{4}$", "", entry.get("name") or "")
            pieces = name.split()
            if len(pieces) < 2:
                continue
            owners = [
                rid
                for rid in group
                if any(
                    len((t := n.split())) >= 2
                    and key(t[0]) == key(pieces[0])
                    and key(t[-1]) == key(pieces[-1])
                    and (
                        len(t) == 2
                        or len(pieces) == 2
                        or [key(v)[:1] for v in t[1:-1]]
                        == [key(v)[:1] for v in pieces[1:-1]]
                    )
                    for n in names_for(rows[rid])
                    if n
                )
            ]
            if len(owners) == 1:
                links[owners[0]][code].add(name)
    pending = defaultdict(list)
    for rid, p in rows.items():
        if p.get("citation_metrics", {}).get("openalex") or not p.get(
            "refresh", {}
        ).get("official_directory_seen"):
            continue
        orig = ids[rid].get("orcid", {})
        choices = set(orig) | set(links[rid])
        if len(choices) == 1:
            pending[next(iter(choices))].append(rid)
    query = (
        "id,display_name,display_name_alternatives,orcid,cited_by_count,affiliations"
    )
    for batch in chunks(sorted(pending), 35):
        response = api.call(
            "authors",
            dict(filter="orcid:" + "|".join(batch), select=query, per_page=100),
        )
        if not response or response.get("meta", {}).get("count", 0) > len(
            response.get("results", [])
        ):
            continue
        hits = defaultdict(dict)
        for author in response.get("results", []):
            code = orcid(author.get("orcid"))
            if code not in batch or len(pending[code]) != 1:
                continue
            rid = pending[code][0]
            p = rows[rid]
            school = institution_match(p, author, int(api.observed[:4]))
            if school and author_values(p, "openalex", author):
                hits[rid][author["id"]] = (code, author, school)
        for rid, choices in hits.items():
            if len(choices) != 1:
                continue
            code, a, school = next(iter(choices.values()))
            source = ids[rid].get("orcid", {}).get(code, CSR)
            # Do not merge an ORCID assigned to multiple OpenAlex authors
            # without a unique current employer, and do not sum their totals.
            save(
                rows[rid],
                api,
                a,
                dict(
                    method="orcid",
                    id=code,
                    source=source,
                    affiliation=school,
                    listed_names=sorted(links[rid][code]),
                    resolution="unique_name_orcid_and_institution",
                ),
            )
