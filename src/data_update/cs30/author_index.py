"""Cross-check names against DBLP's public author records, never a name-only join."""

from __future__ import annotations

import gzip
import json
import re
import zlib
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from .bibliography import AUTHOR, KEY, elements, value
from .evidence import names_for, normname
from .identity import link_key, raw_name
from .net import atomic, weburl
from .scholar import profile_id


def abbreviated(name):
    """Index spelling variants for discovery, never as a publication key."""
    parts = re.sub(r"\s+\d{4}$", "", name).split()
    if len(parts) < 2 or len(parts[0]) < 2:
        return None
    return "@" + normname(parts[0] + " " + parts[-1])


def directory_index(dump, path, names):
    """Cache only the author pages for requested names, including negative lookups."""
    try:
        index = json.loads(gzip.decompress(path.read_bytes()))
        if not isinstance(index, dict):
            index = {}
    except (OSError, EOFError, ValueError, zlib.error):
        index = {}
    missing = set(names) - index.keys()
    if not missing:
        return index
    for name in missing:
        index[name] = []
    for _, raw in elements(dump, [b"www"]):
        head = raw[: raw.index(b">")]
        if b"homepages/" not in head or b"disambiguation" in head:
            continue
        key = KEY.search(head)
        if not key or not key[1].startswith(b"homepages/"):
            continue
        # Only use a primary author name. Alias strings can be shared by many people.
        author = AUTHOR.search(raw)
        if not author:
            continue
        label = value(author[1])
        name = normname(label)
        targets = {name}
        if b"<url" in raw or b"affiliation" in raw:
            if reduced := abbreviated(label):
                targets.add(reduced)
        if not targets.intersection(missing):
            continue
        pid = key[1][len(b"homepages/") :].decode("ascii", "replace")
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", pid):
            continue
        urls = [value(x) for x in re.findall(rb"<url(?:\s[^>]*)?>(.*?)</url>", raw)]
        notes = [
            value(x)
            for x in re.findall(
                rb'<note[^>]*\btype="affiliation"[^>]*>(.*?)</note>', raw
            )
        ]
        codes = set(re.findall(rb'\borcid="([0-9X-]{19})"', raw))
        candidate = dict(
            pid=pid,
            name=label,
            urls=urls,
            affiliations=notes,
            orcids=sorted(x.decode("ascii") for x in codes),
        )
        for target in targets.intersection(missing):
            index[target].append(candidate)
    atomic(
        path,
        gzip.compress(
            json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode(),
            mtime=0,
        ),
    )
    return index


def personal_key(raw):
    """Accept only a specific profile or a personal domain, never an institution's root."""
    url = weburl(raw)
    if not url:
        return None
    u = urlsplit(url)
    host = u.hostname.removeprefix("www.")
    path = u.path.rstrip("/")
    if not path and not host.endswith((".github.io", ".gitlab.io")):
        return None
    if re.fullmatch(
        r"/(?:people|faculty|staff|index(?:\.html?)?|home|about|directory|team|group|members)",
        path,
        re.I,
    ):
        return None
    return (host, path, u.query)


