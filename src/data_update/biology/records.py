"""Department-specific extraction, independent of transport and persistence."""
import hashlib
import textwrap
import re
from urllib.parse import urlsplit

from bs4 import NavigableString, Comment
from cs30.net import clean, thumb, txt, weburl
from .sources import SOURCES, TOPICS


def key(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def same_person(expected, actual):
    """The department supplied the link. Allow only an extra parenthesized nickname."""
    if not expected or not actual:
        return False
    short = re.sub(r"(?<=\s)\([A-Za-z'-]{1,24}\)(?=\s)", "", actual)
    return key(expected) in (key(actual), key(short))


def profile_url(school, href):
    cfg = SOURCES[school]
    url = weburl(cfg["directory"], href or "")
    if not url:
        return None
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.netloc != urlsplit(cfg["directory"]).netloc
            or not re.fullmatch(cfg["path"], parts.path.rstrip("/"))):
        return None
    return url.split("?")[0].rstrip("/") + ("/" if school == "mit" else "")


def topic(row, value, source):
    value = clean(value)
    if not value or len(value) > 512:
        return
    if not any(t["value"] == value for t in row["official_topics"]):
        row["official_topics"].append({"value": value, "source": source})
    label = TOPICS.get(key(value))
    if label and label not in row["subfields"]:
        row["subfields"].append(label)


def laboratory(row, raw, source):
    url = weburl(source, raw)
    if not url or not raw.lower().startswith(("https://", "http://", "//")):
        return
    group = row["group"]
    group["links"].setdefault("lab", url)
    if not any(l["url"] == url for l in group["lab_sources"]):
        group["lab_sources"].append({"url": url, "source": source})


def statement(row, value, source):
    value = clean(value)
    parts = textwrap.wrap(value, width=512, break_on_hyphens=False)
    previous = [s["quote"] for s in row["research_statements"]]
    if any(previous[i:i+len(parts)] == parts for i in range(len(previous))):
        return
    for part in parts:
        row["research_statements"].append({"quote": part, "source": source, "truncated": False})


def directory(school, name_en, day, page):
    cfg = SOURCES[school]
    source = cfg["directory"]
    records, skipped = {}, []
    cards = page.select(cfg["cards"])
    if school == "mit":
        # MIT lists emeritus faculty in a separate section on the same page.
        cards = [card for card in cards if txt(card.find_previous(class_="profiles-heading")) == "Faculty"]
    for number, card in enumerate(cards, 1):
        anchor = card.select_one(cfg["name"])
        name = txt(anchor)
        profile = profile_url(school, anchor.get("href") if anchor else "")
        if not profile or not name or len(name) > 255:
            skipped.append({"card": number, "reason": "invalid_identity"})
            continue
        if profile in records:
            skipped.append({"card": number, "reason": "duplicate_url", "url": profile})
            continue
        token = hashlib.sha256(f"{school}|bio|{profile}".encode()).hexdigest()[:20]
        image = thumb(card, source)
        row = {
            "id": f"{school}-bio-{token}", "school_key": school, "school": name_en,
            "as_of": day, "name": name, "official_profile": profile,
            "discipline_codes": ["bio"], "department": cfg["department"],
            "college": cfg["college"], "country": "US", "title": None,
            "role_group": "unclassified", "scope_basis": "official_directory_or_program",
            "roster_sources": [source],
            "current_appointment": {"as_of": day, "source": source, "title": None,
                                    "school": name_en, "method": "faculty_directory", "status": "listed"},
            "profile_status": "not_checked", "official_topics": [], "subfields": [],
            "research_statements": [], "group": {"links": {}, "lab_sources": []},
            "admissions": {"program_url": cfg["program"], "verified_notices": [],
                           "review": [], "status": "unknown"},
            "publication_summary": {"scope": "profile_selection", "listed_count": None},
        }
        if image and image.startswith("https://"):
            row["portrait"] = {"url": image, "source": source}
        statement(row, txt(card.select_one(cfg["description"])), source)
        for a in card.select("a[href*='/department-sub-groups/']"):
            topic(row, txt(a), source)
        for lab in card.select(".views-field-custm-person-faculty-labs .field-content"):
            for url in re.findall(r"https?://[^\s<>]+", txt(lab)):
                laboratory(row, url, source)
        records[profile] = row
    return list(records.values()), skipped


