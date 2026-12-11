"""Term and named-list checks for the two departmental recruitment feeds in the baseline."""

from __future__ import annotations

import io
import re

from pypdf import PdfReader

from .evidence import names_for, normname
from .net import soup, txt, weburl

UW = "https://www.cs.washington.edu/academics/graduate/phd-program/phd-admissions/admitting-faculty/"
PR = "https://www.cs.princeton.edu/grad/admissions-requirements"


def named_lists(client):
    feeds = {}
    errors = []
    files = {}
    response = client.get(UW)
    if response.ok:
        page = soup(response.body)
        main = page.select_one("main") or page
        match = re.search(
            r"considering recruiting\s+Ph\.?D\.?\s+students\s+for\s+(Autumn|Fall|Spring)\s+(20\d{2})",
            txt(main),
            re.I,
        )
        names = {normname(txt(e)): txt(e) for e in main.select("h3") if 3 < len(txt(e)) < 90}
        if match and names:
            feeds["uw"] = (int(match[2]), UW, "considering", names, match[0])
    if "uw" not in feeds:
        errors.append(dict(school="uw", source=UW, reason=response.error or "term_or_names_not_read"))
    response = client.get(PR)
    url = PR
    if response.ok:
        s = soup(response.body)
        anchor = next(
            (
                x
                for x in s.select("a[href]")
                if re.search(r"faculty (?:looking for|seeking) (?:new )?Ph\.?D", txt(x), re.I)
            ),
            None,
        )
        if anchor:
            url = weburl(PR, anchor["href"])
            m = re.search(r"/file/d/([A-Za-z0-9_-]+)", url or "")
            urls = (
                [url]
                if not m
                else [
                    "https://drive.google.com/uc?export=download&id=" + m[1],
                    "https://drive.usercontent.google.com/download?id=" + m[1] + "&export=download",
                ]
            )
            url = "https://drive.google.com/file/d/" + m[1] + "/view" if m else url
            for target in urls:
                reply = client.get(target)
                if not reply.ok or not reply.body.startswith(b"%PDF"):
                    continue
                try:
                    content = "\n".join(
                        p.extract_text(extraction_mode="layout") or ""
                        for p in PdfReader(io.BytesIO(reply.body)).pages
                    )
                except Exception:
                    continue
                match = re.search(
                    r"Faculty listed below are looking for students for the\s+(20\d{2})\s*[-–]\s*(20\d{2}) application cycle",
                    content,
                    re.I,
                )
                if not match:
                    continue
                section = re.split(
                    r"(?:faculty listed below are not looking|faculty who are not looking|not looking for (?:new )?students\s*[:.])",
                    content[match.end() :],
                    maxsplit=1,
                    flags=re.I,
                )[0]
                names = {}
                for line in section.splitlines():
                    if re.match(r"^\s*[\uf0b7•●▪]\s+", line):
                        name = re.sub(r"^\s*[\uf0b7•●▪]\s+", "", line).strip()
                        names[normname(name)] = name
                if names:
                    feeds["princeton"] = (int(match[2]), url, "looking", names, match[0])
                    files[f"group-evidence/Princeton-CS-{match[1]}-{match[2][2:]}-PhD.pdf"] = reply.body
                    break
    if "princeton" not in feeds:
        errors.append(dict(school="princeton", source=url, reason="current_named_intake_pdf_not_verified"))
    return feeds, errors, files


def apply_lists(people, feeds, day, events):
    for k, (year, url, status, names, quote) in feeds.items():
        for p in people[k].values():
            notices = p["admissions"]["verified_notices"]
            old = next(
                (
                    n
                    for n in notices
                    if n.get("degree") == "PhD"
                    and n.get("year") == year
                    and (
                        n["source"] == url
                        or (k == "princeton" and n.get("method") == "department_recruitment_list")
                    )
                ),
                None,
            )
            listed = next((names[normname(n)] for n in names_for(p) if normname(n) in names), None)
            if listed:
                if old:
                    old.update(last_confirmed=day, source=url, method="department_recruitment_list")
                    continue
                n = dict(
                    year=year,
                    degree="PhD",
                    status=status,
                    planned_min=None,
                    planned_max=None,
                    source=url,
                    note=quote + " · " + listed,
                    observed_at=day,
                    method="department_recruitment_list",
                )
                notices.append(n)
                events.append(
                    dict(type="recruitment_found", school=k, id=p["id"], name=p["name"], source=url, after=n)
                )
            elif old:
                notices.remove(old)
                p["admissions"].setdefault("past_notices", []).append({**old, "no_longer_listed_on": day})
                events.append(
                    dict(
                        type="no_longer_on_intake_list",
                        school=k,
                        id=p["id"],
                        name=p["name"],
                        source=url,
                        before=old,
                    )
                )
