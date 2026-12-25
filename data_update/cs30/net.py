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
import zlib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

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
        # Force validation before a malformed port reaches the HTTP worker.
        _ = url.port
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


def usable_photo(url):
    if not weburl(url):
        return False
    # Drupal serves real portraits from /sites/default/files/. Evaluate the
    # file name and explicit placeholder directories, never the word "default" alone.
    path = unquote(urlsplit(url).path).casefold()
    filename = path.rsplit("/", 1)[-1]
    return bool(filename) and not (
        re.search(
            r"/(?:default[_-]images|placeholders?|logos?|icons?|wordmarks?)/", path
        )
        or re.search(
            r"placeholder|(?:^|[-_. ])default(?:[-_. ]|$)|(?:^|[-_. ])no[-_ ]?(?:image|photo|profile(?:[-_ ]?pic(?:ture)?)?|picture|pic)(?:[-_. ]|$)"
            r"|silhouette|fallback|unknown[-_ ]?person|(?:^|[-_. ])(?:logo|blank|spacer|pixel|favicon|sitetitle|transparent)(?:[-_. ]|$)"
            r"|(?:^|[-_. ])(?:facebook|twitter|linkedin|instagram|youtube|orcid|github)(?:[-_. ]|$)",
            filename,
        )
    )


def image_url(img, base):
    for attr in (
        "data-src",
        "data-lazy-src",
        "data-original",
        "data-srcset",
        "data-lazy-srcset",
        "srcset",
        "src",
    ):
        value = (img.get(attr) or "").strip()
        if not value or value.lower().startswith("data:"):
            continue
        options = value.split(",") if attr.endswith("srcset") else [value]
        for option in options:
            path = next(iter(option.split()), "") if attr.endswith("srcset") else option
            url = weburl(base, path)
            if usable_photo(url):
                return url
    return None


