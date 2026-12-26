from __future__ import annotations

import csv
import html
import io
import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from soupsieve.util import SelectorSyntaxError

from .cards import C, contact_key, directstr, extract, row
from .net import alltxt, soup, thumb, txt, weburl

CSR = "https://raw.githubusercontent.com/emeryberger/CSrankings/gh-pages/csrankings.csv"
CATALOGS = {
    "cmu": "https://coursecatalog.web.cmu.edu/schools-colleges/schoolofcomputerscience/",
    "columbia": "https://bulletin.columbia.edu/columbia-college/departments-instruction/computer-science/",
}
AFFILIATIONS = {
    "caltech": "California Inst. of Technology",
    "mit": "Massachusetts Inst. of Technology",
    "berkeley": "Univ. of California - Berkeley",
    "illinois": "Univ. of Illinois at Urbana-Champaign",
    "utexas": "University of Texas at Austin",
    "michigan": "University of Michigan",
    "ucla": "Univ. of California - Los Angeles",
    "ucsd": "Univ. of California - San Diego",
    "wisc": "University of Wisconsin - Madison",
    "maryland": "Univ. of Maryland - College Park",
    "purdue": "Purdue University",
    "umass": "Univ. of Massachusetts Amherst",
    "ne": "Northeastern University",
    "nyu": "New York University",
    "uw": "University of Washington",
}


def page_url(url, number):
    u = urlsplit(url)
    params = dict(parse_qsl(u.query))
    params["page"] = str(number)
    return urlunsplit((u.scheme, u.netloc, u.path, urlencode(params), ""))


