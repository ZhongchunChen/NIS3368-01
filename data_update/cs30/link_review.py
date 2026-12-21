"""Validate distinct personal pages against their final URLs and explicit moves."""

from __future__ import annotations

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from .alumni import key, person_url, text, tree
from .evidence import inspect_page, names_for, own_domain
from .net import weburl
from .profile_fields import home_candidate

MOVED = re.compile(
    r"\b(?:my |this |the )?(?:(?:personal )?(?:web ?(?:site|page)|home ?page)|I)\s+(?:has |have |['’]ve |is )?(?:been )?(?:relocated|moved|changed|redirecting)(?:\s+(?:to|here))?|\bnew (?:personal )?(?:web ?(?:site|page)|home ?page)\b",
    re.I,
)


def canonical(u):
    v = urlsplit(weburl(u) or "")
    path = re.sub(r"/(?:index|home)(?:\.html?|\.php)?/?$", "", v.path, re.I).rstrip("/")
    path = re.sub(r"/people/(?:all-)?faculty/", "/people/faculty/", path)
    return ((v.hostname or "").removeprefix("www."), path, v.query)


def linked_urls(reply, p):
    if not reply or not reply.ok:
        return []
    doc = tree(reply.body)
    if doc is None:
        return []
    names = names_for(p)
    vals = []
    for a in doc.xpath("//a[@href]"):
        url = person_url(weburl(reply.url, a.get("href")))
        if not url:
            continue
        label = key(text(a))
        owner_label = any(
            label
            in {
                key(n + "s " + s)
                for s in ("website", "webpage", "homepage", "personal website")
            }
            or label
            in {
                key(s + " for " + n)
                for s in ("website", "homepage", "webpage", "personal website")
            }
            for n in names
            if n
        )
        if home_candidate(a, url, names, True) or owner_label:
            vals.append(url)
    return list(dict.fromkeys(vals))[:4]


def relocate(reply):
    if not reply or not reply.ok:
        return None
    doc = tree(reply.body)
    if doc is None or len(text(doc)) > 750 or not MOVED.search(text(doc)):
        return None
    links = {}
    for a in doc.xpath("//a[@href]"):
        url = person_url(weburl(reply.url, a.get("href")))
        if not url or canonical(url) == canonical(reply.url):
            continue
        if urlsplit(url).hostname == urlsplit(reply.url).hostname and not MOVED.search(
            text(a.getparent())
        ):
            continue
        label = text(a)
        if urlsplit(url).hostname.removeprefix(
            "www."
        ) in label.casefold() or re.fullmatch(
            r"here|new (?:home ?page|website)", label, re.I
        ):
            links[canonical(url)] = url
    return next(iter(links.values())) if len(links) == 1 else None


