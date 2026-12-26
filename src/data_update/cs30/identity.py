"""Join the current school roster to name-disambiguated bibliographic records.

Name variants discover candidates. Keep a DBLP numeric suffix until the final
author comparison. Never use similarity, productivity or popularity as a tie breaker.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from urllib.parse import urlsplit

from .alumni import key
from .evidence import names_for
from .net import clean, weburl

NUMBER = re.compile(r" \d{4}$")


def raw_name(value):
    return clean(value).casefold().replace("’", "'")


def variants(value):
    """Explicit alternatives printed together on one roster, never a nickname dictionary."""
    name = NUMBER.sub("", clean(value))
    yield name
    if m := re.fullmatch(r'([\w.-]+) [("“]([\w.-]+)[)"”] (.+)', name):
        yield m[1] + " " + m[3]
        yield m[2] + " " + m[3]
    if m := re.fullmatch(r"([A-Z]\.) ([A-Za-z-]{3,}) (.+)", name):
        yield m[2] + " " + m[3]


def signature(n):
    words = [key(s) for s in n.split() if key(s)]
    if words and words[-1] in ("phd", "jr", "sr", "ii", "iii", "iv"):
        words.pop()
    return words


def compatible(left, right, *, initial=False):
    a, b = signature(left), signature(right)
    if len(a) < 2 or len(b) < 2 or a[-1] != b[-1]:
        return False
    if a[0] != b[0] and not (initial and len(a[0]) == 1 and a[0] == b[0][0]):
        return False
    if len(a) > 2 and len(b) > 2:
        if len(a) != len(b):
            return False
        for x, y in zip(a[1:-1], b[1:-1]):
            if x != y and (min(len(x), len(y)) > 1 or x[0] != y[0]):
                return False
    return True


def strict_byline(p, raw):
    """Canonical display names don't overrule a different given name in the source."""
    raw = clean(NUMBER.sub("", raw or "")).replace("ı", "i")
    if not raw:
        return False
    if raw.count(",") == 1:
        raw = " ".join(reversed([v.strip() for v in raw.split(",")]))
    names = [*names_for(p)]
    cert = p.get("refresh", {}).get("bibliographic_name") or {}
    if cert.get("name"):
        names.append(cert["name"])
    for name in names:
        if not name:
            continue
        for expected in variants(name.replace("ı", "i")):
            if compatible(raw, expected, initial=True) or key(expected) == key(raw):
                return True
            parts = expected.split()
            if len(parts) == 2 and key(parts[1] + " " + parts[0]) == key(raw):
                return True
    return False


def link_key(url):
    parsed = weburl(url)
    if not parsed:
        return
    u = urlsplit(parsed)
    host = u.hostname.removeprefix("www.")
    path = re.sub(r"/(?:index|home)(?:\.html?|\.php)?/?$", "", u.path, re.I).rstrip("/")
    if not path and (
        host.endswith(".edu")
        or host
        in {
            "github.com",
            "sites.google.com",
            "linkedin.com",
            "medium.com",
            "wordpress.com",
            "google.com",
            "scholar.google.com",
            "twitter.com",
            "x.com",
        }
    ):
        return
    if path.casefold() in {
        "/people",
        "/faculty",
        "/team",
        "/directory",
        "/research",
        "/students",
        "/about",
    }:
        return
    return host, path, u.query


def bind_register(people, refs):
    """Unique school record on both sides. Homonyms at the same school require a shared URL."""
    from .citation_sources import orcid
    from .directories import CSR

    ownership = Counter(raw_name(r["name"]) for g in refs.values() for r in g)
    stats = Counter()
    for school, g in people.items():
        byfamily = defaultdict(list)
        for r in refs.get(school, []):
            s = signature(NUMBER.sub("", r["name"]))
            if len(s) >= 2:
                byfamily[s[-1]].append(r)
        candidates = defaultdict(dict)
        claimants = defaultdict(set)
        for rid, p in g.items():
            rf = p["refresh"]
            rf.pop("bibliographic_name", None)
            if not rf.get("official_directory_seen") or not rf.get(
                "current_role_reconfirmed"
            ):
                continue
            sites = {
                link_key(u)
                for u, c in rf.get("source_attempts", {}).items()
                if c.get("identity_confirmed") and c.get("result") == "read"
            } - {None}
            for n in names_for(p):
                for variant in variants(n or ""):
                    s = signature(variant)
                    if len(s) < 2 or len(s[0]) < 2:
                        continue
                    for r in byfamily[s[-1]]:
                        if not any(compatible(variant, m) for m in variants(r["name"])):
                            continue
                        raw = raw_name(r["name"])
                        if ownership[raw] != 1:
                            continue
                        confirmed = link_key(r.get("homepage")) in sites
                        if not confirmed and variant != n and not orcid(r.get("orcid")):
                            continue
                        candidates[rid][raw] = (r, confirmed)
                        claimants[raw].add(rid)
        for rid, options in candidates.items():
            matched = [k for k, (r, ok) in options.items() if ok]
            extra = []
            if len(matched) == 1:
                choice = matched[0]
            elif len(options) == 1:
                choice = next(iter(options))
            else:
                # Some researchers register both their earlier and later DBLP names.
                # Reconcile only with a common stable identifier and personalized URL.
                records = [r for r, _ in options.values()]
                common = {orcid(r.get("orcid")) for r in records}
                sites = {link_key(r.get("homepage")) for r in records}
                scholars = {
                    r.get("scholarid")
                    for r in records
                    if re.fullmatch(r"[\w-]{12}", r.get("scholarid") or "")
                }
                if (
                    len(common) == 1
                    and None not in common
                    and len(sites) == 1
                    and None not in sites
                    and len(scholars) <= 1
                    and all(len(claimants[k]) == 1 for k in options)
                ):
                    choice = sorted(options)[0]
                    extra = sorted(
                        v["name"] for k, (v, _) in options.items() if k != choice
                    )
                    stats["registered_aliases"] += 1
                else:
                    stats["ambiguous_register"] += 1
                    continue
            if len(claimants[choice]) != 1:
                stats["multiple_roster_owners"] += 1
                continue
            r, confirmed = options[choice]
            sid = r.get("scholarid")
            sid = sid if re.fullmatch("[a-zA-Z0-9_-]{12}", sid or "") else None
            p = g[rid]
            existing = p["refresh"].get("scholar_profiles") or {}
            if sid and existing and sid not in existing:
                stats["scholar_conflict"] += 1
                continue
            p["refresh"]["bibliographic_name"] = dict(
                name=r["name"],
                school=school,
                affiliation=r.get("affiliation"),
                source=CSR,
                homepage=r.get("homepage"),
                verified_site=confirmed,
                orcid=orcid(r.get("orcid")),
                scholar=sid,
                aliases=extra,
            )
            stats["uniquely_linked"] += 1
            if NUMBER.search(r["name"]):
                stats["numbered"] += 1
    return dict(stats)