def parse(spec, url, body):
    kind = spec["parser"]
    source = spec["source"] if spec["url"] != spec["source"] else url
    if kind in C:
        rows, nxt = extract(kind, url, body)
        if kind == "uw0" and not rows:
            for c in soup(body).select(".e-loop-item"):
                a = c.select_one("p.elementor-heading-title a, h3 a, h2 a")
                heads = alltxt(c, "p.elementor-heading-title")
                if a:
                    rows.append(
                        row(
                            txt(a),
                            weburl(url, a.get("href")),
                            heads[1] if len(heads) > 1 else "",
                            [],
                            thumb(c, url),
                            url,
                        )
                    )
        if kind == "uw0" and not rows and spec.get("section") == "Affiliate Faculty":
            for name in soup(body).select(".entry-content > div > h3"):
                c = name.parent
                fields = c.find_all("div", recursive=False)
                home = c.select_one(".faculty-homepage a[href]")
                rows.append(
                    row(
                        txt(name),
                        None,
                        txt(fields[0]) if fields else "",
                        [txt(fields[1])] if len(fields) > 1 and not fields[1].select_one("a") else [],
                        None,
                        url,
                        "Affiliate Faculty",
                        weburl(url, home["href"]) if home else None,
                    )
                )
        if spec.get("section"):
            for r in rows:
                r["section"] = spec["section"]
        return rows, nxt
    rows = []
    nxt = None

    def add(n, title="", profile=None, section="", photo=None, home=None, topics=(), bio=None):
        r = row(
            n,
            weburl(url, profile) if profile else None,
            title,
            topics,
            weburl(url, photo) if photo else None,
            source,
            section,
            weburl(url, home) if home else None,
            bio,
        )
        if r:
            rows.append(r)
        return r

    if kind in ("cmu_zall", "cmu_mld", "cmu_ri_api", "wisc_faculty1", "yale_engineering", "midas"):
        doc = json.loads(body)
        if kind in ("cmu_zall", "cmu_mld", "cmu_ri_api"):
            for x in doc["data"]:
                if kind == "cmu_zall" and x.get("aff") != "Faculty":
                    continue
                title = x.get("titl") or ""
                title = " · ".join(title) if isinstance(title, list) else title
                card = add(
                    x.get("n") or " ".join([x.get("gn", ""), x.get("sn", "")]),
                    title,
                    weburl(source, x["href"])
                    if x.get("href")
                    else "https://www.cs.cmu.edu/directory/" + x["id"],
                    spec.get("section") or " / ".join(html.unescape(y) for y in x.get("dept", [])),
                    x.get("img"),
                    next((v.get("url") for v in x.get("soc", []) if v.get("type") == "website"), None),
                    x.get("rsrc") or [],
                )
                if card and kind == "cmu_zall":
                    card["_contact"] = contact_key(x.get("em"))
        elif kind == "yale_engineering":
            for letter in doc["pages"]["letters"].values():
                for x in letter:
                    add(
                        x["name"],
                        x.get("fullTitle") or x.get("title"),
                        x.get("url"),
                        "Computer Science faculty",
                        (x.get("headshot") or {}).get("webp"),
                    )
        elif kind == "wisc_faculty1":
            for x in doc:
                types = [
                    v.removeprefix("uw_staff_type-")
                    for v in x["class_list"]
                    if v.startswith("uw_staff_type-") and ("faculty" in v or "instructional-staff" in v)
                ]
                m = x["meta"]
                if types:
                    add(
                        m["_uw_first_name"] + " " + m["_uw_last_name"],
                        m["_uw_title"],
                        x["link"],
                        " / ".join(types),
                        m.get("_uw_people_image_url"),
                        m.get("_uw_website"),
                    )
        else:
            for x in doc:
                name = html.unescape(x["title"]["rendered"])
                m = x.get("acf") or {}
                bio = txt(soup(x.get("content", {}).get("rendered", "").encode()))
                add(name, profile=x["link"], section="Michigan MIDAS · CSE", bio=bio[:650])
        if isinstance(doc, list) and len(doc) == 100:
            nxt = page_url(url, int(dict(parse_qsl(urlsplit(url).query)).get("page", "1")) + 1)
        return rows, nxt
    s = soup(body)
    if kind == "cmu_catalog":
        for entry in s.select("#facultytextcontainer p.faculty"):
            name, sep, rest = txt(entry).partition(",")
            if not sep:
                continue
            title = re.split(r"\s+[–—]\s+", rest, 1)[0].strip()
            if re.search(r"\bprofessor\b", title, re.I) and not re.search(
                r"emerit|former|retired|death|deceased", title, re.I
            ):
                card = add(name.title() if name.isupper() else name, title, section="SCS faculty")
                if card:
                    card["catalog_line"] = txt(entry)
    elif kind == "columbia_catalog":
        ranks = {
            "Professors": "Professor",
            "Associate Professors": "Associate Professor",
            "Assistant Professors": "Assistant Professor",
        }
        for heading in s.select("#facultytextcontainer h2"):
            rank = ranks.get(txt(heading))
            block = heading.find_next_sibling()
            if not rank or not block or block.name != "p":
                continue
            for name in block.stripped_strings:
                if 2 <= len(name.split()) <= 7:
                    add(name, rank, section="Computer Science")
    elif kind == "midas_html":
        for c in s.select(".container-directory"):
            a = c.select_one("h3 a[href]")
            title = txt(c.select_one(".type-directory-subtitle, p"))
            if a and re.search(
                r"computer science (?:and|&) engineering|electrical engineering and computer science",
                title,
                re.I,
            ):
                add(txt(a), title, a["href"], "Michigan MIDAS · CSE")
        match = re.search(rb'"total_pages"\s*:\s*(\d+)', body)
        page = int(dict(parse_qsl(urlsplit(url).query)).get("_paged", 1))
        if match and page < int(match[1]):
            nxt = spec["url"] + "&_paged=" + str(page + 1)
    elif kind == "mit_eecs":
        for c in s.select(".people-entry"):
            a = c.select_one("h5 a[href]")
            if a:
                add(txt(a), profile=a["href"], photo=thumb(c, url), topics=alltxt(c, ".people-research a"))
    elif kind == "mit_catalog":
        for c in s.select(".facitem:has(.name)"):
            name = txt(c.select_one(".name")).split(",")[0]
            title = " · ".join(alltxt(c, ".title"))
            sec = txt(c.find_previous(["h2", "h3"]))
            if title and sec not in ("Technical Instructors", "Instructors"):
                add(name, title, section=sec)
    elif kind == "ucla_samueli":
        for c in s.select("article.card:has(.people-title)"):
            a = c.select_one(".people-title a")
            add(
                txt(a),
                txt(c.select_one(".card_description i")),
                a["href"],
                txt(c.find_previous("h3")),
                thumb(c, url),
            )
    elif kind == "michigan":
        for c in s.select(".eecs_person_wrapper"):
            name = txt(c.select_one(".eecs_person_name"))
            parts = name.split(", ", 1)
            name = " ".join(reversed(parts)) if len(parts) == 2 else name
            link = c.select_one("a.person_web, a.person_mplan")
            add(
                name,
                " · ".join(txt(o) for o in c.select(".person_title_section") if not o.select_one("em")),
                link.get("href") if link else None,
                "CSE faculty",
                thumb(c, url),
            )
    elif kind == "nyu_tandon":
        for a in s.select("article h3 a"):
            c = a.find_parent("article")
            sec = txt(c.find_previous("h2"))
            title = txt(c.select_one(".field--name-field-title"))
            if re.search("faculty|emerit|professor|lecturer", sec + " " + title, re.I):
                add(txt(a), title, a.get("href"), "Tandon • " + sec, thumb(c, url))
    elif kind == "jhu_extra":
        for c in s.select("main .contact_block .contact_info"):
            a = c.select_one(".contact_link[href]")
            add(
                txt(c.select_one(".contact_name")),
                txt(c.select_one(".contact_title")),
                a["href"] if a and "linkedin.com" not in a["href"] and "Lab Website" not in txt(a) else None,
                txt(c.find_previous("h2", class_="contact_block_title")),
                thumb(c.parent, url),
            )
    elif kind.startswith("cmu_"):
        if kind == "cmu_cmuri":
            sel = ".ri_person"
            more = s.select_one("a.next, a[rel=next]")
            nxt = weburl(url, more["href"]) if more and more.has_attr("href") else None
        elif kind == "cmu_cmuhci":
            sel = ".person-teaser:has(h2)"
        elif "cbd" in kind:
            sel = ".js-list > div:has(> h2)"
        else:
            sel = ".filterable:has(h2)"
        for c in s.select(sel):
            n = c.select_one("strong" if kind == "cmu_cmuri" else "h2")
            a = n.select_one("a[href]") if n else None
            if not a:
                a = next((e for e in c.select("a[href]") if "profile" in txt(e).lower()), None)
            title = (
                " ".join(directstr(c.select_one(".ri_person_info")))
                if kind == "cmu_cmuri"
                else txt(c.select_one("strong" if "cbd" in kind else "h3"))
            )
            card = add(
                re.sub(r"^Dr\.\s*", "", txt(n)),
                title,
                a["href"] if a else None,
                txt(s.select_one("main h1,h1")),
                thumb(c, url),
            )
            if card and kind == "cmu_cmuhci":
                contacts = c.select('a[href^="mailto:"]')
                if len(contacts) == 1:
                    card["_contact"] = contact_key(contacts[0]["href"])
    if kind.startswith("cmu_") and "cbd" in kind and not rows:
        for a in s.select("a.btn[href]"):
            if txt(a).casefold() != "view profile":
                continue
            card = a.find_parent("div")
            if not card:
                continue
            strong = card.select("p strong")
            if len(strong) >= 2:
                add(
                    txt(strong[0]),
                    txt(strong[1]),
                    a["href"],
                    spec.get("section") or txt(s.select_one("main h1,h1")),
                    thumb(card, url),
                )
    return rows, nxt


