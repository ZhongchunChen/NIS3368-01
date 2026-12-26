"""Supplement the CSE listing with Michigan's dated institutional appointment register."""

import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree

from .evidence import level
from .faculty import weak

SITEMAP = "https://experts.umich.edu/sitemap.xml"
API = "https://experts.umich.edu/api/users/"
CSE = re.compile(
    r"computer science and engineering|department of electrical engineering and computer science$", re.I
)


def supplement(client, people, references, state, date, workers, *, scan_unseen=True):
    page = client.get(SITEMAP, retry=True)
    summary = {
        "url": SITEMAP,
        "parser": "institutional_appointments",
        "status": page.status,
        "entries": 0,
        "supplemental": True,
    }
    marks = [summary]
    if not page.ok:
        summary["error"] = page.error
        return [], marks
    try:
        urls = [x.text for x in ElementTree.fromstring(page.body).findall(".//{*}loc") if x.text]
    except ElementTree.ParseError:
        summary["error"] = "unreadable_sitemap"
        return [], marks
    profiles = {
        m[1]: (url, m[2].replace("-", " "))
        for url in urls
        if (m := re.fullmatch(r"https://experts\.umich\.edu/(\d+)-([^/?]+)", url))
    }
    if not profiles:
        summary["error"] = "no_researcher_ids"
        return [], marks
    known = set(state.get("michigan_profile_ids", []))
    matches = defaultdict(set)
    for person in people.values():
        for name in [person["name"], *person["also_listed_as"]]:
            matches[weak(name)].add(person["name"])
    for row in references:
        matches[weak(row["name"])].add(re.sub(r" \d{4}$", "", row["name"]))
    prior_ids = {
        i
        for p in people.values()
        for u in [p["current_appointment"]["source"], *(p["person_pages_read"] or [])]
        if (m := re.match(r"https://experts\.umich\.edu/(?:api/users/)?(\d+)", u))
        for i in [m[1]]
    }
    selected = {
        i
        for i, (_, n) in profiles.items()
        if weak(n) in matches or i in prior_ids or (scan_unseen and i not in known)
    }

    def check(i):
        url = API + i
        response = client.get(url, retry=True)
        if not response.ok:
            return i, [], response.error
        try:
            person = json.loads(response.body)
            appointments = person["institutionalAppointments"]
        except (ValueError, KeyError, TypeError):
            return i, [], "missing_appointments"
        name = person.get("firstNameLastName")
        if not name:
            return i, [], "missing_name"
        rows = []
        for ap in appointments:
            title = ap.get("position", "")
            unit = (ap.get("institution") or {}).get("singleLineFormat") or ""
            start = ((ap.get("startDate") or {}).get("dateTime") or "")[:10]
            end = ((ap.get("endDate") or {}).get("dateTime") or "")[:10]
            if not (
                level(title) and CSE.search(unit) and start and start <= date and (not end or date < end)
            ):
                continue
            aliases = matches.get(weak(name), set())
            display = (
                next(iter(aliases))
                if len(aliases) == 1 and any(p["name"] in aliases for p in people.values())
                else name
            )
            rows.append(
                dict(
                    name=display,
                    title=title,
                    roster=url,
                    profile=profiles[i][0],
                    section=unit,
                    topics=[],
                    portrait=None,
                    parser="institutional_appointments",
                    register_name=name,
                    appointment_start_date=start,
                    orcid=(person.get("orcid") or {}).get("value")
                    if isinstance(person.get("orcid"), dict)
                    else None,
                )
            )
        return i, rows, ""

    failed = set()
    found = []
    with ThreadPoolExecutor(min(6, workers)) as ex:
        for i, rows, error in ex.map(check, sorted(selected)):
            if error:
                failed.add(i)
                marks.append(
                    {"url": API + i, "parser": "institutional_appointments", "error": error, "entries": 0}
                )
            found.extend(rows)
    state["michigan_profile_ids"] = sorted((known | set(profiles)) - (failed - known))
    summary.update(
        entries=len(found),
        researcher_ids=len(profiles),
        appointments_queried=len(selected),
        query_failures=len(failed),
    )
    return found, marks
