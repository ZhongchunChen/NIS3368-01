"""Department profile batches. See README for cache, pilot and full runs."""

import argparse
import csv
import hashlib
import json
import random
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from requests import RequestException

from biology import passed, ucla
from biology.__main__ import CaltechProfileRedirect, Reader, output_root, verify
from biology.directory_index import RULES
from biology.facets import FACETS, annotate
from biology.records import classify_role, laboratory, statement, topic

HOSTS = {
    "bcm": "www.bcm.edu",
    "berkeley": "mcb.berkeley.edu",
    "caltech": "www.bbe.caltech.edu",
    "cmu": "www.cmu.edu",
    "cornell": "cals.cornell.edu",
    "duke": "scholars.duke.edu",
    "harvard": "www.mcb.harvard.edu",
    "illinois": "mcb.illinois.edu",
    "rockefeller": "www.rockefeller.edu",
    "ucla": "www.mcdb.ucla.edu",
    "unc": "bio.unc.edu",
    "utsw": "profiles.utsouthwestern.edu",
    "uw": "biology.washington.edu",
    "vanderbilt": "as.vanderbilt.edu",
    "wustl": "biology.washu.edu",
    "yale": "mcdb.yale.edu",
}
EXTRA = {"cornell": "as.cornell.edu", "yale": "medicine.yale.edu"}


def candidates(root, k):
    rows = list(
        map(json.loads, (root / (k + ".jsonl")).read_text(encoding="utf8").splitlines())
    )
    rows.sort(key=lambda r: r["directory_id"])
    if (
        not rows
        or len({r["directory_id"] for r in rows}) != len(rows)
        or len({r["official_profile"].rstrip("/") for r in rows}) != len(rows)
    ):
        raise ValueError(f"{k}: missing or duplicate candidates")
    random.Random(3368).shuffle(rows)
    for r in rows:
        u = urlsplit(r["official_profile"])
        if (
            not re.fullmatch(k + r"-bio-dir-[a-f0-9]{16}", r["directory_id"])
            or r["school_key"] != k
            or u.scheme != "https"
            or u.netloc not in (HOSTS[k], EXTRA.get(k))
            or RULES[k][-1] not in u.path
        ):
            raise ValueError(k)
    return rows


def fetch(k, rows, folder):
    folder.mkdir(parents=True, exist_ok=True)
    stop = folder / "paused.txt"
    if stop.exists():
        print("paused", k, flush=True)
        return
    readers = {}

    def read(url):
        host = urlsplit(url).netloc
        if host not in readers:
            readers[host] = None
            readers[host] = Reader(url)
        if not readers[host]:
            raise ValueError("robots unavailable")
        return readers[host].get(url)

    try:
        for r in rows:
            dest = folder / (r["directory_id"] + ".html")
            if dest.exists():
                continue
            url = r["official_profile"]
            host = urlsplit(url).netloc
            try:
                try:
                    body = read(
                        url + "/"
                        if k in ("vanderbilt", "rockefeller") and not url.endswith("/")
                        else url
                    )
                except CaltechProfileRedirect as move:
                    # Only the original campus link identifies the appointment.
                    # The destination needs its own robots check and name match.
                    body = read(move.target)
                except ValueError as exc:
                    if (
                        str(exc) not in ("HTTP 301", "HTTP 308")
                        or url.endswith("/")
                        or k in ("vanderbilt", "rockefeller")
                    ):
                        raise
                    body = read(url + "/")
                tmp = dest.with_suffix(".tmp")
                tmp.write_bytes(body)
                tmp.replace(dest)
            except (RequestException, ValueError) as ex:
                with (folder / "errors.log").open("a", encoding="utf8") as f:
                    print(dest.stem, str(ex)[:160], file=f)
                if str(ex) in ("HTTP 403", "HTTP 429", "upstream requested pause"):
                    stop.write_text(str(ex), encoding="utf8")
                    break
                if readers[host] is None:
                    break
    finally:
        for reader in readers.values():
            if reader:
                reader.session.close()
    print(k, len(list(folder.glob("*.html"))), flush=True)