def fix(p, school, client):
    counts = Counter()
    rf = p["refresh"]
    app = p.get("current_appointment") or {}
    role = p.get("role_group")
    if role == "professorial_or_core" and (
        re.search(
            r"/(?:affiliated?|adjunct|courtesy|secondary)[-/](?:faculty|appointments?)",
            app.get("source", ""),
            re.I,
        )
        and not any(
            re.search(r"\bcore faculty\b", s, re.I)
            for s in p.get("roster_categories", [])
        )
    ):
        p["role_group"] = "affiliate_or_adjunct"
        rf["role_check"] = dict(
            reason="affiliated_directory", source=app["source"], prior=role
        )
        counts["affiliate_role"] += 1
    primary, home = p.get("official_profile"), p.get("personal_homepage")

    def read(u):
        if not u:
            return
        url = weburl(u)
        return client.cached_ok(url) if url else None

    a, b = read(primary), read(home)
    if (
        primary
        and not own_domain(primary, school)
        and a
        and (
            not home
            or canonical(primary) == canonical(home)
            or (b and canonical(a.url) == canonical(b.url))
        )
        and any(
            v.get("identity_confirmed") and v.get("result") == "read"
            for u, v in rf.get("source_attempts", {}).items()
            if canonical(u) == canonical(primary)
        )
    ):
        # Some university directories link directly to a personal domain.
        # Retain the original directory evidence without counting a second
        # campus-hosted profile.
        rf["directory_external_target"] = primary
        p["official_profile"] = None
        p["personal_homepage"] = a.url
        counts["directory_external_target"] += 1
        return counts
    base = canonical(a.url if a else primary)
    dup = bool(
        primary
        and home
        and (
            base == canonical(b.url if b else home)
            or (a and b and len(a.body) > 200 and a.body == b.body)
        )
    )
    relocated = relocate(b)
    # A departmental profile often points to another school directory which
    # then links the actual personal site. Follow a single named hop.
    campus_card = bool(
        b
        and own_domain(b.url, school)
        and re.search(
            r"/(?:profiles?|people|faculty|directory|person|staff|users?)(?:/|$)",
            urlsplit(b.url).path,
            re.I,
        )
    )
    if home and not dup and not relocated and not campus_card:
        return counts
    if not primary and not relocated:
        return counts
    candidates = [relocated] if relocated else []
    if campus_card:
        candidates.extend(linked_urls(b, p))
    if a and own_domain(a.url, school):
        candidates.extend(linked_urls(a, p))
    if dup or campus_card:
        candidates.extend(
            u
            for u, x in rf["source_attempts"].items()
            if x.get("linked_from") and x.get("identity_confirmed")
        )
    for u in list(dict.fromkeys(candidates))[:3]:
        if (
            not u
            or canonical(u) == base
            or canonical(u) == canonical(home)
            or (b and canonical(u) == canonical(b.url))
        ):
            continue
        attempt = rf["source_attempts"].get(u, {})
        if attempt and attempt.get("status") not in (200, 304):
            continue
        if u.startswith("http:") and u == relocated:
            u = "https:" + u[5:]
        response = client.get(u)
        if (
            not response.ok
            or canonical(response.url) == base
            or (b is not None and canonical(response.url) == canonical(b.url))
            or not response.body.lstrip().startswith(b"<")
        ):
            continue
        inspected = inspect_page(
            response.body, response.url, names_for(p), school, institutional_link=True
        )
        confirmed = inspected.identity_confirmed
        if (
            not confirmed
            and campus_card
            and inspected.named
            and inspected.current
            and own_domain(response.url, school)
        ):
            # Some personal sites start with the name as the first h2
            # (no title or h1), then a first-person or named appointment.
            doc = tree(response.body)
            if doc is not None and not doc.xpath("//h1|//title[normalize-space()]"):
                headings = doc.xpath("//h2")
                confirmed = bool(
                    headings
                    and any(
                        key(text(headings[0])) == key(name)
                        for name in names_for(p)
                        if name
                    )
                )
        if not confirmed or inspected.end:
            continue
        p["personal_homepage"] = response.url
        rf["source_attempts"][u] = dict(
            status=response.status,
            result="read",
            identity_confirmed=True,
            linked_from=b.url if relocated and b else a.url if a else primary,
        )
        for dest in [
            rf["named_profile_pages"],
            rf["named_pages_read"],
            p["person_pages_read"],
        ]:
            if response.url not in dest:
                dest.append(response.url)
        for st in inspected.statements:
            if all(key(st) != key(v["quote"]) for v in p["research_statements"]):
                p["research_statements"].append(
                    dict(quote=st, source=response.url, method="profile_text")
                )
        reason = "moved" if relocated else "distinct_homepage"
        rf["homepage_check"] = dict(prior=home, reason=reason, target=response.url)
        counts[reason] += 1
        return counts
    if dup or relocated:
        p["personal_homepage"] = None
        tag = "duplicate_campus_url" if dup else "move_unconfirmed"
        rf["homepage_check"] = dict(
            prior=home, reason=tag, landing_page=b.url if b else None
        )
        counts[tag] += 1
    return counts


def apply(people, schools, client, workers):
    stats = Counter()
    with ThreadPoolExecutor(min(workers, 16)) as pool:
        for v in pool.map(
            lambda p: fix(p, schools[p["school_key"]], client),
            [p for g in people.values() for p in g.values()],
        ):
            stats.update(v)
    return dict(stats)
