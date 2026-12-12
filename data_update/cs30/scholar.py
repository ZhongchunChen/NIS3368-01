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
from .net import clean, writejson


def valid_profile_id(value):
    return bool(value and value.upper() != "NOSCHOLARPAGE" and re.fullmatch(r"[a-zA-Z0-9_-]{10,16}", value))


def profile_id(url):
    u = urlsplit(url or "")
    if (
        u.hostname
        not in {
            "scholar.google.com",
            "scholar.google.co.uk",
            "scholar.google.ca",
            "scholar.google.fr",
            "scholar.google.de",
            "scholar.google.com.au",
        }
        or u.path.rstrip("/") != "/citations"
    ):
        return None
    ids = parse_qs(u.query).get("user", [])
    return ids[0] if len(ids) == 1 and valid_profile_id(ids[0]) else None


def address(uid):
    return "https://scholar.google.com/citations?user=" + uid + "&hl=en"


def citation_cell(body, names):
    try:
        doc = html.fromstring(body, parser=html.HTMLParser(encoding="utf-8", recover=True))
    except (ValueError, html.etree.ParserError):
        return None, "unreadable_profile", None
    heading = clean(doc.xpath("string(//*[@id='gsc_prf_in'])"))
    if not heading:
        return None, "no_named_profile", None
    if not key(heading) or key(heading) not in {key(n) for n in names if n}:
        return None, "name_mismatch", heading
    headers = [clean(n.text_content()).casefold() for n in doc.xpath("//*[@id='gsc_rsb_st']//th")]
    if "all" not in headers:
        return None, "all_time_column_missing", heading
    for row in doc.xpath("//*[@id='gsc_rsb_st']//tr"):
        cells = [clean(x.text_content()) for x in row.xpath("./td")]
        if len(cells) >= 2 and cells[0].casefold() == "citations" and headers.index("all") < len(cells):
            value = cells[headers.index("all")].replace(",", "")
            if value.isascii() and value.isdecimal():
                return int(value), "verified", heading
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
    ids = proposed | ({old} if old and (not proposed or gs.get("total_citations") is not None) else set())
    check = {"checked_at": day, "status": "no_identified_profile", "source": gs.get("url")}
    gs["check"] = check
    if not ids and reference:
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
    reply, status = reader.fetch(uid)
    if reply is None:
        check["status"] = status
        return
    number, status, heading = citation_cell(
        reply.body, [p["name"], *p.get("also_listed_as", []), (p.get("csrankings") or {}).get("listed_name")]
    )
    check.update(status=status, profile_name=heading)
    if number is None:
        return
    observation = datetime.fromtimestamp(reply.checked_at, timezone.utc) if reply.checked_at else None
    if observation:
        check["response_checked_at_utc"] = observation.isoformat()
    before = gs.get("total_citations")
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