def recruiting_link(page):
    for a in page.select("a[href*='/people/faculty/recruiting-']"):
        url = weburl(SOURCES["stanford"]["directory"], a["href"])
        match = re.fullmatch(r"https://biology\.stanford\.edu/people/faculty/recruiting-(20\d\d)-(20\d\d)(?:-cycle)?/?", url or "")
        if match and int(match[2]) == int(match[1]) + 1 and "recruiting" in txt(a).casefold():
            return url, int(match[1])
    return None


def apply_recruiting(rows, page, url, year):
    heading = txt(page.select_one(".node__title h1, main h1, h1"))
    if "recruiting" not in heading.casefold() or str(year) not in heading:
        raise ValueError("unconfirmed recruiting cycle")
    # Only an explicit name + official link on the cycle list counts.
    known = {(profile_url("stanford", a["href"]), key(txt(a))) for a in
             page.select("main .views-field-title a[href], main h2 a[href], main h3 a[href]")}
    if not any(u and n for u, n in known):
        raise ValueError("no named recruiting links")
    for row in rows:
        if (row["official_profile"], key(row["name"])) in known:
            row["admissions"]["verified_notices"].append({
                "year": year, "year_basis": "application_or_academic_cycle",
                "cycle": f"{year}-{year+1}", "degree": "PhD", "status": "listed_recruiting",
                "planned_min": None, "planned_max": None, "source": url,
            })
            row["admissions"]["status"] = "listed_for_cycle"


def publications(row, page):
    result = {}
    for section in page.select(".publications"):
        category = txt(section.select_one("h2")) or "Listed"
        for li in section.select("li"):
            links = li.select("a[href]")
            pmid, doi = None, None
            for a in links:
                addr = weburl(row["official_profile"], a["href"])
                if not addr:
                    continue
                p = urlsplit(addr)
                if p.hostname in {"www.ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov"}:
                    match = re.fullmatch(r"/(?:pubmed/)?(\d{1,10})/?", p.path)
                    if match:
                        pmid = match[1]
                if p.hostname in {"dx.doi.org", "doi.org"} and re.fullmatch(r"/10\.\d{4,9}/\S+", p.path):
                    doi = p.path[1:].lower()
            title = txt(links[0]) if links else txt(li.select_one("b, strong"))
            if not title or re.match(r"^(pmid|doi)\s*:", title, re.I):
                title = None
            raw = txt(li)
            if not raw:
                continue
            # MIT puts the journal after the publication year. Never use a year in the title.
            tail = raw.removeprefix(title or "").split("doi:")[0].split("PMID:")[0]
            match = re.search(r"\b((?:19|20)\d{2})\.\s+(.+)", tail) if title else None
            journal = re.split(r"\s+\d+[\s,(.:]|[;,]", match[2], maxsplit=1)[0].strip(" .") if match else None
            work_id = ("pmid:" + pmid if pmid else "doi:" + doi if doi else
                       "local:" + hashlib.sha256((row["id"] + raw).encode()).hexdigest()[:24])
            rec = result.setdefault(work_id, {
                "faculty_id": row["id"], "work_id": work_id, "pmid": pmid, "doi": doi,
                "title": title, "year": int(match[1]) if match else None, "venue": journal or None,
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else
                       f"https://doi.org/{doi}" if doi else None,
                "source": row["official_profile"], "sections": [], "citation": raw,
                "attribution": "listed_on_official_profile",
            })
            if category not in rec["sections"]:
                rec["sections"].append(category)
    return list(result.values())


