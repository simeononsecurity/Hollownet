"""Scraper: render a few pages per site in a headless browser and save a pack.

Needs the optional dependency: pip install playwright, then
`playwright install chromium`. Run this on a machine with internet access and
copy the packs folder to the offline service.

Each page is saved as a static snapshot of the rendered document. Scripts are
removed, so the page looks the same offline and never calls home. Styles,
images, and fonts are saved at their original URLs.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import re
import shutil
import time
import urllib.robotparser
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlsplit

from .packs import key_of
from .pki import site_of

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
DEFAULT_EXCLUDE = r"(porn|xxx|xvideos|xnxx|xhamster|sex|adult|hentai|escort|casino|bet\d|betting|poker|slots)"
MAX_ASSET = 12 * 1024 * 1024
MAX_PACK = 150 * 1024 * 1024
MIN_PAGE_BYTES = 4000
MIN_PAGE_LINKS = 3
KEEP_TYPES = ("text/css", "image/", "font/", "application/font", "application/vnd.ms-fontobject",
              "application/x-font", "image/svg+xml")

# Runs in the page. Freezes the rendered document into static HTML.
SNAPSHOT_JS = r"""
async () => {
  for (let y = 0; y < Math.min(document.body.scrollHeight, 12000); y += 700) {
    window.scrollTo(0, y); await new Promise(r => setTimeout(r, 120));
  }
  window.scrollTo(0, 0); await new Promise(r => setTimeout(r, 300));
  // Styles added through the CSS object model have no text. Write them out.
  for (const sheet of document.styleSheets) {
    const node = sheet.ownerNode;
    if (node && node.tagName === 'STYLE' && !node.textContent.trim()) {
      try { node.textContent = Array.from(sheet.cssRules).map(r => r.cssText).join('\n'); } catch (e) {}
    }
  }
  // Overlays that need a script to dismiss would trap a bot. Remove them.
  const vw = innerWidth, vh = innerHeight;
  for (const el of Array.from(document.querySelectorAll('body *'))) {
    const cs = getComputedStyle(el);
    if (cs.position !== 'fixed' && cs.position !== 'sticky') continue;
    const r = el.getBoundingClientRect();
    const label = (el.id + ' ' + el.className).toString().toLowerCase();
    const consent = /(consent|cookie|gdpr|onetrust|privacy-banner|cmp-|modal|overlay|paywall|interstitial)/.test(label);
    if (consent || (r.width * r.height > vw * vh * 0.3 && cs.position === 'fixed')) el.remove();
  }
  document.documentElement.style.overflow = 'auto'; document.body.style.overflow = 'auto';
  document.querySelectorAll('script, iframe, noscript, object, embed, base, link[rel=preload][as=script], link[rel=modulepreload], link[rel=manifest], meta[http-equiv]').forEach(n => n.remove());
  for (const el of document.querySelectorAll('*')) {
    for (const attr of Array.from(el.attributes)) {
      if (attr.name.startsWith('on') || attr.name === 'integrity' || attr.name === 'nonce') el.removeAttribute(attr.name);
    }
  }
  for (const img of document.querySelectorAll('img')) {
    if (img.currentSrc && !img.getAttribute('src')) img.setAttribute('src', img.currentSrc);
    img.removeAttribute('loading');
  }
  for (const a of document.querySelectorAll('a[href]')) a.setAttribute('href', a.href);
  const links = Array.from(document.querySelectorAll('a[href]')).map(a => a.href);
  return {html: '<!doctype html>\n' + document.documentElement.outerHTML, links, title: document.title};
}
"""


def _pick_pages(start: str, links: list[str], site: str, count: int, robots) -> list[str]:
    """Choose a few same-site pages to visit after the start page."""
    seen, picked = {urldefrag(start)[0].rstrip("/")}, []
    for link in links:
        link = urldefrag(link)[0]
        parts = urlsplit(link)
        if parts.scheme != "https" or site_of(parts.hostname or "") != site:
            continue
        if re.search(r"(login|signin|sign-in|signup|register|account|logout|cart|checkout|auth)", parts.path, re.I):
            continue
        if link.rstrip("/") in seen or len(link) > 200:
            continue
        if robots and not robots.can_fetch("*", link):
            continue
        seen.add(link.rstrip("/"))
        picked.append(link)
    picked.sort(key=lambda u: (u.count("/"), len(u)))
    step = max(1, len(picked) // max(count, 1))
    return picked[::step][:count]


def _robots(domain: str):
    parser = urllib.robotparser.RobotFileParser(f"https://{domain}/robots.txt")
    try:
        parser.read()
        return parser
    except Exception:
        return None


async def scrape_site(browser, domain: str, out_dir: Path, pages: int = 4, respect_robots: bool = True,
                      insecure: bool = False, port: int = 443) -> dict:
    site = site_of(domain)
    folder = out_dir / site
    blobs = folder / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    entries, redirects, total = {}, {}, 0
    robots = await asyncio.to_thread(_robots, domain) if respect_robots else None
    context = await browser.new_context(user_agent=USER_AGENT, viewport={"width": 1366, "height": 900},
                                        locale="en-US", service_workers="block",
                                        ignore_https_errors=insecure)
    responses = []
    context.on("response", lambda r: responses.append(r))
    page = await context.new_page()
    result = {"domain": domain, "site": site, "pages": 0, "assets": 0, "bytes": 0, "error": None}

    def store(url: str, body: bytes, ctype: str, is_page: bool = False):
        nonlocal total
        digest = hashlib.sha256(body).hexdigest()
        (blobs / digest).write_bytes(body)
        entries[key_of(url)] = {"blob": digest, "type": ctype, **({"page": True} if is_page else {})}
        total += len(body)

    async def visit(url: str) -> list[str]:
        responses.clear()
        await page.goto(url, wait_until="load", timeout=30000)
        try:
            await page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        snap = await page.evaluate(SNAPSHOT_JS)
        final = page.url
        store(final, snap["html"].encode(), "text/html; charset=utf-8", is_page=True)
        if key_of(url) != key_of(final):
            redirects[key_of(url)] = final
        for response in list(responses):
            try:
                request = response.request
                if request.method != "GET" or response.url.startswith(("data:", "blob:")):
                    continue
                if 300 <= response.status < 400:
                    location = response.headers.get("location")
                    if location and request.resource_type != "document":
                        redirects[key_of(response.url)] = urljoin(response.url, location)
                    continue
                ctype = response.headers.get("content-type", "application/octet-stream")
                if response.status != 200 or not ctype.startswith(KEEP_TYPES):
                    continue
                if key_of(response.url) in entries or total > MAX_PACK:
                    continue
                body = await response.body()
                if 0 < len(body) <= MAX_ASSET:
                    store(response.url, body, ctype)
            except Exception:
                continue
        result["pages"] += 1
        return snap["links"]

    try:
        start = f"https://{domain}/" if port == 443 else f"https://{domain}:{port}/"
        links = await visit(start)
        first = next(iter(entries.values()))
        if len((blobs / first["blob"]).read_bytes()) < MIN_PAGE_BYTES or len(links) < MIN_PAGE_LINKS:
            # A block page or an empty shell is worse than a generated site. Keep no pack.
            entries.clear()
            result["pages"] = 0
            raise RuntimeError("blocked or empty start page, no pack kept")
        final_start = page.url
        if site_of(urlsplit(final_start).hostname or "") != site:
            # The domain forwards to another site. Keep the pack under the name people type.
            redirects[key_of(start)] = final_start
        for url in _pick_pages(final_start, links, site_of(urlsplit(final_start).hostname or site), pages - 1, robots):
            try:
                await visit(url)
            except Exception:
                continue
    except Exception as error:
        result["error"] = f"{type(error).__name__}: {str(error).splitlines()[0][:160]}"
    finally:
        await context.close()
    page_keys = [k for k, e in entries.items() if e.get("page")]
    if page_keys:
        manifest = {"site": site, "start": f"https://{page_keys[0]}", "scraped_at": int(time.time()),
                    "mode": "snapshot", "entries": entries, "redirects": redirects}
        (folder / "manifest.json").write_text(json.dumps(manifest))
    else:
        shutil.rmtree(folder, ignore_errors=True)
    result.update(assets=len(entries) - len(page_keys), bytes=total if page_keys else 0)
    return result


async def scrape(domains: list[str], out_dir: Path, pages: int = 4, parallel: int = 4,
                 respect_robots: bool = True, log=print, browser_args: list[str] | None = None,
                 executable: str | None = None, insecure: bool = False, port: int = 443) -> list[dict]:
    """Scrape domains into packs. The last four arguments exist for tests against a local server."""
    from playwright.async_api import async_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    gate = asyncio.Semaphore(parallel)
    results = []
    async with async_playwright() as play:
        browser = await play.chromium.launch(
            executable_path=executable,
            args=["--disable-blink-features=AutomationControlled", *(browser_args or [])])

        async def one(domain):
            async with gate:
                try:
                    outcome = await asyncio.wait_for(scrape_site(browser, domain, out_dir, pages, respect_robots, insecure, port), 240)
                except asyncio.TimeoutError:
                    outcome = {"domain": domain, "pages": 0, "error": "timeout"}
                results.append(outcome)
                log(json.dumps(outcome))

        await asyncio.gather(*(one(d) for d in domains))
        await browser.close()
    return results


def domains_from(list_file: Path, count: int, exclude: str = DEFAULT_EXCLUDE, skip: int = 0) -> list[str]:
    pattern = re.compile(exclude, re.I) if exclude else None
    with Path(list_file).open() as handle:
        names = [row["domain"] for row in csv.DictReader(handle)]
    names = [n for n in names if not (pattern and pattern.search(n))]
    return names[skip: skip + count]
