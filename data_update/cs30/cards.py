"""Card and pagination selectors for the original CS program directories."""

import re

from .net import alltxt, clean, soup, thumb, txt
from .net import weburl as resolve

C = {
    "stanford0": ("article.su-card:has(h3.su-card__link)", "h3", "h3 a", "", ""),
    "berkeley0": (
        ".cc-image-list__item:has(h3)",
        "h3",
        "h3 a",
        "",
        'a[href*="Research/Areas"], a[href*="/Research/area"]',
    ),
    "illinois0": (".item.person", ".name", ".name a", ".details .title", ""),
    "cornell0": (".directory-card", ".name", ".name a", ".position-titles", ""),
    "gatech0": (".card-block:has(h4.card-block__title)", "h4", "h4 a", "h6", ""),
    "princeton0": (".custom_card:has(h3.custom_card__heading)", "h3", "h3 a", ".position", ".research_areas a"),
    "uw0": (".e-loop-item.faculty", "p.elementor-heading-title", "p.elementor-heading-title a", "", ""),
    "utexas1": (
        ".views-row:has(.faculty-photo)",
        ".views-field-title",
        ".views-field-title a",
        ".views-field-field-contact-faculty-title",
        ".views-field-field-research-groups a",
    ),
    "caltech0": (
        ".person-teaser",
        ".person-teaser__title",
        "a.person-teaser__link",
        ".person-teaser__job-title",
        "",
    ),
    "columbia0": (
        "div.row:has(.faculty-pic)",
        ".faculty-name",
        ".faculty-name a",
        ".faculty-title",
        ".faculty-interests",
    ),
    "cmu1": (
        "table tbody tr:has(td.views-field-field-first-name)",
        "td.views-field-field-first-name a",
        "td.views-field-field-first-name a",
        "",
        "",
    ),
    "harvard0": (
        ".person__detailed:has(.node-title)",
        ".node-title",
        ".node-title a",
        ".person-directory__primary-title",
        "",
    ),
    "ucsd0": ('.views-field-nothing:has(a[title*="Profile"])', "strong", 'a[title*="Profile"]', "", ""),
    "maryland0": ("span.field-content:has(> .media-body)", "h4", "h4 a", "", 'a[href*="/research-area/"]'),
    "purdue0": (".people-item", ".people-name", ".people-name a", ".people-title", ""),
    "penn0": ("main .card:has(h3)", "h3", "a.arrow", ".body-copy strong", ""),
    "umass2": (
        ".person--card-long",
        ".person__title",
        "a.person__image",
        ".person__role",
        ".person__tags a:not([href*=research-areas-tags])",
    ),
    "usc0": ("a:has(> .faculty-member)", ".resultName", "@", "", ""),
    "brown0": (
        "li[id]:has(.profile-name)",
        ".profile-name",
        ".profile-link a",
        ".profile-title",
        ".primary_areas,.secondary_areas",
    ),
    "duke0": ("article:has(> .member-card)", ".member-card .h4", ".member-card a", "", ""),
    "nyu0": (".people-listing > li", ".name", ".name a", ".title", ""),
    "northwestern0": (".faculty.cf", ".faculty-info h3", ".faculty-info h3 a", ".faculty-info p", ""),
    "chicago0": (".card--person", ".card__title", ".card__url", ".card__position", ""),
    "jhu0": (
        ".entity:has(.entity_name)",
        ".entity_name",
        ".entity_name a",
        ".entity_title",
        ".entity_meta_detail_research_areas a,.entity_meta_detail_research_areas li",
    ),
    "ne0": (
        'article.standard-card:has(a[href*="/people/"])',
        ".standard-card__title",
        ".standard-card__title a",
        ".standard-card__titles",
        "",
    ),
}
PAGES = {"stanford0", "cmu1", "cornell0", "gatech0", "harvard0", "ne0"}


def take(card, sel):
    return card if sel == "@" else card.select_one(sel) if sel else None


def research(card, sel):
    return list(dict.fromkeys(alltxt(card, sel))) if sel else []


def directstr(node):
    return [clean(s) for s in node.find_all(string=True, recursive=False) if clean(s)] if node else []


def contact_key(address):
    """Ephemeral join key for school-issued contacts, excluded from published records."""
    import hashlib

    addr = clean(address).casefold().removeprefix("mailto:").split("?")[0]
    if re.fullmatch(r"[\w.+-]+@(?:[\w.-]+\.)?cmu\.edu", addr):
        return hashlib.sha256(addr.encode()).hexdigest()
    return None


def row(n, profile, title, topics, photo, src, section=None, home=None, bio=None):
    n = clean(n)
    title = clean(title)
    topics = list(dict.fromkeys(clean(t) for t in topics if clean(t) and len(clean(t)) < 165))
    if len(n) < 3 or len(n) > 92:
        return
    return dict(
        name=n,
        title=title or None,
        topics=topics,
        portrait=photo,
        profile=profile,
        home=home,
        roster=src,
        section=section,
        bio=bio,
    )


