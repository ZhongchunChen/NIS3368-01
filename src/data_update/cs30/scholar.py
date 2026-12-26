"""Read a named Scholar profile's all-time Citations cell and preserve historical observations."""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from lxml import html

from .alumni import key
from .net import clean, weburl, writejson
from .profile_fields import same_name


def valid_profile_id(value):
    return bool(value and value.upper() != "NOSCHOLARPAGE" and re.fullmatch(r"[a-zA-Z0-9_-]{10,16}", value))


def profile_id(url):
    u = urlsplit(weburl(url) or "")
    if (
        u.hostname
        not in {
            "scholar.google.com",
            "scholar.google.co.uk",
            "scholar.google.ca",
            "scholar.google.fr",
            "scholar.google.de",
            "scholar.google.com.au",
            "scholar.google.com.hk",
            "scholar.google.co.in",
            "scholar.google.co.jp",
            "scholar.google.es",
            "scholar.google.it",
            "scholar.google.nl",
            "scholar.google.com.tw",
        }
        or u.path.rstrip("/") != "/citations"
    ):
        return None
    params = parse_qs(u.query, keep_blank_values=True)
    if "citation_for_view" in params or params.get("view_op", ["list_works"]) != ["list_works"]:
        return None
    ids = params.get("user", [])
    return ids[0] if len(ids) == 1 and valid_profile_id(ids[0]) else None


def address(uid):
    return "https://scholar.google.com/citations?user=" + uid + "&hl=en"


def number_cell(raw):
    s = clean(raw)
    if re.fullmatch(r"[0-9]{1,9}|[0-9]{1,3}(?:[, ][0-9]{3}){1,2}", s):
        return int(re.sub("[ ,]", "", s))


def reported_citations(doc, url):
    """Only a link to a specific author's Scholar profile binds a widget to its metric."""
    reports = []
    for a in doc.xpath("//a[contains(@href, 'scholar.google.')]"):
        uid = profile_id(weburl(url, a.get("href")))
        label = clean(" ".join(a.itertext()))
        if not uid or len(label) > 150:
            continue
        match = re.fullmatch(
            r"(?:(?:google )?scholar\s*[:·-]?\s*)?(?:(?:total )?citations?\s*[:：]?\s*([0-9, ]+)|"
            r"([0-9, ]+)\s*(?:total )?citations)(?:\s+(?:h-index\s*[:：]?\s*\d+|\d+\s*h-index))?",
            label,
            re.I,
        )
        if match and (n := number_cell(match[1] or match[2])) is not None:
            reports.append(dict(kind="linked_scholar_total", id=uid, value=n, quote=label, source=url))
    for el in doc.xpath("//p|//li|//div[not(*)]"):
        line = clean(" ".join(el.itertext()))
        if not re.search("google scholar", line, re.I) or len(line) > 2600:
            continue
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line):
            match = re.search(r"\b(?:over|more than|at least)\s+([\d,]+)\s+citations\b", sentence, re.I)
            if (
                match
                and len(sentence) <= 500
                and "google scholar" in sentence.lower()
                and not re.search(r"\b(?:paper|article|book|project|team|group|lab)\b", sentence, re.I)
                and (n := number_cell(match[1])) is not None
            ):
                reports.append(dict(kind="reported_lower_bound", value=n, quote=sentence, source=url))
    return reports[:5]


def citation_cell(body, names):
    try:
        # Some localized Scholar responses declare ISO-8859-1 instead of UTF-8.
        encoding = (
            "latin1"
            if re.search(rb"charset=[\"']?(?:ISO-8859-1|windows-1252)", body[:4000], re.I)
            else "utf-8"
        )
        doc = html.fromstring(body, parser=html.HTMLParser(encoding=encoding, recover=True))
    except (ValueError, html.etree.ParserError):
        return None, "unreadable_profile", None
    heading = clean(doc.xpath("string(//*[@id='gsc_prf_in'])"))
    if not heading:
        return None, "no_named_profile", None
    if not key(heading) or not any(same_name(heading, n) or key(heading) == key(n) for n in names if n):
        return None, "name_mismatch", heading
    columns = doc.xpath("//*[@id='gsc_rsb_st']//tr[th][1]/*[self::td or self::th]")
    indexes = [
        i
        for i, col in enumerate(columns)
        if clean(col.text_content()).casefold()
        in {"all", "全部", "所有", "总计", "總計", "alle", "tous", "total"}
    ]
    if len(indexes) != 1 or indexes[0] == 0:
        return None, "all_time_column_missing", heading
    for row in doc.xpath("//*[@id='gsc_rsb_st']//tr"):
        cells = [clean(x.text_content()) for x in row.xpath("./td|./th")]
        if len(cells) > indexes[0] and cells[0].casefold() in {
            "citations",
            "引用",
            "引用次数",
            "被引用次数",
            "被引用次數",
            "引用次數",
            "zitate",
            "citas",
        }:
            value = number_cell(cells[indexes[0]])
            if value is not None:
                return value, "verified", heading
    return None, "citation_cell_missing", heading


