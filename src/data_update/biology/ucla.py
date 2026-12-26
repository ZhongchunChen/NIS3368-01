"""Fill missing UCLA titles from the campus graduate program, never add people."""
from collections import Counter, defaultdict
import re
from urllib.parse import urljoin

from requests import RequestException

from cs30.net import atomic, soup, txt
from .__main__ import Reader
from .records import classify_role

DIRECTORY = "https://bioscience.ucla.edu/faculty/"
PROFILE = re.compile(r"https://bioscience\.ucla\.edu/people/([a-zA-Z0-9-]+)/")


def first_last(name):
    return (name[0], name[-1]) if len(name) >= 2 else ()


def appointment(page, name, normalize):
    headers = page.select(".bio-info h3")
    if len(headers) != 1:
        return None
    full = tuple(normalize(txt(headers[0])))
    # Both directory entries must agree exactly. Only a unique two-part
    # roster name may be expanded with middle names on the linked profile.
    if full != name and not (len(name) == 2 and first_last(full) == name):
        return None
    titles = set()
    for node in headers[0].find_parent(class_="bio-info").select(".titles .role"):
        title = txt(node.select_one("strong"))
        if not re.fullmatch(r"(?:(?:Assistant|Associate|Distinguished|Full) )?Professor", title):
            continue
        role = re.sub(r"\s+,", ",", txt(node))
        if role == f"{title}, Molecular, Cell and Developmental Biology, University of California Los Angeles":
            titles.add(title)
    return next(iter(titles)) if len(titles) == 1 else None


def supplement(rows, cache, normalize, *, online=False):
    """Require an unambiguous name on both rosters, the profile and the same department."""
    counts = Counter(first_last(normalize(row["name"])) for row in rows)
    missing = {}
    for row in rows:
        name = tuple(normalize(row["name"]))
        if not row["title"] and len(name) >= 2 and counts[first_last(name)] == 1:
            missing[name] = row
    if not missing:
        return
    folder = cache / "graduate-program"
    paused = folder / "paused.txt"
    reader = None

    def read(url, filename):
        nonlocal reader
        file = folder / filename
        if file.exists():
            return soup(file.read_bytes())
        if not online or paused.exists():
            return None
        try:
            if reader is None:
                reader = Reader(DIRECTORY)
            body = reader.get(url)
        except (RequestException, ValueError) as ex:
            if reader is None or reader.blocked or str(ex) in ("HTTP 403", "HTTP 429"):
                atomic(paused, b"graduate program unavailable")
            return None
        atomic(file, body)
        return soup(body)

    try:
        directory = read(DIRECTORY, "directory.html")
        if directory is None:
            return
        links = defaultdict(set)
        campus_counts = Counter()
        for link in directory.select("th.faculty-name a[href]"):
            name = tuple(normalize(txt(link)))
            campus_counts[first_last(name)] += 1
            if name in missing:
                try:
                    links[name].add(urljoin(DIRECTORY, link["href"]))
                except ValueError:
                    continue
        for name, row in missing.items():
            if len(links[name]) != 1 or campus_counts[first_last(name)] != 1:
                continue
            url = next(iter(links[name]))
            match = PROFILE.fullmatch(url)
            if not match:
                continue
            page = read(url, "person-" + match[1] + ".html")
            title = appointment(page, name, normalize) if page else None
            if title:
                row["title"] = title
                row["role_group"] = classify_role(title)
                row["current_appointment"].update(title=title, source=url)
    finally:
        if reader is not None:
            reader.session.close()
