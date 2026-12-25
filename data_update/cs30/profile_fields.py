"""Person-scoped evidence from school profiles and personal home pages."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from .alumni import key, person_url, text, tree
from .net import clean, image_url, usable_photo, weburl


def same_name(left, right):
    """Allow an omitted middle initial, never a different given name or conflicting initials."""

    def parts(s):
        return [key(x) for x in clean(s).split() if key(x)]

    a, b = sorted((parts(left), parts(right)), key=len)
    return bool(a) and (
        a == b or (len(a) == 2 and len(b) == 3 and len(b[1]) == 1 and len(a[0]) > 1 and a == [b[0], b[-1]])
    )


def named_person(doc, names):
    for el in doc.xpath("//title|//h1|//meta[@property='og:title']"):
        label = clean(el.get("content") or text(el))
        if len(label) > 180:
            continue
        for part in re.split(
            r"\s*[|–—:]\s*|\s+-\s+|,\s+(?=[^,]*(?:University|College|Institute|Ph\.?D))", label
        ):
            if part.count(", ") == 1:
                part = " ".join(reversed(part.split(", ")))
            part = re.sub(
                r"^(?:Dr\.? |Prof(?:essor)?\.? |Homepage of )|(?:'s|’s)? (?:Homepage|Personal Website|Home Page|PhD|CV|Resume)$",
                "",
                part,
                flags=re.I,
            )
            if any(same_name(part, n) for n in names):
                return True
    return False


def ucsd_appointment(reply, names):
    if not reply.ok or urlsplit(reply.url).hostname != "profiles.ucsd.edu":
        return None
    doc = tree(reply.body)
    if doc is None:
        return None
    heading = clean(doc.xpath("string(//title)"))
    name, _, site = heading.partition("|")
    if clean(site) != "UCSD Profiles" or not any(same_name(name, n) for n in names):
        return None
    titles = {text(el) for el in doc.xpath("//*[@itemprop='jobTitle']")}
    if len(titles) != 1:
        return None
    title = titles.pop()
    if re.fullmatch(
        r"(?:(?:associate|assistant|teaching|research|distinguished|full) )*professor,\s*Computer Science (?:and|&) Engineering",
        title,
        re.I,
    ):
        return title


def schema_people(doc, names):
    """Ignore shared site authors and other Person nodes in CMS graphs."""
    for script in doc.xpath("//script[@type='application/ld+json']/text()")[:12]:
        if len(script) > 250000:
            continue
        try:
            data = json.loads(script)
        except (ValueError, RecursionError):
            continue
        queue = data if isinstance(data, list) else [data]
        for node in queue:
            if not isinstance(node, dict):
                continue
            if isinstance(node.get("@graph"), list):
                queue.extend(node["@graph"])
            if isinstance(node.get("mainEntity"), dict):
                queue.append(node["mainEntity"])
            if node.get("@type") == "Person" and any(same_name(node.get("name"), n) for n in names):
                yield node


def values(data, prop):
    for item in data:
        field = item.get(prop)
        for value in field if isinstance(field, list) else [field]:
            if isinstance(value, dict):
                value = value.get("url") or value.get("contentUrl")
            if isinstance(value, str) and clean(value):
                yield clean(value)


def portrait_url(doc, url, names, people):
    for candidate in values(people, "image"):
        src = weburl(url, candidate)
        if usable_photo(src) and src.startswith("https://"):
            return src

    def person_file(src):
        stem = key(PurePosixPath(unquote(urlsplit(src).path)).stem)
        for n in names:
            parts = n.split()
            if (
                len(parts) > 1
                and key(parts[0])
                and key(parts[-1])
                and key(parts[0]) in stem
                and key(parts[-1]) in stem
            ):
                return True
        return False

    candidates = {}
    for box in doc.xpath(
        "//*[@style and (contains(@class,'headshot') or contains(@class,'profile-photo') or contains(@class,'portrait'))]"
    ):
        match = re.search(r"""background(?:-image)?\s*:\s*url\(\s*['"]?([^'")]+)""", box.get("style"), re.I)
        if match and (src := weburl(url, match[1])) and src.startswith("https://") and usable_photo(src):
            if person_file(src) or any(same_name(box.get("aria-label"), n) for n in names):
                candidates[src] = 3
    for img in doc.xpath("//img|//picture/source"):
        if any(img.get(dim) in {"0", "1", "16", "24", "32"} for dim in ("width", "height")):
            continue
        src = image_url(img, url)
        if not src or not src.startswith("https://"):
            continue
        parent = img.getparent()
        label = clean(img.get("alt") or img.get("title"))
        label = re.sub(
            r"^(?:color )?(?:headshot|portrait|photo(?:graph)?|image) (?:of )?| (?:headshot|portrait|photo)$",
            "",
            label,
            flags=re.I,
        )
        desc = " ".join(
            (el.get("class", "") + " " + el.get("id", "")) for el in (img, parent) if el is not None
        )
        if re.search(r"\bcard__image\b", desc) and not any(same_name(label, n) for n in names):
            continue
        if re.search(r"logo|brand|social|news[-_ ]|project[-_ ]|publication|sponsor", desc, re.I):
            continue
        # Personal sites often wrap the headshot in profile > figure > picture,
        # with a filename rather than a human name in alt. Never use the entire
        # page as the image context or borrow a photo from a team grid.
        ancestors = list(img.iterancestors())[:4] if img.tag == "img" else []
        nearby = " ".join(f"{a.get('class', '')} {a.get('id', '')}" for a in ancestors)
        stem = PurePosixPath(unquote(urlsplit(src).path)).stem.casefold()
        given = any(
            n
            and len(n.split()) >= 2
            and len(n.split()[0]) >= 4
            and n.split()[0].casefold() == re.split(r"[-_. ]", stem)[0]
            for n in names
        )
        profile_box = bool(re.search(r"(?:^|\s)(?:profile|headshot|avatar|portrait)(?:$|\s)", nearby, re.I))
        sidebar = bool(re.search(r"(?:^|\s)sidebar(?:$|\s)", nearby, re.I))
        contextual = (
            profile_box
            and (given or stem in ("profile", "avatar", "headshot", "portrait"))
            or sidebar
            and given
            and img.get("height", "").isdigit()
            and 3 == len(img.get("height", ""))
        )
        if re.search(r"\b(?:project|news|publication|team|students?|members?|awards?)\b", nearby, re.I):
            contextual = False
        if any(same_name(label, n) for n in names):
            score = 4
        elif (
            urlsplit(url).hostname == "experts.umich.edu"
            and urlsplit(src).hostname == "experts.umich.edu"
            and urlsplit(src).path == urlsplit(url).path.rstrip("/") + "/thumbnail"
            and re.fullmatch(r"/\d+-[^/]+/?", urlsplit(url).path)
        ):
            score = 4
        elif person_file(src) and not re.search(r"group|team|presentation|award|conference", src, re.I):
            score = 3
        elif contextual and (
            not label
            or label.casefold() in (PurePosixPath(urlsplit(src).path).name.casefold(), "sample logotype")
        ):
            score = 2
        elif (
            not label
            or re.fullmatch(
                r"(?:my |profile |faculty |personal )?(?:photo|headshot|image|profile|portrait|picture|me)|[\w.-]+\.(?:jpe?g|png|webp)",
                label,
                re.I,
            )
        ) and (
            img.get("itemprop") == "image"
            or re.search(
                r"headshot|portrait|(?:person|profile|faculty|author)[-_ ]+(?:photo|pic|img|image|avatar)|/prof[_-]pic\.",
                desc + " " + src,
                re.I,
            )
        ):
            score = 2
        else:
            continue
        candidates[src] = max(candidates.get(src, 0), score)
    for raw in doc.xpath("//meta[@property='og:image']/@content|//meta[@name='twitter:image']/@content"):
        src = weburl(url, raw)
        if not usable_photo(src) or not src.startswith("https://"):
            continue
        # WordPress may use a resized copy in the profile header.
        stem = PurePosixPath(urlsplit(src).path).stem
        header_match = any(
            len(n.split()) >= 2 and len(n.split()[-1]) >= 3 and key(n.split()[-1]) in key(stem) for n in names
        ) and doc.xpath(
            "//img[contains(@class,'page_header') and (contains(@data-src,$stem) or contains(@src,$stem))]",
            stem=stem,
        )
        if person_file(src) or header_match:
            candidates.setdefault(src, 1)
    if candidates:
        best = max(candidates.values())
        winners = [s for s, k in candidates.items() if k == best]
        if len(winners) == 1 or best == 4:
            return winners[0]


RESEARCH = re.compile(
    r"^(?:my |current )?research (?:areas?|(?:and )?interests?|topics?|specialties|focus|summary|overview|directions?|statement)\s*:?\s*$",
    re.I,
)
BIO = re.compile(
    r"\b(?:(?:my|our|his|her|their|[\w-]+['’]s) (?:current |primary |main |broad )?research"
    r" (?:(?:interests?|areas?) (?:are|include|lie|span|focus)|is (?:in|on|focused|at)|(?:group )?focuses|spans|explores|centers|lies|aims|examines|involves|investigates|addresses|studies|includes|emphasizes|work bridges)"
    r"|I (?:work on|study|focus on|am (?:particularly |primarily |broadly )?interested in|do research on)"
    r"|(?:he|she|they) (?:works? (?:on|in)|studies|focuses on)|performs research on|"
    r"(?:his|her|my|their) work (?:advances|explores|focuses on|investigates|combines|spans)|"
    r"(?:my|his|her|their) (?:main |primary )?areas? of (?:research|interest) (?:are|is|include))\b",
    re.I,
)
NOISE = re.compile(
    r"https?://|@|view all|learn more|prospective .*?students|looking for|recruiting|join my|publication list|click here|apply (?:to|for)|office hours|read more|website|google scholar|application cycle|interviewing|open positions|hiring|taking (?:new )?students",
    re.I,
)


def invalid_topic(raw):
    value = clean(raw).strip(" :·•|→↗»")
    return (
        len(value) < 2
        or NOISE.search(value)
        or RESEARCH.fullmatch(value)
        or re.fullmatch(r"(?:most )?(?:recent |current |selected )?projects(?:/advances)?", value, re.I)
        or re.fullmatch(
            r"(?:all |my |selected |recent |more )?(?:publications?|papers?|news|courses?|projects?|awards?|students?|teaching|biography|biography and cv|contact|read more|details|more)|(?:[\w.-]+ ){1,5}University",
            value,
            re.I,
        )
        or re.search(
            r"^(?:Note\s*:|I am (?:the )?director of the$)|\b(?:on leave|was awarded|prize laureate|scholarship|fellowship|award(?:ed|s)?|funded by|supported by)\b|\b(?:office|tel|fax|ext|email):",
            value,
            re.I,
        )
    )


def section_items(sibling):
    """Keep sentences intact. Names in inline links aren't a list of research topics."""
    leaves = sibling.xpath(
        ".//li[not(.//li)]|.//p[not(ancestor::li)]|.//*[contains(concat(' ',normalize-space(@class),' '),' field-item ') and not(.//p or .//li)]"
    )
    if leaves:
        return [text(part) for part in leaves]
    links = sibling.xpath("./a")
    if links and not clean("".join(sibling.xpath("./text()"))).strip(" ,;|·/"):
        return [
            text(a)
            for a in links
            if not re.search(
                r"/(?:people|publication|news|award|faculty|staff)s?(?:/|$)", a.get("href", ""), re.I
            )
        ]
    # A bio can follow a short line of topics separated by a single <br>.
    if sibling.xpath("./br") and clean(sibling.text):
        before = [sibling.text]
        for child in sibling:
            if child.tag == "br":
                break
            if isinstance(child.tag, str):
                before.append(text(child))
            before.append(child.tail or "")
        return [clean(" ".join(before))]
    return [text(sibling)]


def research(node, paragraphs, people):
    topics, statements = [], []

    def add(raw, *, prose=False):
        s = clean(raw).strip(" :·•|,;")
        label, _, content = s.partition(":")
        if content and RESEARCH.fullmatch(label):
            s = clean(content)
        if len(s) > 6000:
            return
        if len(s) > 110 or prose or re.search(r"[.!?]\s", s):
            sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", s)
            s = next(
                (fragment for fragment in sentences if BIO.search(fragment) and not invalid_topic(fragment)),
                sentences[0],
            )
            prose = True
        if invalid_topic(s):
            return
        if (
            not prose
            and len(s) <= 110
            and not re.search(r"[.!?]\s", s)
            and not BIO.search(s)
            and not re.search(
                r"^(?:I|we|my|our|their|they)\b|\b(?:he|she|his|her|professor|received|joined|graduated)\b",
                s,
                re.I,
            )
        ):
            s = s.rstrip(".")
            if len(s) < 2:
                return
            if s not in topics and len(topics) < 16:
                topics.append(s)
            return
        first = re.split(r"(?<=[.!?])\s+(?=[A-Z])", s, maxsplit=1)[0]
        if 20 <= len(first) <= 500:
            if any(first.endswith(prev) or prev.startswith(first + ":") for prev in statements):
                return
            statements[:] = [
                prev for prev in statements if not prev.endswith(first) and not first.startswith(prev + ":")
            ]
        if 20 <= len(first) <= 500 and first not in statements and len(statements) < 3:
            statements.append(first)

    for area in values(people, "knowsAbout"):
        add(area)
    parsed_labels = set()
    for header in (
        node.xpath(".//h2|.//h3|.//h4|.//h5|.//dt|.//strong|.//b|.//span|.//label|.//summary|.//div[not(*)]")
        if node is not None
        else []
    ):
        label = (
            text(header) if header.tag in ("summary", "h2", "h3", "h4", "h5", "dt") else clean(header.text)
        )
        normalized = label.casefold().rstrip(": ")
        if not RESEARCH.fullmatch(label) or normalized in parsed_labels:
            continue
        if header.xpath("ancestor::li[ancestor::ul[contains(@class,'project')]]"):
            continue
        count = len(topics) + len(statements)
        if clean(header.tail).strip(":,; "):
            # A paragraph may start in the tail and continue across inline links.
            pieces = [header.tail]
            for piece in header.itersiblings():
                if piece.tag not in ("a", "em", "i", "strong", "b", "span"):
                    break
                pieces.extend([text(piece), piece.tail or ""])
            add(" ".join(pieces))
            if len(topics) + len(statements) > count:
                parsed_labels.add(normalized)
            continue
        anchor = header.getparent() if header.getparent().tag == "a" else header
        for i, sibling in enumerate(anchor.itersiblings()):
            if i >= 16 or sibling.tag in ("h1", "h2", "h3", "h4", "h5", "dt", "strong", "b", "label", "hr"):
                break
            if not isinstance(sibling.tag, str) or not text(sibling):
                continue
            if sibling.tag not in ("ul", "ol", "dd", "p", "div", "section", "span", "a"):
                break
            if sibling.xpath(".//h1|.//h2|.//h3|.//h4|.//dt"):
                break
            if sibling.tag == "a" and re.search(
                "publication|section-link|award|read-more",
                sibling.get("href", "") + " " + sibling.get("class", ""),
                re.I,
            ):
                break
            for item in section_items(sibling):
                add(item)
            if sibling.tag not in ("span", "a", "dd") or not sibling.get("class") and sibling.tag == "span":
                break
        if len(topics) + len(statements) > count:
            parsed_labels.add(normalized)
        if len(topics) >= 16 and len(statements) >= 3:
            break
    for i, raw in enumerate(paragraphs[:45]):
        if RESEARCH.fullmatch(raw) and i + 1 < len(paragraphs) and not topics:
            line = paragraphs[i + 1]
            if "," in line and len(line) <= 200:
                add(line)
        label, _, content = raw.partition(":")
        if content and RESEARCH.fullmatch(label) and len(content) <= 200:
            add(content)
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", raw):
            match = BIO.search(sentence)
            if (
                match
                and match.start() < 95
                and not re.search(
                    r"\b(?:my students?|former student|advisee|postdoc|alumni)\b",
                    sentence[: match.start()],
                    re.I,
                )
            ):
                add(sentence, prose=True)
    return topics, statements


HOME = re.compile(
    r"(?:(?:view|visit|go to) )?(?:(?:personal|faculty|professional|my|external) )?(?:home ?page|web ?site|web ?page|personal site)(?: link)?",
    re.I,
)


def home_candidate(a, href, names, official):
    if not person_url(href) or re.search(
        r"(?:scholar\.google|linkedin\.com|orcid\.org|dblp\.org|github\.com/|/research-areas?/)", href, re.I
    ):
        return False
    label = clean(text(a)).strip(" →↗»")
    labels = [label, clean(a.get("title")), clean(a.get("aria-label"))]
    if any(HOME.fullmatch(s) and (official or s.casefold() not in ("website", "webpage")) for s in labels):
        return True
    if not official:
        return False
    if re.match(r"^(?:personal )?(?:website|homepage|web page)\s*:\s*\S", label, re.I):
        return True
    if any(key(label) in {key(n + "'s website"), key(n + " homepage")} for n in names):
        return True
    parent = a.getparent()
    context = clean(parent.get("class", "") + " " + parent.get("id", "") + " " + (parent.text or ""))
    if re.search(r"\b(?:personal[-_ ]?(?:url|web)|website|homepage|web[-_ ]?page)\b", context, re.I):
        return True
    # Some departments display the URL itself as the label, beside the e-mail.
    labelled_url = (
        weburl(label if "://" in label else "https://" + label)
        if re.fullmatch(r"(?:https?://|www\.)\S+", label)
        else None
    )
    return bool(
        labelled_url
        and not a.xpath("ancestor::li|ancestor::blockquote")
        and urlsplit(href).hostname == urlsplit(labelled_url).hostname
    )