def collect_school(item, client):
    key, school = item
    rows = []
    supplements = []
    pages = []
    for spec in school["sources"]:
        url = spec["url"]
        kind = spec["parser"]
        seen = set()
        form = None
        if kind == "yale_engineering":
            form = {"template": "full", "maxpages": "0", "department": "297", "query": ""}
        if kind == "ucla_samueli":
            response = client.get(url)
            btn = soup(response.body).select_one("#sp_search_button") if response.ok else None
            if not btn or not btn.get("data-category"):
                pages.append(dict(url=url, error=response.error or "missing_department_filter"))
                continue
            url = weburl(url, "/wp-admin/admin-ajax.php")
            form = {
                "action": "load_seas_search_results",
                "category": btn["data-category"],
                "department": "cs",
                "search_key": "",
            }
        queue = [url, *spec.get("pages", [])]
        while queue and len(seen) < 160:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            reply = client.get(url, form, retry=True)
            mark = {"url": url, "parser": kind, "entries": 0, "status": reply.status}
            pages.append(mark)
            if not reply.ok:
                mark["error"] = reply.error
                continue
            try:
                result, nxt = parse(spec, url, reply.body)
            except (KeyError, ValueError, TypeError, AttributeError, IndexError, SelectorSyntaxError) as exc:
                mark["error"] = "parse_" + type(exc).__name__
                continue
            if kind == "mit_eecs":
                supplements.extend(result)
            else:
                rows.extend(result)
            mark["entries"] = len(result)
            if not result and not nxt:
                mark["warning"] = "empty_directory_or_changed_layout"
            if nxt and urlsplit(nxt).hostname != urlsplit(url).hostname:
                mark["warning"] = "offsite_next_page"
                continue
            if nxt and nxt not in seen and nxt not in queue:
                queue.append(nxt)
        if queue:
            pages[-1]["warning"] = "pagination_limit"
    if supplements:
        # The EECS cards enrich catalog entries. They never establish appointments.
        from .profile_fields import same_name

        for card in supplements:
            matches = [r for r in rows if same_name(r["name"], card["name"])]
            if len(matches) == 1 and sum(same_name(matches[0]["name"], x["name"]) for x in supplements) == 1:
                matches[0]["supplement"] = card
    if key in CATALOGS and (not rows or any(m.get("error") and m["parser"] == "cmu_zall" for m in pages)):
        supplement_catalog(key, rows, pages, client)
    return key, rows, pages


