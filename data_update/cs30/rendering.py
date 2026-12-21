"""Bounded JavaScript fallback for public profile shells, no persistent browser data."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from lxml import html

from .net import Reply, atomic, clean, weburl, writejson


def shell_page(reply):
    if not (reply.ok and reply.status in (200, 304) and weburl(reply.url)):
        return False
    body = reply.body
    if b"<script" not in body.lower() or not body.lstrip().startswith(b"<"):
        return False
    if re.search(
        rb"<title[^>]*>\s*(?:just a moment|access denied|captcha|sign in|log in|verify|attention required|request blocked)",
        body,
        re.I,
    ):
        return False
    try:
        page = html.fromstring(body, parser=html.HTMLParser(encoding="utf8", recover=True))
    except (ValueError, html.etree.ParserError):
        return False
    if page.xpath("//input[@type='password']|//iframe[contains(@src,'captcha')]"):
        return False
    for tag in page.xpath("//nav|//script|//style|//noscript|//footer|//header|//svg"):
        if tag is not page:
            tag.drop_tree()
    body_text = clean(" ".join(page.itertext()))
    if len(body_text) > 420:
        return False
    marker = re.search(
        rb"""(?:id=['"](?:root|app|__nuxt|__next|___gatsby)['"]|<app-root|ng-app=|ng-version=|enable javascript|__NEXT_DATA__|type=['"]module['"]|directorytools-)""",
        body,
        re.I,
    )
    return bool(marker or len(body_text) < 80)


def _base(client):
    return client.path / "rendered" / hashlib.sha256(client.run.encode()).hexdigest()[:16]


def _path(base, url):
    return base / (hashlib.sha256(url.encode()).hexdigest() + ".html.gz")


def rendered(client, original):
    if not getattr(client, "rendered_pages", None):
        return original
    item = client.rendered_pages.get(original.url)
    if not (original.ok and item and item.get("status") == "rendered"):
        return original
    try:
        body = gzip.decompress(_path(_base(client), original.url).read_bytes())
        if hashlib.sha256(body).hexdigest() != item.get("digest"):
            return original
    except (OSError, EOFError):
        return original
    return Reply(item["url"], 200, body, checked_at=item["checked_at"])


def candidates(client, urls):
    """Check only successful HTML pages from this run. Don't retry access gates."""
    found = {}
    for url in sorted(set(filter(None, urls))):
        with client.lock:
            row = client.db.execute(
                "select target,digest,code,error,checked_at from pages where key=? and run=?",
                (url, client.run),
            ).fetchone()
        if not row or row[3] or row[2] not in (200, 304) or row[0] in found:
            continue
        body = client._read_body(row[1])
        if not body:
            continue
        reply = Reply(row[0], row[2], body, checked_at=row[4])
        if shell_page(reply):
            found[reply.url] = reply.checked_at
    return found


def safe_request(resource_type, url, host):
    # No logged-in profiles, third-party navigation, media, telemetry or form submission.
    if not weburl(url) or resource_type not in ("document", "script", "xhr", "fetch"):
        return False
    here = urlsplit(url)
    if here.scheme != "https" or here.port not in (443, None):
        return False
    domain = (here.hostname or "").removeprefix("www.")
    host = host.removeprefix("www.")
    if domain == host or domain.endswith("." + host):
        return True
    if resource_type == "script" and domain in {
        "cdn.jsdelivr.net",
        "unpkg.com",
        "cdnjs.cloudflare.com",
        "ajax.googleapis.com",
        "static.parastorage.com",
        "static.wixstatic.com",
    }:
        return True
    return False


async def _load(url, browser, base, timeout):
    from time import time

    host = urlsplit(url).hostname
    ctx = await browser.new_context(service_workers="block", accept_downloads=False)
    gated = False
    try:

        async def route(r):
            req = r.request
            if req.method in ("GET", "HEAD") and safe_request(req.resource_type, req.url, host):
                await r.continue_()
            else:
                await r.abort()

        await ctx.route("**/*", route)
        page = await ctx.new_page()

        def note(response):
            nonlocal gated
            if response.status in (401, 403, 429) and response.request.resource_type in (
                "document",
                "xhr",
                "fetch",
            ):
                gated = True

        page.on("response", note)
        res = await page.goto(url, timeout=timeout, wait_until="domcontentloaded")
        if not res or res.status != 200 or gated:
            return dict(status="http_" + str(res.status) if res and res.status != 200 else "gated")
        try:
            await page.wait_for_function(
                "document.body && document.body.innerText.trim().length > 400", timeout=min(6500, timeout)
            )
        except Exception:
            pass
        await page.wait_for_timeout(400)
        if gated or not safe_request("document", page.url, host):
            return dict(status="gated_or_off_site")
        content = await page.content()
        text = clean(await page.locator("body").inner_text(timeout=2500))
        if len(text) < 80 or re.search(
            "access denied|captcha|verify you are human|sign in to continue|unusual traffic|your request has been blocked",
            text[:600],
            re.I,
        ):
            return dict(status="empty_or_access_gate")
        body = content.encode()
        if len(body) > 10 * 1024**2:
            return dict(status="too_large")
        atomic(_path(base, url), gzip.compress(body, mtime=0))
        return dict(
            status="rendered",
            url=page.url,
            checked_at=time(),
            digest=hashlib.sha256(body).hexdigest(),
            characters=len(text),
        )
    finally:
        await ctx.close()


async def _batch(urls, base, workers, timeout, results):
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        kwargs = {"headless": True, "chromium_sandbox": True}
        proxy = os.getenv("HTTPS_PROXY") or os.getenv("https_proxy")
        if proxy:
            kwargs["proxy"] = {"server": proxy}
        if os.getenv("CS30_CHROMIUM"):
            kwargs["executable_path"] = os.environ["CS30_CHROMIUM"]
        elif (
            not Path(pw.chromium.executable_path).exists()
            and Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome").is_file()
        ):
            kwargs["channel"] = "chrome"
        browser = await pw.chromium.launch(**kwargs)
        slots = asyncio.Semaphore(min(4, workers))
        hosts = {}
        blocked = {
            urlsplit(u).hostname
            for u, r in results.items()
            if r.get("status") in ("http_403", "http_429", "gated")
        }

        async def run(url):
            host = urlsplit(url).hostname
            async with hosts.setdefault(host, asyncio.Semaphore(2)), slots:
                if host in blocked:
                    results[url] = dict(status="host_paused")
                    return
                try:
                    result = await asyncio.wait_for(_load(url, browser, base, timeout), timeout / 1000 + 11)
                    if result["status"] in ("http_429", "http_403", "gated"):
                        blocked.add(host)
                except Exception as exc:
                    result = dict(status="render_error", error=type(exc).__name__)
                results[url] = result
                writejson(base / "results.json", results)
                await asyncio.sleep(0.45)

        try:
            await asyncio.gather(*(run(u) for u in urls))
        finally:
            await browser.close()


def render_shells(client, urls, limit=160, workers=3, timeout_ms=18000):
    base = _base(client)
    journal = base / "results.json"
    reports = json.loads(journal.read_bytes()) if journal.exists() else {}
    eligible = candidates(client, urls)
    targets = [u for u in eligible if u not in reports and u.startswith("https://")][
        : max(0, limit - len(reports))
    ]
    if targets:
        try:
            asyncio.run(_batch(targets, base, workers, timeout_ms, reports))
        except Exception as e:
            for u in targets:
                reports.setdefault(u, {"status": "browser_unavailable", "error": type(e).__name__})
        writejson(journal, reports)
    client.rendered_pages = reports
    return reports
