"""Collect EE/ECE directories independently of the CS roster and ranking."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from .cards import row
from .evidence import level, normname, own_domain
from .net import Client, clean, soup, thumb, txt, weburl
from .profile_fields import same_name


def _fetch(client, url):
    return client.get(url, retry=True) if isinstance(client, Client) else client.get(url)


def display_name(text):
    return clean(
        re.sub(
            r"(?i)\s*(?:\(area chair\)|\s+– joining the .*$|,?\s+Ph\.?D\.?$)", "", text
        )
    ).strip(" ,")


def profile_title(k, r, name, selector, school):
    """For directories without ranks, require a name and a rank on the official profile."""
    if not r or not r.ok or not own_domain(r.url, school):
        return ""
    s = soup(r.body)
    header = txt(s.select_one("main h1, h1.page-title, #main-content h1"))
    if k == "berkeley":
        header = txt(s.select_one("main h2"))
    if k == "ucla":
        if h := s.select_one("h1.seas-people-profile-name"):
            base = clean(re.sub(r"\([^()]*\)", "", txt(h)))
            if same_name(name, base):
                return txt(s.select_one(".seas-people-profile-title"))
        node = s.select_one("article.entry-content strong")
        header = txt(node) or header
    if not (
        same_name(header, name)
        or normname(name) in normname(header)
        or (
            len(header.split()) >= 2
            and len(name.split()) >= 2
            and normname(name.split()[0]) == normname(header.split()[0])
            and normname(name.split()[-1]) == normname(header.split()[-1])
        )
    ):
        return ""
    if k == "ucla":
        parts = [clean(v) for v in (s.select_one(selector) or s).stripped_strings]
        return next((t for t in parts[:7] if len(t) < 140 and level(t)), "")
    return txt(s.select_one(selector))


def label_for(s):
    return txt(s.select_one("main h1, h1.page-title"))[:125]


def parse_cards(k, spec, reply):
    doc = soup(reply.body)
    rows = []
    for item in doc.select(spec["card"]):
        n = item.select_one(spec["name"])
        a = item.select_one(spec.get("profile") or spec["name"])
        if not a or not n:
            continue
        name = display_name(txt(n))
        if not 2 <= len(name.split()) <= 8 or re.search(r"@|[:;/]|\d{2}", name):
            continue
        url = weburl(reply.url, a.get("href"))
        if not url:
            continue
        title = txt(item.select_one(spec["title"])) if spec.get("title") else ""
        if k == "ucsd":
            title = (
                next(iter(item.select_one(spec["title"]).stripped_strings), "")
                if item.select_one(spec["title"])
                else ""
            )
        if k == "illinois":
            title = re.sub(r"\bASST PROF\b", "Assistant Professor", title)
            title = re.sub(r"\bASSOC PROF\b", "Associate Professor", title)
        topics = (
            [txt(el) for el in item.select(spec["topics"])]
            if spec.get("topics")
            else []
        )
        if k == "ucla":
            topics = [txt(a.parent).removeprefix(txt(a)).strip()]
        section = label_for(doc) if spec.get("area_directory") else "EE / ECE"
        card = row(
            name,
            url,
            title,
            topics,
            thumb(item.find_parent(class_="row") if k == "purdue" else item, reply.url),
            reply.url,
            section,
        )
        if card:
            rows.append(card)
    next_link = doc.select_one(spec["next"]) if spec.get("next") else None
    nxt = weburl(reply.url, next_link["href"]) if next_link else None
    return rows, nxt


def directory(k, school, spec, client):
    cards = {}
    marks = []
    seen = set()
    for root in spec["urls"]:
        u = root
        while u and u not in seen and len(seen) < 36:
            seen.add(u)
            r = _fetch(client, u)
            mark = {"url": u, "status": r.status, "entries": 0, "parser": "ee_" + k}
            marks.append(mark)
            if not r.ok or not own_domain(r.url, school):
                mark["error"] = r.error or "redirected_off_campus"
                break
            items, nxt = parse_cards(k, spec, r)
            mark["entries"] = len(items)
            if not items:
                mark["warning"] = "empty_school_directory"
            for card in items:
                # A second area listing is evidence, not a second appointment.
                key = (normname(card["name"]), card["profile"])
                base = cards.setdefault(key, card)
                if spec.get("area_directory"):
                    base.setdefault("fields", []).append(
                        {"value": card["section"], "source": r.url}
                    )
            if nxt and (
                urlsplit(nxt).hostname != urlsplit(r.url).hostname or nxt in seen
            ):
                mark["warning"] = "non_progressing_page"
                break
            if nxt and len(seen) >= 36:
                mark["warning"] = "pagination_limit"
            u = nxt
    for group in spec.get("groups", []):
        r = _fetch(client, group["url"])
        mark = {
            "url": group["url"],
            "parser": "ee_area",
            "entries": 0,
            "status": r.status,
            "supplemental": True,
        }
        marks.append(mark)
        if not r.ok or not own_domain(r.url, school):
            mark["error"] = r.error or "redirected_off_campus"
            continue
        doc = soup(r.body)
        if normname(label_for(doc)) != normname(group["label"]):
            mark["warning"] = "area_heading_changed"
            continue
        for node in doc.select(group["selector"]):
            n = display_name(txt(node))
            matches = [c for c in cards.values() if same_name(c["name"], n)]
            if len(matches) == 1:
                matches[0].setdefault("fields", []).append(
                    {"value": group["label"], "source": r.url}
                )
                mark["entries"] += 1
    return list(cards.values()), marks


def collect(schools, specs, client, workers):
    rosters = {}
    pages = {}
    schools = {
        k: {**schools[k], "additional_domains": s.get("additional_domains", [])}
        for k, s in specs.items()
    }
    with ThreadPoolExecutor(min(12, workers)) as pool:
        futures = {
            k: pool.submit(directory, k, schools[k], s, client)
            for k, s in specs.items()
        }
        for k, t in futures.items():
            rosters[k], pages[k] = t.result()

    def appointment(pair):
        k, card = pair
        if spec := specs[k].get("profile_title"):
            reply = _fetch(client, card["profile"])
            card["title"] = profile_title(k, reply, card["name"], spec, schools[k])
            if card["title"]:
                card["rank_source"] = card["profile"]
            if card["title"] and not card.get("portrait") and k == "berkeley":
                doc = soup(reply.body)
                images = doc.select('main img[src*="/Faculty/Photos/"]')
                if len(images) == 1:
                    card["portrait"] = weburl(reply.url, images[0].get("src"))

    with ThreadPoolExecutor(min(20, workers)) as pool:
        list(pool.map(appointment, [(k, x) for k, v in rosters.items() for x in v]))
    return rosters, pages
