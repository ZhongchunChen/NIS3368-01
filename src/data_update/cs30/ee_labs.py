"""Retain named lab links separately from a person's own website."""

from __future__ import annotations

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from .alumni import person_url, text, tree
from .evidence import names_for, normname, own_domain
from .link_review import canonical
from .net import weburl
from .profile_fields import named_person, same_name

LAB = re.compile(
    r"\b(?:lab(?:s|oratory|orartory)?|(?:research |systems |design |circuits )?group)\b|[a-z]Lab\b",
    re.IGNORECASE,
)
GENERIC = re.compile(
    r"^(?:research (?:centers|groups)|technical interest|people|labs? and|centers and|student|staff|alumni|campus|support|national |find a )|directory|^all |labs? &|labs and|laboratories|\bworkshops?\b|accessibility|\.pdf\b",
    re.IGNORECASE,
)
BAD = re.compile(
    r"for sale|parked domain|page not found|^404|access denied|just a moment|^sign in|captcha|welcome to nginx|forbidden",
    re.IGNORECASE,
)


def identify(doc, p):
    return named_person(doc, names_for(p)) or any(
        same_name(n, text(h))
        for h in doc.xpath("//h3[contains(@class,'faculty_profile_name')]|//main/h2")
        for n in names_for(p)
    )


def leads(p, school, client):
    profile = p.get("official_profile")
    response = client.cached_ok(profile) if profile else None
    roster = (p.get("roster_sources") or [None])[0]
    if not response:
        return []
    doc = tree(response.body)
    if doc is None:
        return []
    if not own_domain(response.url, school) or not identify(doc, p):
        return [(profile, roster, "directory")] if roster else []
    p["named_school_page"] = response.url
    found = {}
    for a in doc.xpath("//a[@href]"):
        label = text(a).strip()
        if (
            not label
            or len(label) > 115
            or GENERIC.search(label)
            or re.search(
                r"\b(?:19|20)\d{2}\b|\b(?:news|recent|paper|collaborators?|internship|publications?|receives?|wins?|awards?)\b",
                label,
                re.IGNORECASE,
            )
        ):
            continue
        if not (
            LAB.search(label)
            or re.fullmatch(
                r"(?:(?:personal|research|faculty|group|lab) )?(?:website|homepage|web page)|https?://\S+",
                label,
                re.IGNORECASE,
            )
        ):
            continue
        u = person_url(weburl(response.url, a.get("href")))
        if (
            not u
            or canonical(u) == canonical(profile)
            or re.search(
                r"(?:orcid\.org|doi\.org|linkedin\.com|github\.com|arxiv\.org|researchgate\.net|dblp\.org|semanticscholar\.org|wikipedia\.org|ieee\.org|acm\.org|youtube\.com|\.pdf)",
                u,
                re.IGNORECASE,
            )
        ):
            continue
        if re.search(
            r"/(?:research/(?:labs|groups)|news(?:-and-media)?|events|alumni|publications|courses|login|logout|calendar|jobs|contact)(?:/|$)|[?&](?:action|delete)=",
            u,
            re.IGNORECASE,
        ):
            continue
        found[u] = (u, response.url, label)
    return list(found.values())[:3]


def check(p, entries, client):
    personal = p.get("personal_homepage")
    labs = []
    for u, source, label in entries:
        r = client.get(u)
        if not r.ok:
            continue
        doc = tree(r.body)
        if doc is None:
            continue
        headings = [
            text(h)
            for h in doc.xpath("//title|//h1|//h2")[:5]
            if 1 < len(text(h)) < 160
        ]
        head = " ".join(headings[:3])
        if not head or BAD.search(head):
            continue
        title = next(
            (h for h in headings[:3] if LAB.search(h) and not GENERIC.search(h)), None
        )
        if not title:
            continue
        if len(title) > 130 or re.search(
            r"interest groups|student group|mailing list|facilit(?:y|ies)|^work with",
            title,
            re.IGNORECASE,
        ):
            continue
        if any(canonical(o["url"]) == canonical(r.url) for o in labs):
            continue
        lab = {"url": r.url, "label": label, "source": source, "title": title}
        family = normname(p["name"].split()[-1])
        if len(family) >= 4 and any(family in normname(h) for h in headings[:2]):
            lab["named_headings"] = [
                h for h in headings[:3] if LAB.search(h) and not GENERIC.search(h)
            ]
        labs.append(lab)
        if (
            personal
            and canonical(personal) == canonical(r.url)
            and not named_person(doc, names_for(p))
        ):
            p["personal_homepage"] = None
    if labs:
        p["laboratory_links"] = labs


def collect(people, schools, client, workers, decisions):
    records = [
        p
        for g in people.values()
        for i, p in g.items()
        if decisions[i]["tier"] != "outside"
    ]
    todo = [(p, leads(p, schools[p["school_key"]], client)) for p in records]
    # A link reproduced across unrelated faculty often belongs to a department's navigation.
    seen = Counter(u for _, links in todo for u, _, _ in links)

    def visit(pair):
        p, links = pair
        check(p, [t for t in links if seen[t[0]] <= 3], client)

    with ThreadPoolExecutor(min(16, workers)) as pool:
        list(pool.map(visit, todo))
    return {
        "named": sum(bool(p.get("named_school_page")) for p in records),
        "laboratory": sum(bool(p.get("laboratory_links")) for p in records),
        "urls": len(seen),
    }
