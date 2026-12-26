"""Verify a photo response header without storing or classifying face images."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests

from .net import weburl, writejson


def signature(b):
    if b.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if b.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if b.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    if b[4:8] == b"ftyp" and b[8:12] in (b"avif", b"avis"):
        return "avif"
    return None


def verify_images(people, client, workers=16):
    records = [p for g in people.values() for p in g.values() if p.get("portrait")]
    journal = client.path / ("photo-check-" + hashlib.sha256(client.run.encode()).hexdigest()[:16] + ".json")
    results = json.loads(journal.read_bytes()) if journal.is_file() else {}
    urls = sorted(
        {
            p["portrait"]["url"]
            for p in records
            if p["portrait"]["url"] not in results
            or (
                results[p["portrait"]["url"]]["status"]
                in ("ReadTimeout", "ConnectionError", "ConnectTimeout", "http_502", "http_503")
                and not results[p["portrait"]["url"]].get("retried")
            )
        }
    )
    lock = threading.Lock()
    hosts = defaultdict(threading.Lock)
    stop = set()
    next_allowed = {}
    local = threading.local()

    def check(url):
        if not weburl(url) or not url.startswith("https://"):
            return {"status": "unsupported_url"}
        host = urlsplit(url).hostname
        with lock:
            guard = hosts[host]
        with guard:
            if host in stop:
                return {"status": "host_paused"}
            time.sleep(max(0, next_allowed.get(host, 0) - time.monotonic()))
            next_allowed[host] = time.monotonic() + max(client.gap, 0.35)
            try:
                if not hasattr(local, "session"):
                    local.session = requests.Session()
                here = url
                for _ in range(4):
                    with local.session.get(
                        here,
                        headers={
                            "User-Agent": "AcademicFacultyDirectory/1.0 (portrait availability check)",
                            "Accept": "image/*",
                        },
                        timeout=(6, 18),
                        stream=True,
                        allow_redirects=False,
                    ) as r:
                        if r.is_redirect:
                            here = weburl(here, r.headers.get("Location", ""))
                            if not here or not here.startswith("https://"):
                                return {"status": "invalid_redirect"}
                            continue
                        if r.status_code == 429:
                            stop.add(host)
                        if r.status_code not in (200, 206):
                            return {"status": "http_" + str(r.status_code)}
                        kind = signature(next(r.iter_content(48), b""))
                        typ = r.headers.get("Content-Type", "").split(";")[0][:60]
                        return dict(
                            status="image" if kind else "not_confirmed_image",
                            content_type=typ,
                            format=kind,
                            checked_at_utc=datetime.now(timezone.utc).isoformat(),
                        )
                return {"status": "redirect_limit"}
            except (requests.RequestException, ValueError, OSError) as e:
                return {"status": type(e).__name__}

    # Spread workers across schools rather than occupying them all on one host.
    urls.sort(key=lambda u: hashlib.sha256(u.encode()).digest())
    with ThreadPoolExecutor(max_workers=min(workers, 24)) as pool:
        for i, (url, res) in enumerate(zip(urls, pool.map(check, urls)), 1):
            if url in results:
                res["retried"] = True
            results[url] = res
            if i % 100 == 0:
                writejson(journal, results)
                print("Portraits checked", i, "/", len(urls), flush=True)
    writejson(journal, results)
    for p in records:
        p["portrait_check"] = dict(results[p["portrait"]["url"]], source=p["portrait"]["url"])
    return dict(
        urls=len({p["portrait"]["url"] for p in records}),
        status=dict(Counter(p["portrait_check"]["status"] for p in records)),
    )