# department/program, heading, job, research blocks, individual publication nodes
CONFIG = {
    "bcm": (
        "Genetics & Genomics Program",
        "h1.user-page--title",
        "h1 + h2",
        'h2:-soup-contains("Professional Statement") + div',
        ".publication-item",
    ),
    "berkeley": (
        "Molecular and Cell Biology",
        "#main-title",
        "#block-system-main p b",
        None,
        None,
    ),
    "caltech": (
        "Biology and Biological Engineering",
        "h1.person-page-header-block__title",
        ".person-page-header-block__job-title",
        '.person-page2__field[class*="field__research"] .person-page2__field-data',
        '[id^="publications-"] li',
    ),
    "cmu": (
        "Biological Sciences",
        "#content h1",
        "#content h2",
        "#research p",
        "#publications li",
    ),
    "cornell": (
        "Molecular Biology and Genetics",
        "main h1",
        "p.subhead",
        "#about p, #research p, .field--name-field-research-interests p",
        None,
    ),
    "duke": (
        "Biology",
        "h1",
        ".sub-h1",
        ".section-overview .excerpt",
        'a[href^="/publication/"]:not([href*="#"])',
    ),
    "harvard": ("Molecular and Cellular Biology", "h1.title", ".subtitle", None, None),
    "illinois": (
        "Molecular and Cellular Biology",
        "ilw-content h1,main h1",
        '[class*="dircore-title"]',
        'h2.profile-label:-soup-contains("Research") + div p, h2.profile-label:-soup-contains("Biography") + div p',
        ".publications-listing li",
    ),
    "rockefeller": (
        "Heads of Laboratories",
        ".ru-page-header__title h2",
        ".ru-page-header__subtitle h3",
        ".ru-intro",
        None,
    ),
    "ucla": (
        "Molecular, Cell and Developmental Biology",
        "h1",
        ".right-col > h2",
        '.faculty-section h2:-soup-contains("Research") + div p',
        '.faculty-section h2:-soup-contains("Publications") + div li',
    ),
    "unc": (
        "Biology",
        "h1.entry-title",
        ".info em",
        ".entry-content > div:not(.people-bio) > p",
        None,
    ),
    "utsw": (
        "Cell Biology",
        "#faculty_name",
        ".card__content p.h4",
        '.accordion-title:-soup-contains("Research Interest") + div li, .accordion-title:-soup-contains("Biography") + div p',
        "dt.pub-heading",
    ),
    "uw": (
        "Biology",
        "main h1,.hero__content-inner h1",
        ".field-name-field-job-title",
        ".field-name-field-biography,.field-name-field-research",
        None,
    ),
    "vanderbilt": (
        "Biological Sciences",
        ".panel-body h1",
        ".panel-body h3",
        '.panel-body > p,.widelinks h4:-soup-contains("Specializations") + p',
        None,
    ),
    "wustl": (
        "Biology",
        "h1",
        ".post-header .title",
        ".post-excerpt p,.post-body .post-content p",
        ".courses-publications li",
    ),
    "yale": (
        "Molecular, Cellular and Developmental Biology",
        "h1",
        ".profile-details-header-info__title",
        ".profile-details-research-section-overview__description p,#about-biography p,main .text p",
        "#research-publications .publication-card__title",
    ),
}
NAMES = {
    "bcm": "Baylor College of Medicine",
    "unc": "University of North Carolina at Chapel Hill",
    "utsw": "UT Southwestern Medical Center",
    "wustl": "Washington University in St. Louis",
    "rockefeller": "The Rockefeller University",
    "vanderbilt": "Vanderbilt University",
}


def text(t):
    return (
        " ".join(t.get_text(" ", strip=True).replace("\u200b", "").split()) if t else ""
    )