def records_for(people, dump, cache, revision):
    rows = [
        p
        for group in people.values()
        for p in group.values()
        if not p.get("dblp_candidate_for_review")
    ]
    by_name = defaultdict(set)
    owners = defaultdict(set)
    for p in rows:
        cert = p.get("refresh", {}).get("bibliographic_name") or {}
        for n in [*names_for(p), cert.get("name"), *cert.get("aliases", [])]:
            if n and len(n.split()) >= 2 and len(normname(n)) >= 5:
                by_name[normname(n)].add(p["id"])
                if abbrev := abbreviated(n):
                    by_name[abbrev].add(p["id"])
        for url in p.get("refresh", {}).get("named_profile_pages", []):
            if k := link_key(url):
                owners[k].add(p["id"])
    if not by_name:
        return {}
    path = Path(cache) / ("authors-v4-" + revision + ".json.gz")
    index = directory_index(dump, path, by_name)
    out = {}
    for p in rows:
        rf = p.get("refresh", {})
        cert = rf.get("bibliographic_name") or {}
        names = {
            normname(n)
            for n in [*names_for(p), cert.get("name"), *cert.get("aliases", [])]
            if n
        }
        candidates = {
            a["pid"]: a
            for n in names
            for a in index.get(n, [])
            if p["id"] in by_name[n]
        }
        from .identity import compatible

        exact_pids = set(candidates)
        keys = {abbreviated(n) for n in names_for(p) if n}
        for k in keys - {None}:
            for a in index.get(k, []):
                if any(
                    compatible(n, re.sub(r"\s+\d{4}$", "", a["name"]))
                    for n in names_for(p)
                    if n
                ):
                    candidates.setdefault(a["pid"], a)
        trusted = {
            link_key(u)
            for u, check in rf.get("source_attempts", {}).items()
            if check.get("identity_confirmed") and check.get("result") == "read"
        }
        local = {
            k
            for u in rf.get("named_profile_pages", [])
            if (k := link_key(u)) and k in trusted and len(owners[k]) == 1
        }
        scholar = set(rf.get("scholar_profiles", {}))
        if ref := rf.get("scholar_reference"):
            scholar.add(ref["id"])
        matches = []
        for pid, a in candidates.items():
            urls = [u for u in a["urls"] if link_key(u) in local]
            ids = {uid for u in a["urls"] if (uid := profile_id(u))}
            by_id = bool(scholar and ids == scholar and len(ids) == 1)
            affiliation = next(
                (x for x in a["affiliations"] if school_match(p["school_key"], x)), None
            )
            # A numbered DBLP homonym needs its URL or a matching scholar identifier.
            unambiguous = (
                pid in exact_pids
                and len(exact_pids) == 1
                and not re.search(r" \d{4}$", a["name"])
                and len(by_name[normname(a["name"])]) == 1
            )
            by_school = bool(
                affiliation
                and unambiguous
                and rf.get("official_directory_seen")
                and rf.get("current_role_reconfirmed")
            )
            from .citation_sources import orcid

            codes = {oc for u in [*a.get("orcids", []), *a["urls"]] if (oc := orcid(u))}
            if codes and cert.get("orcid") and cert["orcid"] not in codes:
                continue
            register = bool(
                cert.get("name")
                and raw_name(a["name"])
                in {raw_name(n) for n in [cert["name"], *cert.get("aliases", [])]}
                and cert.get("school") == p.get("school_key")
                and rf.get("official_directory_seen")
                and rf.get("current_role_reconfirmed")
            )
            strong = register and bool(
                cert.get("orcid") in codes
                or cert.get("scholar") in ids
                or cert.get("verified_site")
                or affiliation
            )
            if (
                register
                and (cert.get("orcid") or cert.get("scholar"))
                and (
                    re.search(r" \d{4}$", a["name"])
                    or unambiguous
                    or (
                        cert.get("orcid")
                        and cert.get("scholar")
                        and len(by_name[normname(a["name"])]) == 1
                        and sum(
                            raw_name(item["name"]) == raw_name(a["name"])
                            for item in candidates.values()
                        )
                        == 1
                    )
                )
                and not (ids and cert.get("scholar") and cert["scholar"] not in ids)
            ):
                # The full DBLP key, including numeric disambiguator, is
                # explicitly mapped to this institution by CSRankings.
                strong = True
            alt = pid not in exact_pids and (
                urls
                or by_id
                or (cert.get("orcid") and cert.get("orcid") in codes)
                or (
                    affiliation
                    and len(candidates) == 1
                    and not re.search(r" \d{4}$", a["name"])
                    and rf.get("official_directory_seen")
                    and rf.get("current_role_reconfirmed")
                    and len(by_name[abbreviated(a["name"])]) == 1
                )
            )
            if not (urls or by_id or by_school or strong or alt):
                continue
            conflicting = bool(ids and scholar and not by_id)
            if (
                conflicting
                and not urls
                and not (
                    register
                    and cert.get("orcid") in codes
                    and any(
                        link_key(url) == link_key(cert.get("homepage"))
                        and link_key(url)
                        for url in a["urls"]
                    )
                )
            ):
                continue
            evidence = {
                "pid": pid,
                "author_name": a["name"],
                "record": "https://dblp.org/pid/" + pid + ".html",
            }
            if urls:
                evidence["matched_profile"] = urls[0]
            if strong:
                evidence["matched_register"] = cert
            if alt:
                evidence["matched_alternate_name"] = a["name"]
            if conflicting:
                evidence["scholar_id_conflict"] = True
            if by_id:
                evidence["matched_scholar_id"] = next(iter(ids))
            if affiliation:
                evidence["matched_affiliation"] = affiliation
            if len(ids) == 1 and (not scholar or by_id):
                evidence["scholar_id"] = next(iter(ids))
            orcids = {
                urlsplit(u).path.strip("/")
                for u in a["urls"]
                if weburl(u) and urlsplit(u).hostname in ("orcid.org", "www.orcid.org")
            }
            orcids.update(codes)
            if len(orcids) == 1:
                evidence["orcid"] = next(iter(orcids))
            matches.append(evidence)
        if len(matches) == 1:
            out[p["id"]] = matches[0]
    return out


# Only accept named institutions with unambiguous campus labels. Do not
# match similarly named schools, e.g. Washington University in St. Louis.
INSTITUTIONS = {
    "cmu": r"Carnegie Mellon University|CMU",
    "mit": r"Massachusetts Institute of Technology|MIT",
    "stanford": r"Stanford University",
    "berkeley": r"University of California,? Berkeley|UC Berkeley",
    "illinois": r"University of Illinois (?:at )?Urbana[- ]Champaign|UIUC",
    "cornell": r"Cornell University|Cornell Tech",
    "gatech": r"Georgia Institute of Technology|Georgia Tech",
    "utexas": r"University of Texas at Austin|University of Texas, Austin|UT Austin",
    "uw": r"University of Washington(?:, Seattle)?",
    "princeton": r"Princeton University",
    "michigan": r"University of Michigan(?:, Ann Arbor)?",
    "columbia": r"Columbia University",
    "caltech": r"California Institute of Technology|Caltech",
    "ucla": r"University of California,? Los Angeles|UCLA",
    "ucsd": r"University of California,? San Diego|UCSD",
    "wisc": r"University of Wisconsin(?:, |-)Madison",
    "harvard": r"Harvard University",
    "maryland": r"University of Maryland,? College Park",
    "purdue": r"Purdue University",
    "penn": r"University of Pennsylvania",
    "duke": r"Duke University",
    "usc": r"University of Southern California",
    "yale": r"Yale University",
    "jhu": r"Johns Hopkins University",
    "chicago": r"University of Chicago",
    "umass": r"University of Massachusetts,? Amherst",
    "brown": r"Brown University",
    "nyu": r"New York University|NYU",
    "ne": r"Northeastern University(?:, Boston)?",
    "northwestern": r"Northwestern University",
}


def school_match(school, note):
    pattern = INSTITUTIONS.get(school)
    return bool(
        pattern
        and re.fullmatch(
            r"(?:" + pattern + r")(?:, (?:[A-Z]{2}, )?(?:USA|US|United States))?",
            note,
            re.I,
        )
    )
