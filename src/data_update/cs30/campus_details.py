"""Additional public university cards and faculty-controlled ORCID records."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from .alumni import person_url
from .citation_sources import name_matches, orcid
from .evidence import inactive, level, normname
from .net import clean, soup, thumb, txt, weburl
from .profile_fields import same_name

ANN_ARBOR = "https://www.si.umich.edu/people/directory"
ROBOTICS = "https://robotics.umich.edu/people/faculty/"
COLUMBIA = "https://bulletin.columbia.edu/columbia-engineering/academic-departments-programs/computer-science/"
TARGET = {"michigan", "columbia", "cmu"}


def register_url(code):
    return "https://pub.orcid.org/v3.0/" + code + "/record"


def registry_record(reply, code, p):
    if not reply.ok or not orcid(code):
        return None
    try:
        obj = json.loads(reply.body)
        if orcid(obj["orcid-identifier"]["path"]) != code:
            return None
        person = obj["person"]
        names = person.get("name") or {}

        def val(k):
            return clean((names.get(k) or {}).get("value"))

        full = clean(val("given-names") + " " + val("family-name"))
        if not name_matches(p, [full, val("credit-name")]):
            return None
        return obj
    except (ValueError, TypeError, AttributeError, KeyError):
        return None


def campus_pages(client, rosters, pages):
    """Enroll only explicit CS professors. Cross-school cards can enrich existing records."""
    from .cards import row

    col = client.get(COLUMBIA, retry=True)
    mark = dict(
        url=COLUMBIA,
        parser="engineering_bulletin",
        entries=0,
        status=col.status,
        supplemental=True,
    )
    pages["columbia"].append(mark)
    if col.ok:
        doc = soup(col.body)
        for h in doc.select("#facultytextcontainer h2"):
            title = txt(h)
            if title not in (
                "Professors",
                "Associate Professors",
                "Assistant Professors",
                "Teaching Professor",
            ):
                continue
            for el in h.next_siblings:
                if getattr(el, "name", None) == "h2":
                    break
                fragments = (
                    list(el.stripped_strings)
                    if hasattr(el, "stripped_strings")
                    else [str(el)]
                )
                for fragment in fragments:
                    name = clean(fragment)
                    if not 2 <= len(name.split()) <= 6 or re.search(r"[0-9;/@]", name):
                        continue
                    if any(same_name(r["name"], name) for r in rosters["columbia"]):
                        continue
                    card = row(
                        name,
                        None,
                        title.removesuffix("s"),
                        [],
                        None,
                        COLUMBIA,
                        "Computer Science",
                    )
                    if card:
                        rosters["columbia"].append(card)
                        mark["entries"] += 1
    else:
        mark["error"] = col.error
    supplementary = []
    for root in [ANN_ARBOR, ROBOTICS]:
        target = root
        seen = set()
        while target and target not in seen and len(seen) < 55:
            response = client.get(target, retry=True)
            mark = dict(
                url=target,
                parser="umich_additional_cards",
                entries=0,
                status=response.status,
                supplemental=True,
            )
            pages["michigan"].append(mark)
            if not response.ok:
                mark["error"] = response.error
                break
            if (
                response.url in seen
                or urlsplit(response.url).hostname != urlsplit(root).hostname
            ):
                mark["warning"] = "duplicate_or_off_site_page"
                break
            seen.update([target, response.url])
            doc = soup(response.body)
            selector = (
                "a[href*='/people/faculty/']:has(h2):has(img)"
                if root == ROBOTICS
                else ".research-person-profile"
            )
            for box in doc.select(selector):
                name = txt(box.select_one("h2"))
                a = box if root == ROBOTICS else box.select_one("h2 a[href]")
                if not name or not a:
                    continue
                desc = txt(box).replace("Send Email", "").split(name, 1)[-1].strip()
                if not level(desc) or inactive(desc):
                    continue
                profile = weburl(response.url, a.get("href"))
                card = row(
                    name,
                    profile,
                    desc,
                    [],
                    thumb(box, response.url),
                    response.url,
                    "Engineering",
                )
                if not card:
                    continue
                supplementary.append(card)
                mark["entries"] += 1
            link = doc.select_one("a[rel=next][href]")
            target = weburl(response.url, link["href"]) if link else None
            if not target or not target.startswith(root + "?"):
                break
    for card in supplementary:
        matches = [r for r in rosters["michigan"] if same_name(r["name"], card["name"])]
        if matches and len({normname(r["name"]) for r in matches}) == 1:
            matches[0].setdefault("additional_cards", []).append(card)
        elif not matches and re.search(
            r"professor of (?:electrical engineering and )?computer science",
            card["title"],
            re.I,
        ):
            rosters["michigan"].append(card)


def register_details(client, rosters, refs, workers):
    keys = defaultdict(set)
    for k in TARGET:
        for r in refs.get(k, []):
            if oc := orcid(r.get("orcid")):
                keys[k, normname(r["name"])].add(oc)
    jobs = {}
    for k in TARGET:
        for card in rosters.get(k, []):
            found = keys[k, normname(card["name"])].copy()
            if value := orcid(card.get("orcid")):
                found.add(value)
            if len(found) == 1:
                code = next(iter(found))
                jobs.setdefault((k, code), card)

    def lookup(job):
        (k, code), card = job
        url = register_url(code)
        record = registry_record(client.get(url), code, card)
        if not record:
            return False
        card["orcid"] = code
        person = record["person"]
        fields = [
            clean(v.get("content"))
            for v in (person.get("keywords") or {}).get("keyword", [])
            if v.get("visibility") == "public"
        ]
        websites = []
        for link in (person.get("researcher-urls") or {}).get("researcher-url", []):
            if link.get("visibility") != "public":
                continue
            addr = person_url((link.get("url") or {}).get("value"))
            if addr and not re.search(
                r"orcid\.org|semanticscholar|scholar\.google|dblp\.org|researchgate|scopus|wikipedia|publons|facebook|bsky\.app|x\.com",
                addr,
                re.I,
            ):
                websites.append(addr)
        card["orcid_fields"] = dict(
            source=url,
            code=code,
            keywords=[v for v in fields if 2 < len(v) < 100][:10],
            sites=list(dict.fromkeys(websites))[:2],
        )
        return True

    with ThreadPoolExecutor(min(5, workers)) as pool:
        ok = sum(pool.map(lookup, jobs.items()))
    return {"author_records": len(jobs), "verified": ok}


CMU_SITEMAP = "https://www.cmu.edu/news/sitemap.xml"
CMU_PUBLIC = [
    "https://www.cmu.edu/" + x
    for x in (
        "metro21/people/faculty-experts.html",
        "dietrich/philosophy/people/",
        "dietrich/psychology/directory/",
        "dietrich/statistics-datascience/people/",
        "ideas-social-cybersecurity/people/",
        "iii/people/",
    )
]


def cmu_details(client, rosters, pages):
    from .evidence import norm
    from .net import image_url

    cards = rosters.get("cmu", [])
    if not cards:
        return

    def attach(name, profile, source, pic, topics=()):
        if not name or len(name.split()) < 2:
            return False
        found = [r for r in cards if name_matches(r, [name])]
        if len({normname(r["name"]) for r in found}) != 1:
            return False
        card = found[0]
        if not (profile or pic or topics):
            return False
        extra = dict(
            name=name,
            profile=profile,
            roster=source,
            portrait=pic,
            topics=list(topics),
            title=card.get("title"),
            section="Supplementary university record",
        )
        card.setdefault("additional_cards", []).append(extra)
        if profile and not card.get("profile"):
            card["profile"] = profile
        return True

    def mark(res, added):
        row = dict(
            url=res.url,
            parser="cmu_additional_cards",
            entries=added,
            status=res.status,
            supplemental=True,
        )
        if not res.ok:
            row["error"] = res.error
        pages["cmu"].append(row)

    for url in CMU_PUBLIC:
        res = client.get(url)
        count = 0
        if res.ok and urlsplit(res.url).hostname == "www.cmu.edu":
            for box in soup(res.body).select(".grid > div:has(img)"):
                if len(box.select("img")) != 1:
                    continue
                title = next((h for h in box.select("h2") if txt(h)), None)
                if not title:
                    continue
                name = re.sub(r"^(?:Dr\.|Prof\.)\s*", "", txt(title))
                a = title.select_one("a[href]")
                profile = weburl(res.url, a.get("href")) if a else None
                if not (urlsplit(profile or "").hostname or "").endswith(".cmu.edu"):
                    profile = None
                count += attach(name, profile, res.url, thumb(box, res.url))
        mark(res, count)
    index = client.get(CMU_SITEMAP)
    hits = 0
    if index.ok:
        urls = set(
            re.findall(
                r"<loc>(https://www\.cmu\.edu/news/experts/[\w.-]+)</loc>",
                index.body.decode("utf8", "ignore"),
            )
        )
        # Use the URL only for discovery. Verify the returned expert name anew.
        tokens = [
            (norm(r["name"].split()[0]), norm(r["name"].split()[-1]))
            for r in cards
            if len(r["name"].split()) >= 2
        ]
        for url in sorted(urls):
            slug = norm(url.split("/")[-1])
            if not any(slug.startswith(f) and slug.endswith(l) for f, l in tokens):
                continue
            res = client.get(url)
            if not res.ok or res.url.rstrip("/") != url:
                continue
            doc = soup(res.body)
            name = txt(doc.select_one("h1"))
            if not name:
                continue
            img = next(
                (
                    el
                    for el in doc.select("img[alt]")
                    if normname(name) in normname(el["alt"])
                ),
                None,
            )
            topics = next(
                (
                    txt(el).split(":", 1)[1]
                    for el in doc.select("strong")
                    if txt(el).startswith("Topics:")
                ),
                "",
            )
            hits += attach(
                name,
                url,
                url,
                image_url(img, url) if img is not None else None,
                [clean(t) for t in topics.split(",") if 2 < len(clean(t)) < 110],
            )
    mark(index, hits)
