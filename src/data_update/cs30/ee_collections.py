"""Department, graduate program and semiconductor centre rosters."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

from .cards import row
from .ee_sources import display_name
from .evidence import normname, own_domain
from .net import Client, clean, soup, thumb, txt, weburl


def _fetch(client, url, form=None):
    if isinstance(client, Client):
        return client.get(url, form, retry=True)
    return client.get(url) if form is None else client.get(url, form)


def entries(spec, r):
    unit = spec["unit"]
    kind = spec.get("kind")
    if kind == "yale":
        for group in json.loads(r.body)["pages"]["letters"].values():
            for p in group:
                yield row(
                    p["name"],
                    weburl(r.url, p.get("url") or ""),
                    p.get("fullTitle") or p.get("title"),
                    [],
                    weburl(r.url, (p.get("headshot") or {}).get("webp") or "")
                    if (p.get("headshot") or {}).get("webp")
                    else None,
                    spec["directory"],
                    unit,
                )
        return
    doc = soup(r.body)
    if kind == "bulletin":
        for h in doc.select("#facultytextcontainer h2"):
            level = re.fullmatch(
                r"((?:(?:Associate|Assistant) )?Professor)s?( of Professional Practice)?",
                txt(h),
            )
            if not level:
                continue
            text = h.find_next_sibling("p")
            if not text:
                continue
            for b in text.select("br"):
                b.replace_with("\n")
            for n in text.get_text().splitlines():
                if re.search(r"emerit|retired|deceased", n, re.IGNORECASE):
                    continue
                name = clean(n.split(",")[0])
                if 2 <= len(name.split()) <= 6:
                    yield row(
                        name, None, level[1] + (level[2] or ""), [], None, r.url, unit
                    )
        return
    for item in doc.select(spec["card"]):
        n = item.select_one(spec["name"])
        sel = spec.get("profile") or spec["name"]
        a = item if sel == "self" else item.select_one(sel)
        if not n:
            continue
        if kind != "focus" and (not a or not a.get("href")):
            continue
        u = weburl(r.url, a["href"]) if kind != "focus" else None
        if not u and kind != "focus":
            continue
        raw = txt(n)
        name = display_name(raw)
        if spec.get("surname_first") and name.count(",") == 1:
            name = clean(" ".join(reversed(name.split(","))))
        name = re.sub(r"^(?:Prof(?:essor)?\.? |Dr\.? )", "", name)
        if not 2 <= len(name.split()) <= 8 or re.search(r"@|[:;/]|\d{2}", name):
            continue
        if re.search(
            r"incoming faculty|joining in 20|starts? (?:fall|spring) 20",
            txt(item),
            re.IGNORECASE,
        ):
            continue
        title = txt(item.select_one(spec["title"])) if spec.get("title") else ""
        if spec.get("requires") and not re.search(
            spec["requires"], title, re.IGNORECASE
        ):
            continue
        if spec.get("trim_name"):
            title = title.removeprefix(raw).strip()
        topics = (
            [txt(e) for e in item.select(spec["topics"])] if spec.get("topics") else []
        )
        if kind == "focus":
            topics = [
                v.split("Research Focus:")[-1].strip()
                for v in topics
                if "Research Focus:" in v
            ]
        if kind == "inems":
            title = (
                txt(item)
                .removeprefix(raw)
                .split("Division:")[0]
                .split("Address:")[0]
                .strip()
            )
            if "Research Interests:" in txt(item):
                topics = [txt(item).split("Research Interests:")[-1]]
        if kind == "faculty_listing":
            title = "Program Faculty"
        rec = row(name, u, title, topics, thumb(item, r.url), r.url, unit)
        if rec and kind == "faculty_listing":
            rec["listed_member"] = True
        if rec and spec.get("field"):
            rec["fields"] = [{"value": spec["field"], "source": r.url}]
        if rec and topics:
            rec["topics"] = list(dict.fromkeys(v for v in topics if 1 < len(v) <= 650))
        yield rec


def directory(k, school, spec, client):
    u = spec["url"]
    cards = []
    marks = []
    seen = set()
    form = None
    if spec.get("kind") == "yale":
        form = {
            "template": "full",
            "maxpages": "0",
            "department": spec["department"],
            "query": "",
        }
    while u and u not in seen and len(seen) < 35:
        seen.add(u)
        if not own_domain(u, school):
            raise ValueError("Off-campus roster " + u)
        r = _fetch(client, u, form)
        mark = {
            "url": u,
            "status": r.status,
            "unit": spec["unit"],
            "parser": "ee_program",
            "entries": 0,
        }
        marks.append(mark)
        if not r.ok or not own_domain(r.url, school):
            # A run may include an independently read official directory. Never load old snapshots.
            if rec := getattr(client, "directory_readings", {}).get(u):
                if rec["url"] != u or rec["date"] != client.collection_date:
                    raise ValueError("Mismatched directory reading")
                for item in rec["records"]:
                    if item["roster"] != u or (
                        item["profile"] and not own_domain(item["profile"], school)
                    ):
                        raise ValueError("Unverified roster source")
                    if c := row(
                        item["name"],
                        item["profile"],
                        item["title"],
                        item["topics"],
                        None,
                        u,
                        spec["unit"],
                    ):
                        c["source_method"] = rec["method"]
                        cards.append(c)
                mark.update(
                    entries=len(cards),
                    alternate_source=rec["method"],
                    original_error=r.error,
                )
                break
            mark["error"] = r.error or "off_campus"
            break
        try:
            group = [c for c in entries(spec, r) if c]
        except (ValueError, TypeError, KeyError) as e:
            mark["error"] = "directory_schema_" + type(e).__name__
            break
        mark["entries"] = len(group)
        if not group:
            mark["warning"] = "empty_school_directory"
            break
        cards.extend(group)
        nxt = None
        if k == "maryland":
            wanted = int(parse_qs(urlsplit(r.url).query).get("page", ["0"])[0]) + 1
            nxt = next(
                (
                    a
                    for a in soup(r.body).select(
                        "#faculty_paginate a[href],.faculty_paginate a[href]"
                    )
                    if txt(a) == str(wanted + 1)
                ),
                None,
            )
        elif spec.get("next"):
            nxt = soup(r.body).select_one(spec["next"])
        if not nxt:
            break
        u = weburl(r.url, nxt.get("href", ""))
        if not u or u in seen or len(seen) >= 35:
            mark["warning"] = "pagination_stalled"
            break
    return cards, marks


def collect(specs, schools, client, workers):
    cards = {k: [] for k in schools}
    marks = {k: [] for k in schools}
    with ThreadPoolExecutor(min(workers, 16)) as pool:
        tasks = [
            (k, pool.submit(directory, k, schools[k], spec, client))
            for k, ls in specs.items()
            for spec in ls
        ]
        for k, f in tasks:
            g, m = f.result()
            cards[k].extend(g)
            marks[k].extend(m)
    for k, g in cards.items():
        cards[k] = list(
            {
                (normname(c["name"]), c.get("profile"), c["section"]): c for c in g
            }.values()
        )
    return cards, marks
