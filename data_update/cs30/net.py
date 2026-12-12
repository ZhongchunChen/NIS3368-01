"""Run-scoped HTTP revalidation and a persistent, content-addressed response cache."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup


def weburl(base, value=None):
    if value is None:
        value, base = base, ""
    if (
        not value
        or not isinstance(value, str)
        or value.startswith(("#", "mailto:", "javascript:", "tel:", "data:"))
    ):
        return None
    try:
        url = urlsplit(urljoin(base, value.strip()))
    except ValueError:
        return None
    host = url.hostname or ""
    if (
        url.scheme not in ("https", "http")
        or "." not in host
        or url.username
        or url.password
        or re.match(r"^\d+\.", host)
        or host.endswith((".local", ".internal", ".localhost"))
    ):
        return None
    return urlunsplit((url.scheme, url.netloc, url.path or "/", url.query, ""))


def soup(b):
    return BeautifulSoup(b, "lxml", from_encoding="utf-8")


def clean(s):
    return " ".join(str(s or "").replace("\xa0", " ").split())


def txt(node):
    return clean(node.get_text(" ", strip=True)) if node else ""


def alltxt(node, sel):
    return [txt(e) for e in node.select(sel) if txt(e)]


def image_url(img, base):
    for attr in ("data-src", "data-lazy-src", "data-original", "data-srcset", "src", "srcset"):
        value = (img.get(attr) or "").strip()
        if attr.endswith("srcset"):
            value = next(iter(value.split(",", 1)[0].split()), "")
        url = weburl(base, value)
        if url and not re.search(
            r"placeholder|default[_.-]?(?:profile|person|avatar)|no[-_]?(?:image|photo|profile)"
            r"|blank\.(?:gif|svg)|/logo|silhouette|fallback|unknown[-_]?person",
            url,
            re.I,
        ):
            return url
    return None


def thumb(card, base):
    img = card.select_one("img") if card else None
    return image_url(img, base) if img is not None else None


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def writejson(path, obj):
    atomic(path, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode())


@dataclass
class Reply:
    url: str
    status: int
    body: bytes
    error: str = ""
    unchanged: bool = False
    checked_at: float | None = None

    @property
    def ok(self):
        return bool(self.body) and not self.error


class Client:
    def __init__(self, cache, run_id, timeout=12, gap=0.22, max_age_seconds=0):
        self.path = Path(cache)
        self.path.mkdir(parents=True, exist_ok=True)
        self.run = run_id
        self.max_age_seconds = max_age_seconds
        self.timeout = timeout
        self.gap = gap
        self.db = sqlite3.connect(self.path / "http.sqlite", check_same_thread=False, timeout=45)
        self.db.execute("pragma journal_mode=wal")
        self.db.execute("pragma synchronous=normal")
        self.db.execute(
            "create table if not exists pages (key text primary key, target text, etag text, modified text, digest text, run text, code integer, error text)"
        )
        if "checked_at" not in {r[1] for r in self.db.execute("pragma table_info(pages)")}:
            self.db.execute("alter table pages add column checked_at real not null default 0")
        self.db.commit()
        self.lock = threading.Lock()
        self.locks = defaultdict(threading.Lock)
        self.gates = defaultdict(lambda: threading.Semaphore(2))
        self.next = {}
        self.limited = {}
        self.local = threading.local()
        self.retried = set()

    def blob(self, digest):
        return self.path / "bodies" / digest[:2] / (digest + ".gz")

    def cached_ok(self, url):
        if not self.max_age_seconds:
            return None
        with self.lock:
            old = self.db.execute(
                "select target,digest,code,error,checked_at from pages where key=?", (url,)
            ).fetchone()
        if not old:
            return None
        target, digest, code, error, when = old
        if (
            error
            or not digest
            or not 0 <= time.time() - when <= self.max_age_seconds
            or not self.blob(digest).is_file()
        ):
            return None
        return Reply(
            target, code, gzip.decompress(self.blob(digest).read_bytes()), unchanged=True, checked_at=when
        )

    def get(self, url, form=None, retry=False):
        url = weburl(url)
        if not url:
            return Reply("", 0, b"", "invalid_url")
        key = url if form is None else url + " POST " + json.dumps(form, sort_keys=True, ensure_ascii=False)
        with self.lock:
            lock = self.locks[key]
        with lock:
            r = self._request(key, url, form)
            if (
                retry
                and r.error
                and (
                    r.status == 0
                    or r.status >= 500
                    or r.error in ("ReadTimeout", "ConnectionError", "ChunkedEncodingError")
                )
                and key not in self.retried
            ):
                self.retried.add(key)
                return self._request(key, url, form, force=True)
            return r

    def _request(self, key, url, form, force=False):
        with self.lock:
            old = self.db.execute(
                "select target,etag,modified,digest,run,code,error,checked_at from pages where key=?", (key,)
            ).fetchone()
        target, etag, modified, digest, previous, code, err, checked_at = old or (url, "", "", "", "", 0, "", 0)
        has = bool(digest and self.blob(digest).exists())
        recent = (
            self.max_age_seconds > 0 and not err and has and 0 <= time.time() - checked_at <= self.max_age_seconds
        )
        if ((self.run == previous and (err or has)) or recent) and not force:
            return Reply(
                target,
                code,
                gzip.decompress(self.blob(digest).read_bytes()) if has and not err else b"",
                err,
                code == 304,
                checked_at,
            )
        head = {
            "User-Agent": "AcademicFacultyDirectory/1.0 (public academic records)",
            "Accept": "text/html,application/json,application/xml,*/*;q=0.8",
        }
        if has and form is None:
            if etag:
                head["If-None-Match"] = etag
            if modified:
                head["If-Modified-Since"] = modified
        host = urlsplit(url).netloc
        if host == "pub.orcid.org":
            head["Accept"] = "application/json"
        with self.lock:
            gate = self.gates[host]
        body = b""
        err = ""
        code = 0
        newdigest = digest
        with gate:
            with self.lock:
                now = time.monotonic()
                start = max(now, self.next.get(host, 0))
                self.next[host] = start + self.gap
                limited = self.limited.get(host, 0) > now
            if limited:
                err = "rate_limited"
                code = 429
            else:
                time.sleep(max(0, start - time.monotonic()))
                try:
                    if not hasattr(self.local, "http"):
                        self.local.http = requests.Session()
                    with self.local.http.request(
                        "GET" if form is None else "POST",
                        url,
                        data=form,
                        headers=head,
                        timeout=(5, self.timeout),
                        stream=True,
                    ) as r:
                        code = r.status_code
                        target = r.url
                        if code == 304 and has:
                            body = gzip.decompress(self.blob(digest).read_bytes())
                        elif code != 200:
                            err = "http_" + str(code)
                        else:
                            buf = bytearray()
                            for part in r.iter_content(65536):
                                buf.extend(part)
                                if len(buf) > 10 * 1024 * 1024:
                                    raise ValueError("body_too_large")
                            body = bytes(buf)
                            prefix = body[:64000].lower()
                            if not body or any(
                                k in prefix
                                for k in (
                                    b"<title>just a moment",
                                    b"<title>access denied",
                                    b"<title>making sure",
                                    b"<title>sign in - google accounts",
                                    b"<title>403 forbidden",
                                )
                            ):
                                err = "empty_or_access_gate"
                                body = b""
                            elif "application/pdf" not in r.headers.get("Content-Type", "") and re.search(
                                rb"<title[^>]*>\s*(?:page not found|404 not found|log in\s*\|)", prefix
                            ):
                                err = "soft_error"
                                body = b""
                            if not err:
                                newdigest = hashlib.sha256(body).hexdigest()
                                dest = self.blob(newdigest)
                                if not dest.exists():
                                    atomic(dest, gzip.compress(body, compresslevel=2, mtime=0))
                                etag = r.headers.get("ETag", "")
                                modified = r.headers.get("Last-Modified", "")
                        if code == 429:
                            retry = r.headers.get("Retry-After", "")
                            secs = int(retry) if retry.isdecimal() else 60
                            with self.lock:
                                self.limited[host] = time.monotonic() + max(15, secs)
                except (requests.RequestException, OSError, ValueError) as exc:
                    err = type(exc).__name__
                    body = b""
        checked_at = time.time()
        with self.lock:
            self.db.execute(
                "insert or replace into pages (key,target,etag,modified,digest,run,code,error,checked_at) values (?,?,?,?,?,?,?,?,?)",
                (key, target, etag, modified, newdigest, self.run, code, err, checked_at),
            )
            self.db.commit()
        return Reply(
            target, code, body, err, code == 304 or bool(has and not err and digest == newdigest), checked_at
        )
