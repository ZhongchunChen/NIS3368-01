"""Work-level recovery from publisher deposits with explicit byline/affiliation checks."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import date
from urllib.parse import urlencode

from .alumni import key
from .author_index import school_match
from .citation_sources import orcid
from .identity import compatible, variants
from .net import clean
from .publications import canonical_doi, evidence, make

CAMPUS = {
    "berkeley": "University of California Berkeley",
    "illinois": "University of Illinois Urbana-Champaign",
    "utexas": "University of Texas at Austin",
    "ucsd": "University of California San Diego",
    "ucla": "University of California Los Angeles",
    "chicago": "University of Chicago",
    "michigan": "University of Michigan",
    "cmu": "Carnegie Mellon University",
    "wisc": "University of Wisconsin Madison",
    "maryland": "University of Maryland College Park",
    "purdue": "Purdue University",
    "umass": "University of Massachusetts Amherst",
}


def endpoint(person, day):
    n = clean(re.sub(r"\([^()]*\)", "", person["name"]))
    school = CAMPUS.get(person["school_key"], person["school"].replace("--", " "))
    return "https://api.crossref.org/works?" + urlencode(
        {
            "query.author": n,
            "query.affiliation": school,
            "filter": f"from-pub-date:{int(day[:4]) - 4}-01-01,until-pub-date:{day}",
            "rows": 30,
            "select": "DOI,title,author,published,type,container-title,relation,update-to",
        }
    )


def matches_school(school, raw):
    s = clean(re.sub(r"[,;():/–—−-]+", " ", raw or ""))
    if not s:
        return False
    if school_match(school, s):
        return True
    # Match a full university name, allowing department and address text.
    # Closely named campuses need explicit disambiguation.
    campus = CAMPUS.get(school)
    from .author_index import INSTITUTIONS

    if school in ("michigan", "purdue", "uw", "nyu", "ne", "penn") and re.search(
        r"\b(?:dearborn|flint|northwest|fort wayne|global campus|bothell|tacoma|abu dhabi|shanghai|northeastern university china|shenyang|qinhuangdao|indiana university of pennsylvania)\b",
        s,
        re.I,
    ):
        return False
    if school == "maryland" and re.search("Baltimore|Eastern Shore", s, re.I):
        return False
    if school == "illinois":
        s = re.sub("Illinois at Urbana", "Illinois Urbana", s, flags=re.I)
    if campus:
        campus = clean(re.sub(r"[,;():/–—−-]+", " ", campus))
        return bool(re.search(r"\b" + re.escape(campus) + r"\b", s, re.I))
    pattern = INSTITUTIONS.get(school)
    if not pattern:
        return False
    return bool(re.search(r"\b(?:" + pattern + r")\b", s, re.I))


def work(person, item, day, idset):
    from .publications import norm_title

    if item.get("type") not in (
        "proceedings-article",
        "journal-article",
        "posted-content",
    ) or item.get("update-to"):
        return
    doi = canonical_doi(item.get("DOI"))
    raw = item.get("title") or []
    if not doi or not raw or not isinstance(raw[0], str):
        return
    title = clean(re.sub(r"<[^<>]*>", "", raw[0]))
    if len(norm_title(title)) < 14 or re.search(
        r"^(?:abstract\b|workshop on\b|book review\b|peer review\b|guest editorial\b|supplement\b|correction\b|introduction to the special|author.s reply\b)",
        title,
        re.I,
    ):
        return
    try:
        values = item["published"]["date-parts"][0]
        dt = date(*((values + [1, 1])[:3]))
        if dt.isoformat() > day:
            return
    except (TypeError, ValueError, KeyError, IndexError):
        return
    hits = []
    for a in item.get("author") or []:
        full = clean((a.get("given") or "") + " " + (a.get("family") or ""))
        if not full or len(key(a.get("given") or "")) < 2:
            continue
        if not any(compatible(v, full) for v in variants(person["name"])):
            continue
        code = orcid(a.get("ORCID"))
        if code and idset and code not in idset:
            continue
        aff = next(
            (
                s["name"]
                for s in a.get("affiliation") or []
                if matches_school(person["school_key"], s.get("name"))
            ),
            None,
        )
        if not aff and not (code and code in idset):
            continue
        hits.append((full, code, aff))
    if len(hits) != 1:
        return
    name, code, aff = hits[0]
    venue = (item.get("container-title") or [""])[0]
    if item["type"] != "posted-content" and not venue:
        return
    kind = "preprint" if item["type"] == "posted-content" else "published"
    url = "https://doi.org/" + doi
    proof = evidence(
        "crossref",
        "https://api.crossref.org/works/" + doi,
        author=name,
        authorship="deposited_byline_and_institution"
        if aff
        else "deposited_byline_and_orcid",
        affiliation=aff,
        orcid=code,
        provider_type=item["type"],
    )
    entry = make(
        title, dt.year, venue, url, kind, proof, int(day[:4]) - 4, int(day[:4]), doi
    )
    if entry:
        entry["byline"] = [
            clean((a.get("given") or "") + " " + (a.get("family") or ""))
            for a in (item.get("author") or [])[:40]
        ]
    return entry


def recover(people, ids, client, day, covered):
    out = defaultdict(list)
    stats = Counter()
    # A staged refresh may reopen the same live run. Preserve its rate
    # limit, and keep the successful responses already collected in it.
    paused = False
    if hasattr(client, "db") and hasattr(client, "lock"):
        with client.lock:
            paused = bool(
                client.db.execute(
                    "select 1 from pages where run=? and code in (403,429) and key like 'https://api.crossref.org/works?%' limit 1",
                    (client.run,),
                ).fetchone()
            )
        if paused:
            stats["paused_in_run"] += 1
    for rid, p in sorted(people.items()):
        if rid in covered or not p.get("refresh", {}).get("official_directory_seen"):
            continue
        codes = set(ids.get(rid, {}).get("orcid", {}))
        if len(codes) > 1:
            stats["conflicting_ids"] += 1
            continue
        url = endpoint(p, day)
        r = client.cached_ok(url) if paused else client.get(url)
        if not r:
            stats["skipped_after_cooldown"] += 1
            continue
        stats["requested"] += 1
        if not r.ok:
            stats[r.error] += 1
            if r.status in (403, 429):
                paused = True
            continue
        try:
            obj = json.loads(r.body)["message"]
            candidates = obj["items"]
            if obj.get("total-results", 0) > len(candidates):
                stats["truncated"] += 1
        except (TypeError, ValueError, KeyError, AttributeError):
            stats["bad_response"] += 1
            continue
        for v in candidates:
            try:
                row = work(p, v, day, codes)
                if row:
                    out[rid].append(row)
            except (TypeError, AttributeError, ValueError, IndexError):
                stats["bad_record"] += 1
    return out, dict(
        stats, matched_profiles=len(out), works=sum(map(len, out.values()))
    )