class ScholarReader:
    def __init__(self, client):
        self.client = client
        self.gate = threading.Semaphore(2)
        self.lock = threading.Lock()
        self.block_reason = ""
        self.denied = 0
        self.pause_file = client.path / "scholar-cooldown.json" if hasattr(client, "path") else None
        if self.pause_file and self.pause_file.exists():
            try:
                if json.loads(self.pause_file.read_text())["until"] > time.time():
                    self.block_reason = "scholar_access_limited"
            except (OSError, ValueError, KeyError):
                pass

    def fetch(self, uid):
        url = address(uid)
        cached = self.client.cached_ok(url) if hasattr(self.client, "cached_ok") else None
        if cached and profile_id(cached.url) == uid and b"gsc_prf_in" in cached.body:
            return cached, "read"
        with self.gate:
            with self.lock:
                if self.block_reason:
                    return None, self.block_reason
            reply = self.client.get(url)
            prefix = reply.body[:60000].lower()
            challenge = (
                "/sorry/" in reply.url
                or b"unusual traffic from your computer" in prefix
                or b'id="gs_captcha"' in prefix
            )
            with self.lock:
                self.denied = self.denied + 1 if reply.status == 403 else 0
                if challenge or reply.status == 429 or self.denied >= 3:
                    self.block_reason = "scholar_access_limited"
                    if self.pause_file:
                        writejson(self.pause_file, {"until": time.time() + 3600, "reason": self.block_reason})
            if challenge:
                return None, "scholar_access_limited"
            if not reply.ok:
                return None, reply.error or "unavailable"
            if profile_id(reply.url) != uid:
                return None, "redirected_to_different_profile"
            return reply, "read"


def update(p, candidates, reader, day, events, *, reference=None):
    gs = p["google_scholar"]
    old = profile_id(gs.get("url"))
    proposed = set(candidates)
    ids = proposed | ({old} if old else set())
    check = {"checked_at": day, "status": "no_identified_profile", "source": gs.get("url")}
    gs["check"] = check
    if reference:
        ids.add(reference["id"])
    if len(ids) != 1:
        if ids:
            check.update(status="conflicting_profile_ids", ids=sorted(ids))
        return
    uid = next(iter(ids))
    url = address(uid)
    check["source"] = url
    if uid != old and candidates.get(uid):
        gs.update(url=url, identity_source=candidates[uid])
    # Let later runs spend scarce requests on missing readings first.
    if gs.get("total_citations") is not None and gs.get("observed_at"):
        try:
            age = (datetime.fromisoformat(day) - datetime.fromisoformat(gs["observed_at"])).days
        except ValueError:
            age = -1
        if 0 <= age < 14 and gs.get("measurement_source") != "linked_profile_widget":
            check["status"] = "recent_reading_retained"
            return
    reports = p.get("refresh", {}).get("citation_reports", [])
    exact = [r for r in reports if r["kind"] == "linked_scholar_total" and r["id"] == uid]
    reply, status = reader.fetch(uid)
    if reply is None:
        check["status"] = status
        if status == "redirected_to_different_profile" and gs.get("total_citations") is None:
            gs.update(url=None, identity_source=None)
        if (
            status != "redirected_to_different_profile"
            and exact
            and exact[0]["observed_at"] >= (gs.get("observed_at") or "")
            and len({r["value"] for r in exact}) == 1
            and candidates.get(uid)
            and (gs.get("total_citations") is None or gs.get("measurement_source") == "linked_profile_widget")
        ):
            report = exact[0]
            before = gs.get("total_citations")
            gs.update(
                total_citations=report["value"],
                observed_at=report["observed_at"],
                measurement_source="linked_profile_widget",
                measurement_evidence=report,
            )
            if before != report["value"]:
                events.append(
                    dict(
                        type="scholar_citations_changed",
                        school=p["school_key"],
                        id=p["id"],
                        name=p["name"],
                        source=report["source"],
                        before=before,
                        after=report["value"],
                    )
                )
        return
    number, status, heading = citation_cell(
        reply.body, [p["name"], *p.get("also_listed_as", []), (p.get("csrankings") or {}).get("listed_name")]
    )
    check.update(status=status, profile_name=heading)
    if number is None:
        if status == "name_mismatch" and gs.get("total_citations") is None and gs.get("url"):
            gs.update(url=None, identity_source=None)
        return
    observation = datetime.fromtimestamp(reply.checked_at, timezone.utc) if reply.checked_at else None
    if observation:
        check["response_checked_at_utc"] = observation.isoformat()
        if gs.get("total_citations") is not None and observation.date().isoformat() < (
            gs.get("observed_at") or ""
        ):
            check["status"] = "older_response_ignored"
            return
    before = gs.get("total_citations")
    gs.pop("measurement_evidence", None)
    gs["measurement_source"] = "scholar_profile"
    reference_source = reference["source"] if reference and uid == reference["id"] else None
    gs.update(
        url=gs.get("url") or url,
        identity_source=gs.get("identity_source") or candidates.get(uid) or reference_source,
        total_citations=number,
        observed_at=observation.date().isoformat() if observation else day,
    )
    check["metric"] = "Citations / All"
    if before != number:
        events.append(
            dict(
                type="scholar_citations_changed",
                school=p["school_key"],
                id=p["id"],
                name=p["name"],
                source=url,
                before=before,
                after=number,
            )
        )
