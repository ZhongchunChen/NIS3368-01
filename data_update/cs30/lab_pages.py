"""Bounded exploration of lab sites linked from school profiles.

A directory link and a lab landing page identify an entrance, not the PI of all
papers on that site. Attribute an article only with an explicit named byline.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from . import ee_labs, first_party, paper_recovery
from .alumni import person_url, text, tree, within_site
from .evidence import names_for, normname, own_domain
from .link_review import canonical
from .net import clean, weburl
from .profile_fields import named_person
from .publications import norm_title

AREA = re.compile(
    r"\b(?:lab(?:oratory|s)?|(?:research|systems?|design|device|circuits?|materials?|nano\w*|photonics) group|group website|lab page)\b|[a-z]lab\b",
    re.IGNORECASE,
)
SKIP = re.compile(
    r"\b(?:seminars?|awards?|alumni news|congratulations|national laboratory|joining|wins?|news|former|past|receives?|postdoc|grant|facilities|directory|courses?|library)\b|20\d{2}",
    re.IGNORECASE,
)
SECTIONS = {
    "pi": r"(?:meet (?:our |the )?)?(?:pi|principal investigator|faculty|director|about (?:the )?pi|professor|group leader|lab director)",
    "publications": r"(?:(?:all|our|selected|recent|peer.reviewed|journal|research|group|lab|refereed|conference|technical|list of)\s+){0,3}(?:publications?|papers|articles|bibliography|pubs)(?:\s+(?:list|by year|and patents|and talks|archive))?",
    "people": r"(?:our |meet (?:the |our )?|current |lab |group |research )?(?:members|researchers|students|team|people|group members|lab members|group|personnel)",
    "research": r"(?:our |ongoing |current |featured |major )?(?:research|projects|research (?:themes|interests|areas|focus|projects|directions|overview))",
    "join": r"(?:join(?:ing)? (?:us|(?:our |the )?(?:group|team|lab))|join|recruitment|opportunities|positions|openings|open positions|prospective (?:graduate )?students|hiring|apply)",
}


def section(label):
    t = clean(label).strip(" →»▸+.").lower()
    if 1 < len(t) <= 63:
        return next((k for k, v in SECTIONS.items() if re.fullmatch(v, t)), None)


def follow(doc, base, p):
    """Keep targets inside the original lab. Avoid site-wide people searches."""
    dest = defaultdict(dict)
    owner = first_party.owner_pattern(p)
    for a in doc.xpath("//a[@href]"):
        u = person_url(weburl(base, a.get("href")))
        if not u or canonical(u) == canonical(base) or not within_site(base, u):
            continue
        if re.search(
            r"logout|login|action=|[.](?:bib|txt|doc|zip|xml|csv|png|gif|css|js)$",
            u,
            re.IGNORECASE,
        ):
            continue
        t = text(a) or a.get("aria-label", "") or a.get("title", "")
        kind = section(t)
        if owner and len(t) < 60 and owner.fullmatch(clean(t)):
            kind = "pi"
        if not kind and not t:
            kind = section(
                re.sub(
                    r"[.](?:html?|php)$", "", urlsplit(u).path.strip("/").split("/")[-1]
                )
            )
        if kind:
            dest[kind][u] = t
    return [
        (k, u)
        for k in SECTIONS
        for u in list(dest[k])[: 2 if k == "publications" else 1]
    ][:6]


def extra(p, school, client):
    vals = {}
    for u in dict.fromkeys(
        [
            p.get("official_profile"),
            p.get("personal_homepage"),
            *p.get("person_pages_read", []),
        ]
    ):
        r = client.cached_ok(u) if u else None
        if not r:
            continue
        doc = tree(r.body, keep_navigation=True)
        if doc is None or not ee_labs.identify(doc, p):
            continue
        for a in doc.xpath("//a[@href]"):
            link = person_url(weburl(r.url, a.get("href")))
            if not link or canonical(link) == canonical(r.url):
                continue
            label = text(a) or a.get("title", "") or a.get("aria-label", "")
            if len(label) > 115 or SKIP.search(label) or ee_labs.GENERIC.search(label):
                continue
            if not (
                AREA.search(label)
                or re.fullmatch(
                    r"(?:personal |research |lab |faculty |group |professional )?(?:web ?site|web ?page|home ?page|research site|homepage|website link|external site)",
                    label,
                    re.IGNORECASE,
                )
                or re.search(
                    r"lab[s]?\.(?:edu|org|com|net|github\.io)|lab\.[a-z.]+\.edu",
                    link,
                    re.IGNORECASE,
                )
            ):
                continue
            if re.search(
                r"orcid\.org|doi\.org|github\.com|youtube\.com|linkedin\.com|scholar\.google|/news|/courses?|/events|/awards|/labs/?$|/research/(?:labs|groups)|/faculty/?$|logout|action=|[.](?:docx?|xlsx?|pptx?|pdf|zip|png|jpg)$",
                link,
                re.IGNORECASE,
            ):
                continue
            vals[link] = (link, r.url, label)
    return list(vals.values())[:3]


def prepare(people, schools, client, workers):
    records = [p for g in people.values() for p in g.values()]

    def gather(p):
        school = schools[p["school_key"]]
        vals = ee_labs.leads(p, school, client) + extra(p, school, client)
        return list({v[0]: v for v in vals}.values())[:4]

    with ThreadPoolExecutor(min(workers, 12)) as pool:
        pending = list(zip(records, pool.map(gather, records)))
    seen = Counter(u for p, links in pending for u, _, _ in links)

    def check(pair):
        p, links = pair
        links = [e for e in links if seen[e[0]] <= 3]
        ee_labs.check(p, links, client)
        for u, source, label in links:
            r = client.cached_ok(u)
            if not r:
                continue
            doc = tree(r.body)
            if doc is None:
                continue
            title = clean(" ".join(text(x) for x in doc.xpath("//title|//h1")[:2]))[
                :160
            ]
            if not title or ee_labs.BAD.search(title):
                continue
            if (
                not p.get("personal_homepage")
                and named_person(doc, names_for(p))
                and canonical(r.url) != canonical(p.get("official_profile"))
                and not re.search(
                    r"/(?:directory|people|faculty|profiles?)/", urlsplit(r.url).path
                )
                and not AREA.search(title)
            ):
                p["personal_homepage"] = r.url
                p["refresh"]["source_attempts"][u] = {
                    "identity_confirmed": True,
                    "result": "read",
                    "status": r.status,
                    "linked_from": source,
                }
                if r.url not in p["person_pages_read"]:
                    p["person_pages_read"].append(r.url)
            if (
                not AREA.search(label)
                or not own_domain(source, schools[p["school_key"]])
                or SKIP.search(title)
            ):
                continue
            if not any(
                section(text(a)) in ("people", "pi", "publications")
                for a in doc.xpath("//a[@href]")
            ):
                continue
            if not (
                named_person(doc, names_for(p))
                or AREA.search(title)
                or normname(p["name"]) in normname(text(doc)[:3000])
            ):
                continue
            if any(
                canonical(lab["url"]) == canonical(r.url)
                for lab in p.get("laboratory_links", [])
            ):
                continue
            p.setdefault("laboratory_links", []).append(
                {"url": r.url, "source": source, "label": label, "title": title}
            )
        for lab in p.get("laboratory_links", []):
            lab["entry"] = next(
                (
                    u
                    for u, _, _ in links
                    if (r := client.cached_ok(u))
                    and canonical(r.url) == canonical(lab["url"])
                ),
                lab["url"],
            )

    with ThreadPoolExecutor(min(workers, 20)) as pool:
        for i, _ in enumerate(pool.map(check, pending), 1):
            if i % 500 == 0:
                print("Lab links", i, flush=True)
    return {
        "checked": len(records),
        "urls": len(seen),
        "with_lab": sum(bool(p.get("laboratory_links")) for p in records),
    }


def explore(p, client, day):
    log = Counter()
    seen = set()
    works = []
    pattern = first_party.owner_pattern(p)
    for lab in p.get("laboratory_links", []):
        base = lab["url"]
        r = client.cached_ok(lab.get("entry", base))
        if not r:
            continue
        doc = tree(r.body, keep_navigation=True)
        if doc is None:
            continue
        pages = [("home", r)]
        visited = {canonical(base)}
        links = follow(doc, base, p)
        for kind, url in links:
            if canonical(url) in visited:
                continue
            visited.add(canonical(url))
            v = client.get(url)
            if not v.ok or not within_site(base, v.url):
                log["unavailable"] += 1
                continue
            sub = tree(v.body, keep_navigation=True)
            if sub is None or ee_labs.BAD.search(
                " ".join(text(x) for x in sub.xpath("//title|//h1")[:2])
            ):
                continue
            pages.append((kind, v))
            if kind == "people" and pattern:
                target = next(
                    (
                        person_url(weburl(v.url, a.get("href")))
                        for a in sub.xpath("//a[@href]")
                        if pattern.fullmatch(text(a))
                    ),
                    None,
                )
                if target and within_site(base, target) and len(links) < 7:
                    links.append(("pi", target))
        lab["pages"] = []
        identity = None
        for kind, reply in pages:
            sub = tree(reply.body)
            if sub is None:
                continue
            info = {"section": kind, "url": reply.url}
            log[kind] += 1
            if kind in ("home", "people", "pi"):
                strong = named_person(sub, names_for(p))
                for x in sub.xpath("//h1|//h2|//h3|//h4|//strong|//p|//a|//li"):
                    quote = text(x)
                    if (
                        not pattern
                        or not 4 <= len(quote) <= 380
                        or not pattern.search(quote)
                    ):
                        continue
                    if re.search(
                        "alumn|former|past|undergrad|postdoc|advisors?|collaborator|visiting|co-author",
                        quote,
                        re.IGNORECASE,
                    ):
                        continue
                    if strong or re.search(
                        r"\b(?:principal investigator|lab director|group leader|prof(?:essor)?\.?|pi|led by|faculty)\b",
                        quote,
                        re.IGNORECASE,
                    ):
                        identity = {
                            "source": reply.url,
                            "quote": quote,
                            "section": kind,
                        }
                        break
                if kind == "pi" and strong and not identity:
                    identity = {
                        "source": reply.url,
                        "quote": text(sub.find("head/title"))[:150],
                        "section": kind,
                    }
            if kind == "research":
                info["headings"] = list(
                    dict.fromkeys(
                        text(x)
                        for x in sub.xpath("//h2|//h3|//h4")
                        if 8 <= len(text(x)) <= 135
                    )
                )[:10]
            if kind == "join":
                lines = [
                    text(x)
                    for x in sub.xpath("//p|//li")
                    if 36 < len(text(x)) < 530
                    and re.search(
                        r"Ph\.?D|graduate students|recruit|openings|positions",
                        text(x),
                        re.IGNORECASE,
                    )
                ]
                info["guidance"] = lines[:3]
            if kind in ("publications", "home"):
                for doi, meta in paper_recovery.references(
                    sub, reply.url, p, "works" if kind == "publications" else "main"
                ):
                    bag = p["refresh"].setdefault("lab_doi_links", {})
                    if len(bag) < 80 and (meta["byline"] or doi not in bag):
                        bag[doi] = meta
                entries = [
                    *first_party.home_works(p, sub, reply.url, int(day[:4])),
                    *paper_recovery.marked_bibliography(
                        p, sub, reply.url, day, standalone=kind == "publications"
                    ),
                    *paper_recovery.author_year_list(p, sub, reply.url, day),
                ]
                for w in entries:
                    key = (norm_title(w["title"]), w["year"])
                    if (
                        key in seen
                        or not pattern
                        or not pattern.search(
                            w["proof"].get("author") or w["proof"].get("excerpt") or ""
                        )
                    ):
                        continue
                    seen.add(key)
                    w["proof"]["site"] = "laboratory"
                    works.append(w)
            lab["pages"].append(info)
        lab["investigator"] = identity
        log["identified"] += int(bool(identity))
    return works, log


def crawl(people, client, day, workers):
    records = [
        p for g in people.values() for p in g.values() if p.get("laboratory_links")
    ]
    works = {}
    stats = Counter()
    with ThreadPoolExecutor(min(workers, 20)) as pool:
        for i, (p, (w, c)) in enumerate(
            zip(records, pool.map(lambda p: explore(p, client, day), records)), 1
        ):
            stats.update(c)
            if w:
                works[p["id"]] = w
            if i % 150 == 0:
                print("Lab pages", i, dict(stats), flush=True)
    return works, dict(
        stats,
        linked_people=len(records),
        profiles_with_papers=len(works),
        articles=sum(map(len, works.values())),
    )


def refine_sites(pp, schools, client, day, workers, ids):
    """Resolve secondary campus directories. Some named groups use only acronyms as titles."""
    from .link_review import linked_urls

    records = [p for g in pp.values() for i, p in g.items() if i in ids]
    stats = Counter()
    works = {}
    visited = []

    def probe(p):
        loc = Counter()
        home = p.get("personal_homepage")
        school = schools[p["school_key"]]
        if (
            home
            and own_domain(home, school)
            and re.search(
                r"/(?:directory|people|person|academics|faculty|profiles?)/",
                urlsplit(home).path,
                re.IGNORECASE,
            )
        ):
            p["secondary_official_profile"] = home
            p["personal_homepage"] = None
            loc["campus_directory"] += 1
        linked = []
        for src in [
            p.get("secondary_official_profile"),
            p["official_profile"],
            p.get("personal_homepage"),
        ]:
            if not src:
                continue
            r = client.cached_ok(src)
            if not r:
                continue
            for u in linked_urls(r, p)[:3]:
                if canonical(u) == canonical(src):
                    continue
                if not client.cached_ok(u) and not p.get("secondary_official_profile"):
                    continue
                linked.append((u, r.url, "website"))
        if not p.get("laboratory_links"):
            linked += ee_labs.leads(p, school, client) + extra(p, school, client)
        seen = set()
        for u, src, label in linked:
            if u in seen:
                continue
            seen.add(u)
            r = client.cached_ok(u)
            if not r and p.get("secondary_official_profile"):
                r = client.get(u)
            if not r or not r.ok:
                continue
            doc = tree(r.body, keep_navigation=True)
            if doc is None:
                continue
            head = clean(" ".join(text(e) for e in doc.xpath("//title|//h1")[:2]))[:140]
            if not head or ee_labs.BAD.search(head):
                continue
            path = urlsplit(r.url).path
            campus = own_domain(r.url, school) and re.search(
                r"/(?:directory|people|person|academics|faculty|profiles?)/",
                path,
                re.IGNORECASE,
            )
            mine = named_person(doc, names_for(p))
            if (
                not p.get("personal_homepage")
                and mine
                and not campus
                and canonical(p["official_profile"]) != canonical(r.url)
                and not AREA.search(head)
            ):
                p["personal_homepage"] = r.url
                p["refresh"]["homepage_check"] = {
                    "reason": "secondary_named_hop",
                    "linked_from": src,
                    "target": r.url,
                }
                loc["personal"] += 1
            if p.get("laboratory_links") or campus or SKIP.search(head):
                continue
            links = follow(doc, r.url, p)
            types = {k for k, _ in links}
            if not types.intersection({"people", "pi"}) or not types.intersection(
                {"publications", "research"}
            ):
                continue
            if re.search(
                r"\bdepartment\b|university homepage|school of engineering",
                head,
                re.IGNORECASE,
            ):
                continue
            group = {
                "url": r.url,
                "entry": u,
                "label": label,
                "source": src,
                "title": head,
                "method": "people_and_research_navigation",
            }
            p["laboratory_links"] = [group]
            w, _measure = explore(p, client, day)
            if not group.get("investigator") and not (
                mine and any(q["section"] == "people" for q in group["pages"])
            ):
                p.pop("laboratory_links", None)
                continue
            loc["extra_group"] += 1
            return loc, w
        return loc, []

    with ThreadPoolExecutor(min(workers, 16)) as pool:
        for p, (log, w) in zip(records, pool.map(probe, records)):
            stats.update(log)
            if w:
                works[p["id"]] = w
            if log:
                visited.append(p["id"])
    return works, dict(stats, updated=visited)


def filter_history(pp, client):
    """A hyperlink in a degree or employment history does not describe a current lab."""
    held = []
    for g in pp.values():
        for i, p in g.items():
            keep = []
            for lab in p.get("laboratory_links", []):
                stale = bool(
                    re.search(
                        r"\b(?:no longer|not longer|archived site|ceased operations|closed since|old site)\b",
                        lab["title"],
                        re.IGNORECASE,
                    )
                )
                reply = client.cached_ok(lab["source"])
                doc = tree(reply.body, keep_navigation=True) if reply else None
                if doc is not None:
                    for anchor in doc.xpath("//a[@href]"):
                        if canonical(
                            weburl(reply.url, anchor.get("href"))
                        ) != canonical(lab.get("entry", lab["url"])):
                            continue
                        line = text(anchor.getparent())
                        if len(line) > 900 or not text(anchor):
                            continue
                        lead = line.partition(text(anchor))[0][-210:]
                        if re.search(
                            r"\b(?:defended my|I worked with|I worked in|my Ph\.?D\.? (?:thesis|advisor)|from (?:19|20)\d{2} to (?:19|20)\d{2}|previously worked|was a postdoc|during my doctoral|during my PhD)\b",
                            lead,
                            re.IGNORECASE,
                        ):
                            stale = True
                if stale:
                    held.append(
                        {
                            "id": i,
                            "name": p["name"],
                            "source": lab["source"],
                            "url": lab["url"],
                            "reason": "prior_or_inactive_lab",
                        }
                    )
                else:
                    keep.append(lab)
            if p.get("laboratory_links"):
                p["laboratory_links"] = keep
    return held
