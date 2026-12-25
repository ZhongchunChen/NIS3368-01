"""Official DBLP snapshots are fetched once per revision, with a verified resumable download."""

from __future__ import annotations

import gzip
import hashlib
import html
import json
import os
import re
import shutil
import threading
import time
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from .net import writejson

SOURCE = "https://dblp.org/xml/dblp.xml.gz"


def download(cache):
    cache = Path(cache) / "dblp"
    cache.mkdir(parents=True, exist_ok=True)
    with requests.get(SOURCE + ".md5", timeout=(6, 20)) as response:
        response.raise_for_status()
        match = re.fullmatch(r"([a-fA-F0-9]{32})\s+\*?dblp\.xml\.gz\s*", response.text)
        if not match:
            raise ValueError("Invalid DBLP checksum document")
        expected = match[1].lower()
    meta = cache / "snapshot.json"
    dest = cache / "dblp.xml.gz"
    saved = json.loads(meta.read_text()) if meta.exists() else {}
    if (
        saved.get("md5") == expected
        and dest.exists()
        and saved["bytes"] == dest.stat().st_size
    ):
        return dest, saved
    headers = {"Accept-Encoding": "identity"}
    with requests.head(
        SOURCE, headers=headers, timeout=(6, 25), allow_redirects=True
    ) as r:
        r.raise_for_status()
        size = int(r.headers.get("Content-Length", 0))
        etag = r.headers.get("ETag")
        modified = r.headers.get("Last-Modified")
    parts = cache / ("parts-" + expected)
    parts.mkdir(exist_ok=True)
    tmp = cache / ("snapshot-" + expected + ".tmp")
    block = 1024**2
    local = threading.local()
    sources = [SOURCE]
    if size and etag:
        mirror = "https://dblp.dagstuhl.de/xml/dblp.xml.gz"
        try:
            with requests.get(mirror + ".md5", timeout=(6, 12)) as answer:
                if answer.ok and answer.text.lower().startswith(expected + " "):
                    sources.append(mirror)
        except requests.RequestException:
            pass
    stopped = threading.Event()

    def piece(offset):
        end = min(offset + block, size) - 1
        part = parts / str(offset)
        pend = part.with_suffix(".part")
        if part.exists() and part.stat().st_size == end - offset + 1:
            return part
        if not hasattr(local, "session"):
            local.session = requests.Session()
        for attempt in range(5):
            if stopped.is_set():
                raise RuntimeError(
                    "DBLP download paused; completed segments are retained"
                )
            try:
                start = offset + (pend.stat().st_size if pend.exists() else 0)
                if start > end:
                    start = offset
                h = {**headers, "Range": f"bytes={start}-{end}"}
                if etag:
                    h["If-Range"] = etag
                server = sources[(offset // block + attempt) % len(sources)]
                with local.session.get(
                    server, headers=h, stream=True, timeout=(8, 24)
                ) as response:
                    if response.status_code in (403, 429):
                        stopped.set()
                        raise RuntimeError("DBLP access limited")
                    if response.status_code == 200:
                        raise NotImplementedError("server returned full snapshot")
                    if (
                        response.status_code != 206
                        or response.headers.get("Content-Range")
                        != f"bytes {start}-{end}/{size}"
                    ):
                        raise OSError("DBLP range changed during download")
                    with pend.open("ab" if start > offset else "wb") as f:
                        for data in response.iter_content(2**16):
                            f.write(data)
                if pend.stat().st_size != end - offset + 1:
                    raise OSError("incomplete DBLP range")
                os.replace(pend, part)
                return part
            except (OSError, requests.RequestException):
                if attempt == 4:
                    stopped.set()
                    raise
                time.sleep(2**attempt)

    md5 = hashlib.md5()
    sha = hashlib.sha256()
    total = 0

    def write(f, chunk):
        nonlocal total
        f.write(chunk)
        md5.update(chunk)
        sha.update(chunk)
        total += len(chunk)

    try:
        use_ranges = bool(size and etag)
        if use_ranges:
            try:
                piece(0)
            except NotImplementedError:
                use_ranges = False
        with tmp.open("wb") as f:
            if use_ranges:
                with ThreadPoolExecutor(4 * len(sources)) as ex:
                    for part in ex.map(piece, range(0, size, block)):
                        with part.open("rb") as segment:
                            while data := segment.read(2**20):
                                write(f, data)
            else:
                with requests.get(
                    SOURCE, headers=headers, timeout=(8, 100), stream=True
                ) as response:
                    response.raise_for_status()
                    for data in response.iter_content(2**20):
                        write(f, data)
        if md5.hexdigest() != expected or (size and total != size):
            raise ValueError("DBLP checksum or length mismatch")
        result = dict(
            source=SOURCE,
            checksum_source=SOURCE + ".md5",
            md5=expected,
            sha256=sha.hexdigest(),
            bytes=total,
            last_modified=modified,
            etag=etag,
            verified_sources=sources,
        )
        os.replace(tmp, dest)
        writejson(meta, result)
        shutil.rmtree(parts)
        return dest, result
    finally:
        tmp.unlink(missing_ok=True)


AUTHOR = re.compile(rb"<author(?:\s[^>]*)?>([^<]+)</author>")
KEY = re.compile(rb'\bkey="([^"]+)"')
YEAR = re.compile(rb"<year>(\d{4})</year>")
YEARLY_TYPES = {b"article", b"inproceedings"}


def elements(dump, tags):
    """Read complete top-level DBLP records, bounding memory independently of dump size."""
    start = re.compile(rb"<(" + b"|".join(tags) + rb")(?=[\s>])")
    tail = b""
    with gzip.open(dump, "rb") as stream:
        while block := stream.read(2**20):
            data = tail + block
            pos = 0
            while (m := start.search(data, pos)) is not None:
                tag = m[1]
                end = b"</" + tag + b">"
                stop = data.find(end, m.end())
                if stop < 0:
                    tail = data[m.start() :]
                    break
                after = stop + len(end)
                yield tag, data[m.start() : after]
                pos = after
            else:
                tail = data[max(pos, len(data) - 32) :]
            if len(tail) > 24 * 1024**2:
                raise ValueError("Unexpectedly large or incomplete DBLP record")
    if start.search(tail):
        raise ValueError("Truncated DBLP XML record")


def value(raw):
    return html.unescape(re.sub(rb"<[^>]*>", b"", raw).decode("iso-8859-1")).strip()


def field(raw, name):
    match = re.search(b"<" + name + rb"(?:\s[^>]*)?>(.*?)</" + name + b">", raw, re.S)
    return value(match[1]) if match else ""


def parse_pids(dump, wanted, year):
    ids = {("homepages/" + pid).encode(): pid for pid in wanted}
    aliases = defaultdict(set)
    data = {}
    invalid = set()
    for _, raw in elements(dump, [b"www"]):
        head = raw[: raw.index(b">")]
        m = KEY.search(head)
        if not m or m[1] not in ids:
            continue
        pid = ids[m[1]]
        names = AUTHOR.findall(raw)
        if b"disambiguation" in head or not names:
            invalid.add(pid)
            continue
        data[pid] = {"author_name": value(names[0]), "indexed_total": 0, "works": []}
        for n in names:
            aliases[n].add(pid)
    # A shared author alias can occur on a profile outside the 30-school set.
    # Check the entire author register before using any alias as an exact work attribution.
    for _, raw in elements(dump, [b"www"]):
        head = raw[: raw.index(b">")]
        m = KEY.search(head)
        if not m or not m[1].startswith(b"homepages/") or m[1] in ids:
            continue
        for name in AUTHOR.findall(raw):
            if name in aliases:
                del aliases[name]
    for _, raw in elements(dump, [b"article", b"inproceedings"]):
        hits = set()
        for a in AUTHOR.findall(raw):
            candidates = aliases.get(a)
            if candidates and len(candidates) == 1:
                hits.update(candidates)
        if not hits:
            continue
        head = raw[: raw.index(b">")]
        m = KEY.search(head)
        ym = YEAR.search(raw)
        if (
            not m
            or not ym
            or m[1].startswith(b"journals/corr/")
            or re.search(rb'publtype="[^"]*(?:informal|withdrawn)', head)
        ):
            continue
        y = int(ym[1])
        if not 1900 < y <= year:
            continue
        title = field(raw, b"title").rstrip(".")
        if not title:
            continue
        for pid in hits:
            data[pid]["indexed_total"] += 1
        if y < year - 4:
            continue
        key = m[1].decode("utf-8")
        entry = dict(
            dblp_key=key,
            byline=[value(a) for a in AUTHOR.findall(raw)[:40]],
            year=y,
            title=title,
            venue=field(raw, b"booktitle") or field(raw, b"journal"),
            url=field(raw, b"ee") or "https://dblp.org/rec/" + key,
        )
        for pid in hits:
            data[pid]["works"].append(entry)
    for a in data.values():
        a["works"].sort(
            key=lambda w: (-w["year"], w["title"].casefold(), w["dblp_key"])
        )
    for pid in wanted - set(data):
        data[pid] = {
            "unavailable": "disambiguation" if pid in invalid else "pid_not_in_snapshot"
        }
    return data


def bibliography(
    cache, pids, year, *, people=None, matched=None, current_snapshot=None
):
    from .author_index import records_for
    from .net import atomic

    dump, meta = current_snapshot if current_snapshot is not None else download(cache)
    cache = Path(cache) / "dblp"
    if people and matched is not None:
        matched.update(records_for(people, dump, cache, meta["md5"]))
        pids = set(pids) | {item["pid"] for item in matched.values()}
    file = cache / f"index-v3-{meta['md5']}-{year}.json.gz"
    try:
        prior = json.loads(gzip.decompress(file.read_bytes())) if file.exists() else {}
        if not isinstance(prior, dict):
            prior = {}
    except (ValueError, EOFError, OSError, zlib.error):
        prior = {}
    missing = set(pids) - prior.keys()
    if missing:
        prior.update(parse_pids(dump, missing, year))
        atomic(
            file,
            gzip.compress(
                json.dumps(prior, ensure_ascii=False, separators=(",", ":")).encode(),
                compresslevel=4,
                mtime=0,
            ),
        )
        for stale in cache.glob("index-*.json.gz"):
            if stale != file:
                stale.unlink(missing_ok=True)
    return {pid: prior[pid] for pid in pids}, meta