def supplement_catalog(key, rows, pages, client):
    """Use the official school bulletin only for missing departmental listings."""
    from .evidence import normname
    from .profile_fields import same_name

    url = CATALOGS[key]
    response = client.get(url, retry=True)
    kind = key + "_catalog"
    mark = {"url": url, "parser": kind, "status": response.status, "entries": 0, "supplemental": True}
    pages.append(mark)
    if not response.ok:
        mark["error"] = response.error
        return
    supplemental, _ = parse(dict(parser=kind, source=url, url=url), url, response.body)
    if not supplemental:
        mark["warning"] = "empty_school_catalog"
    original = list(rows)
    for r in supplemental:
        if any(
            normname(r["name"]) == normname(item["name"]) or same_name(r["name"], item["name"])
            for item in original
        ):
            continue
        rows.append(r)
        mark["entries"] += 1


def collect(schools, client, workers):
    with ThreadPoolExecutor(min(15, workers)) as ex:
        results = list(ex.map(lambda item: collect_school(item, client), schools.items()))
    return {k: rows for k, rows, _ in results}, {k: pages for k, _, pages in results}


def csrankings(schools, client):
    response = client.get(CSR)
    rows = defaultdict(list)
    if response.ok:
        aliases = {
            name.casefold(): k
            for k, s in schools.items()
            for name in (s["name"], AFFILIATIONS.get(k, s["name"]))
        }
        reader = csv.DictReader(io.StringIO(response.body.decode("utf-8-sig")))
        if "affiliation" not in (reader.fieldnames or []):
            return rows, "invalid_csv"
        for record in reader:
            k = aliases.get(record["affiliation"].casefold())
            if k:
                rows[k].append(record)
    return rows, response.error