def classify_role(title):
    if not title:
        return "unclassified"
    primary = title.split(";")[0].lower()
    if "emerit" in primary:
        return "emeritus"
    if "adjunct" in primary or primary.startswith("courtesy"):
        return "affiliate_or_adjunct"
    if "professor" in primary:
        return "professorial_or_core"
    return "unclassified"


def enrich(row, page):
    cfg = SOURCES[row["school_key"]]
    source = row["official_profile"]
    if not same_person(row["name"], txt(page.select_one(cfg["heading"]))):
        row["profile_status"] = "identity_review"
        return []
    row["profile_status"] = "read"
    title = txt(page.select_one(cfg["title"]))
    if title:
        row["title"] = {"value": title, "source": source}
        row["current_appointment"].update(title=title, source=source, method="named_profile")
        extra = [clean(v) for v in title.split(";")[1:] if clean(v)]
        if extra:
            row["additional_roles"] = [{"value": v, "source": source} for v in extra]
        row["role_group"] = classify_role(title)
    for tag in page.select(".profile-research-areas a, .custm-pri-dpt-subgroup > div:not(.field-label)"):
        topic(row, tag.get("title") or txt(tag), source)
    for el in page.select(".field-hs-person-interests > div:not(.field-label), .profile-description"):
        statement(row, txt(el), source)
    for el in page.select(".custm-person-faculty-labs > div:not(.field-label), a.lab-website"):
        for url in re.findall(r"https?://[^\s<>]+", el.get("href") or txt(el)):
            laboratory(row, url, source)
    for a in page.select(".profile-contacts a[href], .profile-short-info a[href], main a[href]"):
        if a.find_parent(class_="publications"):
            continue
        link = weburl(source, a["href"])
        if not link or not link.startswith("https://"):
            continue
        if re.fullmatch(r"https://profiles\.stanford\.edu/[\w.-]+/?", link):
            row["external_profile"] = link
        elif re.fullmatch(r"https://orcid\.org/\d{4}-\d{4}-\d{4}-\d{3}[\dX]/?", link):
            row.setdefault("identifier_candidates", []).append({"url": link, "source": source})
        elif link.startswith("https://scholar.google.com/citations?") and "user=" in link:
            row["google_scholar"] = {"url": link, "identity_source": source,
                                     "total_citations": None, "observed_at": None}
    for h in page.select(".profile-full-content h2"):
        if txt(h) in ("Education", "Awards"):
            block = h.find_next_sibling()
            if block and block.name in ("ul", "ol"):
                field = txt(h).lower()
                row[field] = [{"value": txt(item), "source": source}
                              for item in block.select("li") if txt(item)]
        if txt(h).startswith("Research Summary"):
            for sibling in h.next_siblings:
                if sibling.name in ("h2", "h3", "ul", "ol") or isinstance(sibling, Comment):
                    break
                if sibling.name not in (None, "p", "strong", "em", "b", "div"):
                    continue
                body = str(sibling) if isinstance(sibling, NavigableString) else txt(sibling)
                for block in re.split(r"\n\s*\n", body):
                    block = clean(block)
                    if re.search(r"(?:accepting|recruiting|looking for|taking)\b.{0,50}\bstudents?\b", block, re.I):
                        row["admissions"]["review"].append({"quote": block[:512], "source": source})
                    elif len(block) >= 25:
                        statement(row, block, source)
    for elem in page.select(".profile-full-content p, .profile-full-content strong, .field-hs-person-interests"):
        if re.search(r"(?:accepting|recruiting|looking for|taking)\b.{0,50}\bstudents?\b", txt(elem), re.I):
            row["admissions"]["review"].append({"quote": txt(elem)[:512], "source": source})
            break
    unique = {(e["quote"], e["source"]): e for e in row["admissions"]["review"]}
    row["admissions"]["review"] = list(unique.values())
    papers = publications(row, page)
    if papers:
        row["publication_summary"]["listed_count"] = len(papers)
    return papers