def tokens(name):
    name = unicodedata.normalize("NFKD", name.casefold())
    name = "".join(c for c in name if not unicodedata.combining(c))
    name = re.sub(r'\([^)]*\)|"[^"]*"|“[^”]*”', "", name)
    name = re.sub(
        r"\b(ph\.?\s?d|m\.?d|dr\.?p\.?h|d\.?phil|dr|professor|prof|scd|d\.?v\.?m|mph|msc|facmg|jr|iii|ii)\b",
        "",
        name,
    )
    name = name.strip(" ,.")
    if "," in name:
        last, first = name.split(",", 1)
        name = first + " " + last
    return re.findall("[a-z]+", name.replace("’", "").replace("'", ""))


def match(a, b):
    a, b = tokens(a), tokens(b)
    return (
        len(a) >= 2
        and len(b) >= 2
        and a[0] == b[0]
        and a[-1] == b[-1]
        and all(
            x == y or (min(len(x), len(y)) == 1 and x[0] == y[0])
            for x, y in zip(a[1:-1], b[1:-1])
        )
    )


def blocks(k, s, cfg):
    research = s.select(cfg[3]) if cfg[3] else []
    papers = s.select(cfg[4]) if cfg[4] else []
    if k == "yale":
        research = [
            p
            for p in research
            if not p.find_parent(class_="text")
            or text(p.find_previous(["h1", "h2", "h3", "h4"])).lower()
            in (
                "research",
                "research interests",
                "research summary",
                "biography",
                "profile",
                "about",
            )
        ]
    if k == "illinois":
        papers = s.select('h2.profile-label:-soup-contains("Publications") + div p')
    if k == "ucla":
        papers = s.select('.faculty-section h2:-soup-contains("Publications") + div p')
    if k == "cmu":
        for h in s.select("#content h1"):
            if text(h) == "Publications":
                papers = h.parent.select("p,li")
    if k == "wustl":
        papers = s.select('.courses-publications h2:-soup-contains("Publications") ~ p')
    if k == "berkeley":
        section = ""
        for el in s.select(
            "#block-system-main > h3,#block-system-main > p,#block-system-main > ul"
        ):
            if el.name == "h3":
                section = text(el).lower()
            elif "publication" in section:
                papers.extend(el.select("li") or [el])
            elif "research" in section or "projects" in section:
                research.append(el)
    if k == "harvard":
        for p in s.select(".layout__item .content p"):
            h = p.find_previous("h3", class_="title")
            if not h or h.parent not in p.parents:
                continue
            if "publication" in text(h).lower():
                papers.append(p)
            elif text(h) not in ("Courses", "Contact", "Education", "Awards"):
                research.append(p)
    if k == "rockefeller":
        for h in s.select("h3"):
            if "Selected Publications" in text(h):
                papers.extend(h.parent.select("p,li"))
    return research, papers