def resolve_employer(p, client):
    """Require a unique ORCID search result and a current, named academic appointment."""
    import json
    from urllib.parse import urlencode

    from .author_index import school_match
    from .campus_details import register_url, registry_record
    from .citation_sources import orcid

    n = clean(re.sub(r"\([^()]+\)", "", p["name"]))
    parts = n.split()
    if len(parts) < 2 or any(
        len(key(w)) < 2 or not re.fullmatch(r"[\w’'-]+", w)
        for w in (parts[0], parts[-1])
    ):
        return
    if not p["refresh"].get("official_directory_seen"):
        return
    query = f'given-names:"{parts[0]}" AND family-name:"{parts[-1]}"'
    for field in (
        "",
        " AND affiliation-org-name:"
        + json.dumps(p["school"].split("--")[0], ensure_ascii=False),
    ):
        endpoint = "https://pub.orcid.org/v3.0/expanded-search/?" + urlencode(
            dict(q=query + field, rows=10)
        )
        reply = client.get(endpoint)
        if not reply.ok:
            return
        try:
            result = json.loads(reply.body)
            hits = result.get("expanded-result") or []
            count = int(result.get("num-found") or 0)
        except (AttributeError, TypeError, ValueError):
            return
        if count <= len(hits):
            break
    if not hits or count > len(hits):
        return
    choices = set()
    for r in hits:
        code = orcid(r.get("orcid-id"))
        full = clean((r.get("given-names") or "") + " " + (r.get("family-names") or ""))
        if not code or not compatible(n, full):
            continue
        if any(
            school_match(
                p["school_key"], clean(v).removeprefix("The ").replace("–", "-")
            )
            for v in r.get("institution-name") or []
        ):
            choices.add(code)
    if len(choices) != 1:
        return
    code = choices.pop()
    url = register_url(code)
    record = registry_record(client.get(url), code, p)
    if not record:
        return
    data = record.get("activities-summary") or {}
    for group in (data.get("employments") or {}).get("affiliation-group") or []:
        for item in group.get("summaries") or []:
            entry = item.get("employment-summary") or {}
            institution = (
                clean((entry.get("organization") or {}).get("name"))
                .removeprefix("The ")
                .replace("–", "-")
            )
            role = clean(entry.get("role-title"))
            if (
                school_match(p["school_key"], institution)
                and not entry.get("end-date")
                and re.search(
                    r"\b(?:professor|faculty|lecturer|principal investigator)\b",
                    role,
                    re.I,
                )
                and not re.search(
                    r"\b(?:former|retired|emerit\w*|visiting|incoming)\b", role, re.I
                )
            ):
                return dict(
                    code=code,
                    institution=institution,
                    role=role,
                    source=url,
                    lookup=endpoint,
                )


def resolve_gaps(records, ids, client, skip):
    from concurrent.futures import ThreadPoolExecutor

    targets = [
        i
        for i, p in records.items()
        if i not in skip
        and not ids[i].get("orcid")
        and p["refresh"].get("official_directory_seen")
    ]
    with ThreadPoolExecutor(4) as pool:
        records_by_id = {
            i: r
            for i, r in zip(
                targets,
                pool.map(lambda i: resolve_employer(records[i], client), targets),
            )
            if r
        }
    owners = Counter(code for a in ids.values() for code in a.get("orcid", {}))
    owners.update(r["code"] for r in records_by_id.values())
    added = 0
    for i, r in records_by_id.items():
        if owners[r["code"]] != 1:
            continue
        ids[i].setdefault("orcid", {})[r["code"]] = r["source"]
        records[i]["refresh"]["orcid_employment"] = r
        added += 1
    return dict(searched=len(targets), matched=added)