def extract(key, url, b):
    s = soup(b)
    c, n, p, t, rs = C[key]
    rec = []
    for card in s.select(c):
        name = txt(take(card, n))
        a = take(card, p)
        profile = resolve(url, a.get("href")) if a else None
        title = txt(take(card, t))
        topics = research(card, rs)
        photo = thumb(card, url)
        section = None
        home = None
        bio = None
        if key == "columbia0" and len(card.select(".faculty-name")) != 1:
            continue
        if key == "stanford0":
            title = " ".join(directstr(card.select_one(".su-card__contents")))
        if key == "berkeley0":
            para = card.select_one(".cc-image-list__item__content p")
            if para:
                title = next(iter(para.stripped_strings), "")
            topics = [
                txt(a)
                for a in card.select("a[href]")
                if "/research/areas/" in a["href"].lower() or re.search(r"\([A-Z]{2,}\)$", txt(a))
            ]
        if key == "cornell0":
            if not profile:
                a = next(
                    (
                        a
                        for a in card.select("a[href]")
                        if "profile" in txt(a).lower() and "google.com/search" not in a["href"]
                    ),
                    None,
                )
                profile = resolve(url, a["href"]) if a else None
            for sub in card.select(".card-content-group-subgroup"):
                lab = sub.select_one(".label")
                if lab and "Research Areas" in txt(lab):
                    topics = alltxt(sub, ".item-content")
            section = txt(card.select_one(".affiliation"))
            bio = txt(card.select_one(".is-bio .item-content"))[:1400] or None
        if key == "uw0":
            heads = alltxt(card, "p.elementor-heading-title")
            title = heads[1] if len(heads) > 1 else ""
            tags = [txt(a) for a in card.select(".elementor-widget-text-editor .elementor-widget-container")]
            topics = [k.strip() for t0 in tags for k in re.split(r"[,;]", t0)]
        if key in ("columbia0", "cmu1") and ", " in name:
            name = " ".join(reversed(name.split(", ", 1)))
        if key == "cmu1":
            title = next(iter(directstr(card.select("td")[-1])), "")
        if key == "ne0":
            bio = txt(card.select_one(".standard-card__description")) or None
        if key == "ucsd0":
            section = txt(card.find_previous("h3"))
            ps = alltxt(card, "p")
            title = next((v for v in ps if v != name), "")
            if section == "Alumni":
                continue
        if key == "maryland0":
            title = " · ".join(directstr(card.select_one(".media-body"))[:2])
        if key == "penn0":
            section = txt(card.find_previous("h2"))
        if key == "penn0" and not title:
            title = (
                next(iter(card.select_one(".body-copy").stripped_strings), "")
                if card.select_one(".body-copy")
                else ""
            )
        if key == "usc0":
            title = " ".join(directstr(card.select_one(".faculty-text")))
        if key == "brown0":
            h = card.find_previous("h2")
            section = txt(h)
            if "post doc" in section.lower():
                continue
            a = next((a for a in card.select(".profile-link a") if "home" in txt(a).lower()), None)
            home = resolve(url, a["href"]) if a else None
        if key == "duke0":
            title = " · ".join([x for x in alltxt(card, ".h6") if x][:2])
        if key == "nyu0":
            section = txt(card.find_previous("h2"))
            pars = alltxt(card, "p")
            bio = txt(card)[:650]
            topics = (
                [pars[-1]]
                if len(pars) > 3 and len(pars[-1]) < 300 and not re.search("email|website|office", pars[-1], re.I)
                else []
            )
            if not topics:
                # Contact details and research areas can occupy one p.info.
                for info in card.select("p.info:has(br)"):
                    if "email" not in txt(info).casefold():
                        continue
                    for br in info.select("br"):
                        br.replace_with("\n")
                    lines = [clean(s) for s in info.get_text().splitlines() if clean(s)]
                    if len(lines) < 2:
                        continue
                    value = lines[-1]
                    if (
                        3 <= len(value) <= 300
                        and re.search(r"[A-Za-z]{3}", value)
                        and not re.search(
                            r"@|https?:|\.edu\b|\b(?:Email|Office|Ext|WWH|CIWW|Phone|Room|Fax|Website|Professor|Ph\.?D|Lecturer)\b|\d{3}",
                            value,
                            re.I,
                        )
                    ):
                        topics = [clean(v) for v in re.split(r";\s*|,\s*(?=[A-Z])", value) if clean(v)]
        if key == "caltech0":
            a = card.select_one(".person-teaser__research_url a")
            home = resolve(url, a["href"]) if a else None
        if key == "ne0":
            if not re.search(r"professor|lecturer|instructor|teaching faculty|faculty", title, re.I):
                continue
        if key == "umass2" and not re.search(r"professor|lecturer|instructor|faculty|scientist", title, re.I):
            continue
        if key == "cornell0" and (
            re.search("student|administrator|coordinator", title, re.I)
            and not re.search("professor|lecturer", title, re.I)
        ):
            continue
        if key == "jhu0" and re.search("postdoc|administrator", title, re.I):
            continue
        if not name:
            continue
        r = row(name, profile, title, topics, photo, url, section, home, bio)
        if r:
            if key == "cmu1":
                contacts = card.select('a[href^="mailto:"]')
                if len(contacts) == 1:
                    r["_contact"] = contact_key(contacts[0]["href"])
            rec.append(r)
    nxt = None
    if key in PAGES:
        for a in s.select("a[href]"):
            if (
                re.match(r"^\s*(?:next(?:\s|$|[›»])|load more people)", txt(a), re.I)
                or "next" in (a.get("rel") or [])
                or a.get("aria-label", "").lower() == "next page"
            ):
                nxt = resolve(url, a.get("href"))
                break
    return rec, nxt