def publications(row, nodes):
    out = {}
    k = row["school_key"]
    for n in nodes:
        c = text(n)
        if not 12 < len(c) < 1600 or "@" in c:
            continue
        title = c if k in ("utsw", "duke", "yale") else None
        venue = None
        meta = n
        date_text = c
        if k == "utsw":
            desc = n.find_next_sibling()
            date_text = ""
            if desc and desc.name == "dd":
                venue = text(desc.select_one("em")) or None
                date_text = text(desc)
                c += " " + date_text
        elif k == "duke":
            container = n.parent.parent
            date_text = text(container.select_one(":scope > span.y"))
            if text(container.select_one(":scope > .activity")) == "Journal article":
                venue = text(container.select_one(":scope > .activity + span")) or None
        elif k == "yale":
            meta = n.parent.select_one("cite") or n
            c = text(meta)
            date_text = c.partition(title)[2] if meta is not n else ""
        elif k in ("bcm", "illinois"):
            label = text(n.select_one('a[href*="doi.org/"], a[href*="pubmed"]'))
            if len(label) > 15 and not re.search(r"https?://|^10\.|^doi", label, re.I):
                title = label
        if k in ("bcm", "illinois", "rockefeller", "berkeley"):
            journal = n.select_one("em")
            if (
                journal
                and not journal.find_parent("a")
                and re.match(
                    r"^\s*[.,:]?\s*\d{1,4}\b",
                    " ".join(
                        text(v) if v.name else str(v) for v in journal.next_siblings
                    ),
                )
            ):
                venue = text(journal).rstrip(".") or None
        if venue and (len(venue) > 160 or not re.search("[a-zA-Z]", venue)):
            venue = None
        links = " ".join(a["href"] for a in meta.select("a[href]"))
        pm = re.search(
            r"(?:pubmed\.ncbi\.nlm\.nih\.gov/|/pubmed(?:/|\?term=)|PMID\s*:?\s*)(\d{5,9})\b",
            links + " " + c,
            re.I,
        )
        doi = re.search(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", links + " " + c, re.I)
        pm = pm[1] if pm else None
        doi = doi[0].rstrip(".,;)").lower() if doi else None
        year = re.search(
            r"\b(19[6-9]\d|20\d\d)\b",
            re.sub(r"https?://\S+|10\.\d{4,9}/\S+", "", date_text),
        )
        if not (pm or doi or title or (year and len(c) > 60)):
            continue
        uid = (
            "pmid:" + pm
            if pm
            else "doi:" + doi
            if doi
            else "local:" + hashlib.sha256(c.encode()).hexdigest()[:24]
        )
        out[uid] = dict(
            faculty_id=row["id"],
            work_id=uid,
            title=title,
            year=int(year[0]) if year else None,
            venue=venue,
            pmid=pm,
            doi=doi,
            citation=c,
            source=row["official_profile"],
            attribution="listed_on_official_profile",
            sections=["Profile publications"],
            url=f"https://pubmed.ncbi.nlm.nih.gov/{pm}/"
            if pm
            else "https://doi.org/" + doi
            if doi
            else None,
        )
    row["publication_summary"]["listed_count"] = len(out) or None
    return list(out.values())


def is_lab(url, label):
    if (
        not url
        or not url.startswith("https://")
        or not urlsplit(url).hostname
        or urlsplit(url).username
    ):
        return False
    if re.search(
        r"youtube|youtu\.be|directory|fellowship|\.pdf|\.docx?|/news/|/publications|/people/|linkedin|twitter",
        url,
        re.I,
    ):
        return False
    return bool(
        len(label) < 65
        and re.search(r"\blab(?:oratory)?\b", label, re.I)
        and not re.search(
            "former|directory|member|video|tour|safety|rotation|jobs", label, re.I
        )
    )


def appointment(r, names, day, title, status):
    k = r["school_key"]
    cfg = CONFIG[k]
    url, source = r["official_profile"], r["source"]
    school = names[k]
    row = dict(
        id=k + "-bio-" + hashlib.sha256(f"{k}|bio|{url}".encode()).hexdigest()[:20],
        name=r["name"],
        school_key=k,
        school=school,
        as_of=day,
        official_profile=url,
        discipline_codes=["bio"],
        department=cfg[0],
        country="US",
        title=title,
        role_group=classify_role(title),
        scope_basis="official_directory_or_program",
        roster_sources=[source],
        profile_status=status,
        official_topics=[],
        subfields=[],
        research_statements=[],
        group=dict(links={}, lab_sources=[]),
        publication_summary=dict(scope="profile_selection" if status == "read" else "directory_only", listed_count=None),
        current_appointment=dict(
            as_of=day,
            source=source if title == r.get("listing_detail") else url,
            title=title,
            school=school,
            method="faculty_directory",
            status="listed",
        ),
    )
    for t in r["directory_tags"]:
        topic(row, t, source)
    return row


def parse(r, file, names):
    k = r["school_key"]
    cfg = CONFIG[k]
    url = r["official_profile"]
    source = r["source"]
    s = BeautifulSoup(file.read_bytes(), "lxml", from_encoding="utf8")
    heading = text(s.select_one(cfg[1]))
    if not heading and k == "caltech":
        heading = text(s.title).split(" - ")[0]
    if not match(r["name"], heading):
        return None, [], heading
    day = datetime.fromtimestamp(file.stat().st_mtime, timezone.utc).date().isoformat()
    title = text(s.select_one(cfg[2]))
    if (
        not title
        or len(title) > 255
        or "@" in title
        or not re.search(
            "professor|instructor|director|scientist|lecturer|faculty|fellow|chair|research|dean|emerit",
            title,
            re.I,
        )
    ):
        title = r.get("listing_detail")
    row = appointment(r, names, day, title, "read")
    if k == "illinois":
        for tag in s.select(
            '.field-name-field-dircore-research-areas a[href^="/research/areas/"]'
        ):
            topic(row, text(tag), url)
    if r.get("directory_summary"):
        statement(row, r["directory_summary"], source)
    if is_lab(r.get("lab_url"), "Lab"):
        laboratory(row, r["lab_url"], source)
    for img in (s.select_one("main") or s).select("img[alt][src]"):
        name = re.sub(r"^(?:photo|portrait|headshot) of ", "", img["alt"], flags=re.I)
        pic = urljoin(url, img["src"])
        if (
            match(r["name"], name)
            and pic.startswith("https://")
            and urlsplit(pic).netloc == urlsplit(url).netloc
        ):
            row["portrait"] = {"url": pic, "source": url}
            break
    research, papers = blocks(k, s, cfg)
    for node in research:
        v = text(node)
        if (
            len(v) > 12
            and "@" not in v
            and not re.search(
                r"PMID|doi.org/|copyright|all rights reserved|download curriculum vitae|^(?:disease )?research (topics|interests)$",
                v,
                re.I,
            )
        ):
            statement(row, v, url)
    for a in (s.select_one("main") or s).select('a[href^="https://"]'):
        if is_lab(a["href"], text(a)) and not a.find_parent(
            ["nav", "footer", "header"]
        ):
            laboratory(row, a["href"], url)
    annotate(row)
    row.pop("program_id", None)
    return row, publications(row, papers), heading


def export(folder, items):
    folder.mkdir(parents=True, exist_ok=True)
    for key, data in items.items():
        tmp = folder / (key + ".tmp")
        tmp.write_text(
            "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in data),
            encoding="utf8",
        )
        tmp.replace(folder / (key + ".jsonl"))


def evaluate(k, items, cache, dest, names, *, online=False):
    rows = []
    papers = []
    issues = []
    for r in items:
        f = cache / (r["directory_id"] + ".html")
        row, ps, h = parse(r, f, names) if f.exists() else (None, [], "")
        if not row:
            issues.append(
                dict(
                    id=r["directory_id"],
                    reason="identity" if f.exists() else "unavailable",
                    heading=h[:120],
                )
            )
            continue
        rows.append(row)
        papers.extend(ps)
    if k == "ucla":
        ucla.supplement(rows, cache, tokens, online=online)
    verify(rows, papers)
    export(dest / k, dict(faculty=rows, publications=papers, issues=issues))
    return counts_for(
        rows,
        papers,
        len(items),
        len(items) - sum(x["reason"] == "unavailable" for x in issues),
    )


def counts_for(rows, papers, n, downloaded):
    """Each field counts distinct appointments, including for work metadata."""
    counts = dict(
        requested=n,
        downloaded=downloaded,
        matched=len(rows),
    )
    for field in [
        "name",
        "school",
        "official_profile",
        "department",
        "title",
        "research_statements",
        "official_topics",
        *FACETS,
        "lab_url",
        "portrait",
    ]:
        counts[field] = sum(bool(r.get(field)) for r in rows)
    counts["research_any"] = sum(
        bool(r["research_statements"] or r["official_topics"]) for r in rows
    )
    for key in ["work_id", "title", "doi", "pmid", "year", "venue"]:
        counts["paper_" + key] = len({p["faculty_id"] for p in papers if p.get(key)})
    return counts


def report(dest, stats):
    total = {
        key: sum(c[key] for c in stats.values()) for key in next(iter(stats.values()))
    }
    with (dest / "coverage.csv").open("w", encoding="utf-8-sig", newline="") as out:
        w = csv.writer(out)
        w.writerow(
            ["school_key", "requested", "eligible"]
            + [x for x in total if x != "requested"]
        )
        for k, c in list(stats.items()) + [("TOTAL", total)]:
            w.writerow(
                [k, c["requested"], passed(c) if k != "TOTAL" else ""]
                + [
                    f"{c[x] / c['requested']:.2%}" if c["requested"] else ""
                    for x in c
                    if x != "requested"
                ]
            )
    (dest / "counts.json").write_text(
        json.dumps(dict(stats, TOTAL=total), indent=2), encoding="utf8"
    )
    manifest = {
        "schema": "biology-v3",
        "discipline": "bio",
        "stage": dest.name,
        "observed_on": datetime.now(timezone(timedelta(hours=8))).date().isoformat(),
        "schools": sorted(stats),
        "counts": dict(stats, TOTAL=total),
    }
    (dest / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(dest, total, flush=True)


def checked_sample(batch, keys):
    """Separate, conditional field coverage. Never use this for the full-run gate."""
    out = batch / "checked_sample"
    out.mkdir(exist_ok=True)
    stats = {}
    for k in keys:
        folder = batch / "full" / k
        rows = list(
            map(
                json.loads,
                (folder / "faculty.jsonl").read_text(encoding="utf8").splitlines()[:20],
            )
        )
        ids = {r["id"] for r in rows}
        with (folder / "publications.jsonl").open(encoding="utf8") as f:
            works = [p for p in map(json.loads, f) if p["faculty_id"] in ids]
        stats[k] = counts_for(rows, works, len(rows), len(rows))
    if stats:
        report(out, stats)


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--directory",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "faculty_data/biology/directory",
    )
    parser.add_argument(
        "--batch",
        type=Path,
        default=output_root() / datetime.now().strftime("%Y%m%d-%H%M%S"),
    )
    parser.add_argument(
        "--full", action="store_true", help="continue eligible schools after pilot"
    )
    parser.add_argument("--offline", action="store_true")
    parser.add_argument(
        "--schools", nargs="+", choices=sorted(CONFIG), default=sorted(CONFIG)
    )
    args = parser.parse_args()
    args.directory = args.directory.resolve()
    print(args.batch, flush=True)
    names = {
        k: r["name"]
        for k, r in json.loads(
            (Path(__file__).resolve().parents[1] / "school_sources.json").read_text(
                encoding="utf8"
            )
        ).items()
    }
    names.update(NAMES)
    missing = [
        k for k in args.schools if not (args.directory / (k + ".jsonl")).is_file()
    ]
    if missing:
        print("Missing directories:", ", ".join(missing), flush=True)
    groups = {
        k: candidates(args.directory, k) for k in args.schools if k not in missing
    }
    if not groups:
        parser.error("Run python -m biology.directory_index and pass --directory PATH")

    def process(k, stage):
        cache = args.batch / "cache" / k
        data = groups[k]
        if stage == "pilot":
            data = data[:20]
        if not args.offline:
            fetch(k, data, cache)
        stat = evaluate(k, data, cache, args.batch / stage, names, online=not args.offline)
        print(
            stage,
            k,
            stat["matched"],
            stat["title"],
            stat["research_any"],
            passed(stat),
            flush=True,
        )
        return stat

    with ThreadPoolExecutor(12 if not args.offline else 2) as pool:
        for stage in ["pilot", "full"] if args.full else ["pilot"]:
            jobs = {k: pool.submit(process, k, stage) for k in groups}
            if not jobs:
                break
            stats = {k: v.result() for k, v in jobs.items()}
            report(args.batch / stage, stats)
            if stage == "full":
                checked_sample(args.batch, groups)
            groups = {k: g for k, g in groups.items() if passed(stats[k])}


if __name__ == "__main__":
    run()