def thumb(card, base):
    for img in card.select("picture source, img") if card else []:
        if any(str(img.get(size, "")) in {"0", "1"} for size in ("width", "height")):
            continue
        if url := image_url(img, base):
            return url
    return None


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
        self.retry_delays = (0.5, 1.5, 3.0)
        self.db = sqlite3.connect(
            self.path / "http.sqlite", check_same_thread=False, timeout=45
        )
        self.db.execute("pragma journal_mode=wal")
        self.db.execute("pragma synchronous=normal")
        self.db.execute(
            "create table if not exists pages (key text primary key, target text, etag text, modified text, digest text, run text, code integer, error text)"
        )
        if "checked_at" not in {
            r[1] for r in self.db.execute("pragma table_info(pages)")
        }:
            self.db.execute(
                "alter table pages add column checked_at real not null default 0"
            )
        self.db.commit()
        self.lock = threading.Lock()
        self.locks = defaultdict(threading.Lock)
        self.gates = defaultdict(lambda: threading.Semaphore(2))
        self.next = {}
        self.limited = {}
        self.local = threading.local()
        self.retried = {
            key
            for (key,) in self.db.execute(
                "select key from pages where run=? and error!=''", (self.run,)
            )
        }
        self.rendered_pages = {}
        self.transport_failures = defaultdict(int)
        self.available_hosts = set()
        for key, code in self.db.execute(
            "select key,code from pages where run=?", (self.run,)
        ):
            host = urlsplit(key.partition(" POST ")[0]).netloc
            if code == 0:
                self.transport_failures[host] += 1
            elif code in (200, 304):
                self.available_hosts.add(host)

    def blob(self, digest):
        return self.path / "bodies" / digest[:2] / (digest + ".gz")

    def _read_body(self, digest):
        if not digest or not re.fullmatch("[a-f0-9]{64}", digest):
            return None
        try:
            with gzip.open(self.blob(digest), "rb") as stream:
                body = stream.read(10 * 1024 * 1024 + 1)
        except (EOFError, OSError, zlib.error):
            return None
        if (
            body
            and len(body) <= 10 * 1024 * 1024
            and hashlib.sha256(body).hexdigest() == digest
        ):
            return body
        return None

    def cached_ok(self, url):
        with self.lock:
            old = self.db.execute(
                "select target,digest,code,error,checked_at,run from pages where key=?",
                (url,),
            ).fetchone()
        if not old:
            return None
        target, digest, code, error, when, run = old
        if error or (
            run != self.run
            and (
                not self.max_age_seconds
                or not 0 <= time.time() - when <= self.max_age_seconds
            )
        ):
            return None
        body = self._read_body(digest)
        return (
            Reply(target, code, body, unchanged=True, checked_at=when) if body else None
        )

    def _reset_session(self):
        if hasattr(self.local, "http"):
            try:
                self.local.http.close()
            except OSError:
                pass
            del self.local.http

    def clear_errors(self, urls=None):
        """Drop transient errors from the current run so a recovery pass can re-fetch them."""
        targets = {weburl(u) for u in urls if weburl(u)} if urls is not None else None
        with self.lock:
            rows = self.db.execute(
                "select key,code from pages where run=? and error!=''", (self.run,)
            ).fetchall()
            to_clear = [
                key
                for key, code in rows
                if (code == 0 or code >= 500)
                and (targets is None or key.partition(" POST ")[0] in targets)
            ]
            for key in to_clear:
                self.db.execute("delete from pages where key=? and run=?", (key, self.run))
                self.retried.discard(key)
                host = urlsplit(key.partition(" POST ")[0]).netloc
                if host:
                    self.transport_failures[host] = 0
            if to_clear:
                self.db.commit()

    def _is_transient_error(self, reply):
        if not reply.error or reply.error in ("invalid_url", "host_transport_paused"):
            return False
        return (
            reply.status == 0
            or reply.status >= 500
            or reply.error
            in (
                "ReadTimeout",
                "ConnectionError",
                "ChunkedEncodingError",
                "ProxyError",
                "SSLError",
            )
        )

    def get(self, url, form=None, retry=False):
        url = weburl(url)
        if not url:
            return Reply("", 0, b"", "invalid_url")
        key = (
            url
            if form is None
            else url + " POST " + json.dumps(form, sort_keys=True, ensure_ascii=False)
        )
        with self.lock:
            lock = self.locks[key]
        with lock:
            r = self._request(key, url, form)
            if retry and self._is_transient_error(r) and key not in self.retried:
                self.retried.add(key)
                for delay in self.retry_delays:
                    if delay > 0:
                        time.sleep(delay)
                    r = self._request(key, url, form, force=True)
                    if not self._is_transient_error(r):
                        break
            if self.rendered_pages and form is None:
                from .rendering import rendered

                return rendered(self, r)
            return r

    def _request(self, key, url, form, force=False):
        with self.lock:
            old = self.db.execute(
                "select target,etag,modified,digest,run,code,error,checked_at from pages where key=?",
                (key,),
            ).fetchone()
        target, etag, modified, digest, previous, code, err, checked_at = old or (
            url,
            "",
            "",
            "",
            "",
            0,
            "",
            0,
        )
        # A lost or damaged blob cannot satisfy a 304. Fetch it unconditionally.
        prior_body = self._read_body(digest)
        has = prior_body is not None
        recent = (
            self.max_age_seconds > 0
            and not err
            and has
            and 0 <= time.time() - checked_at <= self.max_age_seconds
        )
        if ((self.run == previous and (err or has)) or recent) and not force:
            return Reply(
                target,
                code,
                prior_body if has and not err else b"",
                err,
                code == 304,
                checked_at,
            )
        head = {
            "User-Agent": "AcademicFacultyDirectory/1.0 (public academic records)",
            "Accept": "text/html,application/json,application/xml,*/*;q=0.8",
        }
        if has and not err and form is None:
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
                limited = self.limited.get(host, 0) > now
                unavailable = (
                    self.transport_failures[host] >= 8
                    and host not in self.available_hosts
                )
                start = max(now, self.next.get(host, 0))
                if not limited and not unavailable:
                    self.next[host] = start + (
                        max(1.05, self.gap) if host == "api.crossref.org" else self.gap
                    )
            if unavailable:
                err = "host_transport_paused"
            elif limited:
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
                        timeout=(
                            5,
                            max(50, self.timeout)
                            if host == "coursecatalog.web.cmu.edu"
                            else self.timeout,
                        ),
                        stream=True,
                    ) as r:
                        code = r.status_code
                        target = r.url
                        if (
                            code == 304
                            and has
                            and target == old[0]
                            and ("If-None-Match" in head or "If-Modified-Since" in head)
                        ):
                            body = prior_body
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
                            elif "application/pdf" not in r.headers.get(
                                "Content-Type", ""
                            ) and re.search(
                                rb"<title[^>]*>\s*(?:page not found|404 not found|log in\s*\|)",
                                prefix,
                            ):
                                err = "soft_error"
                                body = b""
                            if not err:
                                newdigest = hashlib.sha256(body).hexdigest()
                                dest = self.blob(newdigest)
                                if (
                                    newdigest != digest or not has
                                ) and not self._read_body(newdigest):
                                    atomic(
                                        dest,
                                        gzip.compress(body, compresslevel=2, mtime=0),
                                    )
                                etag = r.headers.get("ETag", "")
                                modified = r.headers.get("Last-Modified", "")
                        if code == 429:
                            retry = r.headers.get("Retry-After", "")
                            secs = (
                                int(retry)
                                if retry.isdecimal() and len(retry) <= 8
                                else 60
                            )
                            with self.lock:
                                self.limited[host] = time.monotonic() + max(15, secs)
                except (requests.RequestException, OSError, ValueError) as exc:
                    err = type(exc).__name__
                    body = b""
                    self._reset_session()
        checked_at = time.time()
        with self.lock:
            if code in (200, 304) and not err:
                self.available_hosts.add(host)
            elif code == 0 and not unavailable:
                self.transport_failures[host] += 1
            self.db.execute(
                "insert or replace into pages (key,target,etag,modified,digest,run,code,error,checked_at) values (?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    target,
                    etag,
                    modified,
                    newdigest,
                    self.run,
                    code,
                    err,
                    checked_at,
                ),
            )
            self.db.commit()
        return Reply(
            target,
            code,
            body,
            err,
            code == 304 or bool(has and not err and digest == newdigest),
            checked_at,
        )
