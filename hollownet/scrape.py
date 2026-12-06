"""Crawler: follow every same-site link a set number of clicks deep and save a pack.

Needs the optional dependency: pip install playwright, then
`playwright install chromium`. Run this on a machine with internet access and
copy the packs folder to the offline service.

Each page is saved as a static snapshot of the rendered document. Scripts are
removed, so the page looks the same offline and never calls home. Styles,
images, and fonts are saved at their original URLs. With media on, video and
audio files are saved too.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import ipaddress
import json
import re
import shutil
import socket
import time
import urllib.robotparser
from collections import deque
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlsplit

from .packs import key_of
from .pki import site_of, valid_host

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
DEFAULT_EXCLUDE = r"(porn|xxx|xvideos|xnxx|xhamster|sex|adult|hentai|escort|casino|bet\d|betting|poker|slots)"
MAX_ASSET = 12 * 1024 * 1024
MAX_PACK = 300 * 1024 * 1024
MIN_PAGE_BYTES = 4000
MIN_PAGE_LINKS = 3
KEEP_TYPES = ("text/css", "image/", "font/", "application/font", "application/vnd.ms-fontobject",
              "application/x-font", "image/svg+xml")
MEDIA_TYPES = ("video/", "audio/")
MEDIA_PER_PAGE = 6
DEFAULT_SCROLL = 30000

# Runs in the page. Freezes the rendered document into static HTML.
SNAPSHOT_JS = r"""
async (maxScroll) => {
  // Scroll to the bottom so lazy content loads. Pages that grow while scrolling
  // are followed until they stop growing or reach the height cap.
  const height = () => Math.max(document.body ? document.body.scrollHeight : 0, document.documentElement.scrollHeight);
  let y = 0, stalls = 0;
  while (y < maxScroll && stalls < 3) {
    const limit = Math.min(height(), maxScroll);
    if (y >= limit) {
      await new Promise(r => setTimeout(r, 500));
      if (Math.min(height(), maxScroll) <= limit) stalls += 1; else stalls = 0;
      continue;
    }
    y = Math.min(y + 700, limit);
    window.scrollTo(0, y);
    await new Promise(r => setTimeout(r, 120));
  }
  const scrolled = y;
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
  // Media elements keep working offline only with absolute sources and no script.
  const media = [];
  for (const el of document.querySelectorAll('video, audio, video source, audio source')) {
    const src = el.currentSrc || el.src;
    if (src && src.startsWith('http')) { media.push(src); if (el.hasAttribute('src')) el.setAttribute('src', src); }
    if (el.poster) el.setAttribute('poster', el.poster);
    if (el.tagName === 'VIDEO' || el.tagName === 'AUDIO') { el.setAttribute('controls', ''); el.removeAttribute('autoplay'); el.setAttribute('preload', 'metadata'); }
  }
  return {html: '<!doctype html>\n' + document.documentElement.outerHTML, links, media, scrolled, title: document.title};
}
"""


SKIP_PATH = re.compile(r"(login|signin|sign-in|signup|register|account|logout|cart|checkout|auth)", re.I)
SKIP_EXT = (".pdf", ".zip", ".gz", ".tgz", ".exe", ".dmg", ".msi", ".pkg", ".deb", ".rpm", ".iso", ".apk",
            ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".mp4", ".webm", ".mov", ".mp3", ".wav",
            ".xml", ".rss", ".json", ".css", ".js", ".woff", ".woff2", ".ttf", ".doc", ".docx", ".xls", ".xlsx",
            ".ppt", ".pptx", ".csv", ".txt")
MAX_QUERY_VARIANTS = 3   # per path, so calendars and filters cannot grow without end


def crawlable(links: list[str], site: str, robots=None, query_counts: dict | None = None) -> list[str]:
    """Filter a page's links down to same-site pages worth visiting, in page order."""
    out, local = [], set()
    query_counts = query_counts if query_counts is not None else {}
    for link in links:
        link = urldefrag(link)[0]
        parts = urlsplit(link)
        if parts.scheme != "https" or site_of(parts.hostname or "") != site:
            continue
        if len(link) > 300 or SKIP_PATH.search(parts.path) or parts.path.lower().endswith(SKIP_EXT):
            continue
        key = key_of(link)
        if key in local:
            continue
        if parts.query:
            path_key = key.split("?", 1)[0]
            if query_counts.get(path_key, 0) >= MAX_QUERY_VARIANTS:
                continue
            query_counts[path_key] = query_counts.get(path_key, 0) + 1
        if robots and not robots.can_fetch("*", link):
            continue
        local.add(key)
        out.append(link)
    return out


def _robots(domain: str):
    parser = urllib.robotparser.RobotFileParser(f"https://{domain}/robots.txt")
    try:
        parser.read()
        return parser
    except Exception:
        return None


class Budget:
    """Total storage shared by every site of one crawl. Zero means no limit."""

    def __init__(self, limit_bytes: int = 0, used: int = 0):
        self.limit, self.used = limit_bytes, used

    def add(self, size: int) -> None:
        self.used += size

    @property
    def exhausted(self) -> bool:
        return bool(self.limit) and self.used >= self.limit


def folder_bytes(folder: Path) -> int:
    return sum(f.stat().st_size for f in Path(folder).rglob("*") if f.is_file()) if Path(folder).is_dir() else 0


async def _is_public(host: str) -> bool:
    """True when every address of the host is a public one."""
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    try:
        infos = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, None), 5)
    except Exception:
        return False
    return bool(infos) and all(ipaddress.ip_address(info[4][0]).is_global for info in infos)


async def _addresses(hosts: set[str]) -> dict:
    """Public IPv4 addresses the real hosts resolve to, for a lifelike address plan."""
    loop = asyncio.get_running_loop()
    found = {}
    for host in sorted(hosts):
        try:
            infos = await asyncio.wait_for(loop.getaddrinfo(host, 443, family=socket.AF_INET, type=socket.SOCK_STREAM), 5)
            addresses = sorted({info[4][0] for info in infos})
            if addresses and ipaddress.ip_address(addresses[0]).is_global:
                found[host] = addresses[:4]
        except Exception:
            continue
    return found


async def scrape_site(browser, domain: str, out_dir: Path, depth: int = 1, max_pages: int = 4,
                      max_site_bytes: int = MAX_PACK, budget: Budget | None = None, site_seconds: int = 1200,
                      delay: float = 0.5, respect_robots: bool = True, insecure: bool = False,
                      port: int = 443, media: bool = False, max_asset_bytes: int = MAX_ASSET,
                      max_scroll: int = DEFAULT_SCROLL, allow_private: bool = False,
                      start_url: str | None = None) -> dict:
    """Crawl one site breadth-first: follow every same-site link down to `depth` clicks.

    Stops at the first cap reached: depth, pages, site storage, total storage, or time.
    """
    if not valid_host(domain):
        return {"domain": str(domain)[:80], "pages": 0, "error": "not a host name"}
    site = site_of(domain)
    folder = (out_dir / site).resolve()
    if folder.parent != out_dir.resolve():
        return {"domain": domain, "pages": 0, "error": "unsafe pack folder"}
    blobs = folder / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    budget = budget or Budget()
    entries, redirects, total = {}, {}, 0
    robots = await asyncio.to_thread(_robots, domain) if respect_robots else None
    context = await browser.new_context(user_agent=USER_AGENT, viewport={"width": 1366, "height": 900},
                                        locale="en-US", service_workers="block",
                                        ignore_https_errors=insecure)
    responses = []
    context.on("response", lambda r: responses.append(r))
    if not allow_private:
        # A hostile page must not reach services on the crawl machine's own network.
        verdicts: dict[str, bool] = {}

        async def guard(route):
            host = urlsplit(route.request.url).hostname or ""
            if host not in verdicts:
                verdicts[host] = await _is_public(host)
            if verdicts[host]:
                await route.continue_()
            else:
                await route.abort("blockedbyclient")

        await context.route(re.compile(r"^https?://"), guard)
    page = await context.new_page()
    result = {"domain": domain, "site": site, "pages": 0, "assets": 0, "bytes": 0, "depth": 0,
              "media": 0, "scrolled": 0, "stopped": "done", "error": None}
    started = time.monotonic()

    def store(url: str, body: bytes, ctype: str, is_page: bool = False):
        nonlocal total
        digest = hashlib.sha256(body).hexdigest()
        target = blobs / digest
        if not target.exists():
            target.write_bytes(body)
            total += len(body)
            budget.add(len(body))
        entries[key_of(url)] = {"blob": digest, "type": ctype, **({"page": True} if is_page else {})}

    def flush(addresses: dict | None = None):
        page_keys = [k for k, e in entries.items() if e.get("page")]
        if not page_keys:
            return
        manifest = {"site": site, "start": f"https://{page_keys[0]}", "scraped_at": int(time.time()),
                    "mode": "snapshot", "entries": entries, "redirects": redirects,
                    "addresses": addresses or {}}
        temp = folder / "manifest.json.tmp"
        temp.write_text(json.dumps(manifest))
        temp.replace(folder / "manifest.json")

    async def visit(url: str) -> list[str]:
        responses.clear()
        await page.goto(url, wait_until="load", timeout=30000)
        try:
            await page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        snap = await page.evaluate(SNAPSHOT_JS, max_scroll)
        result["scrolled"] = max(result["scrolled"], int(snap.get("scrolled", 0)))
        # Scrolling triggers lazy image and media loads. Let them arrive before we read responses.
        try:
            await page.wait_for_load_state("networkidle", timeout=6000)
        except Exception:
            pass
        wanted_media = list(dict.fromkeys(snap.get("media", [])))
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
                if media and ctype.startswith(MEDIA_TYPES) and response.status in (200, 206):
                    # Players ask for byte ranges, so this body is partial. Fetch the whole file below.
                    wanted_media.append(response.url)
                    continue
                if response.status != 200 or not ctype.startswith(KEEP_TYPES):
                    continue
                if key_of(response.url) in entries or total > max_site_bytes or budget.exhausted:
                    continue
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > max_asset_bytes:
                    continue  # never pull an oversized body into memory
                body = await response.body()
                if 0 < len(body) <= max_asset_bytes:
                    store(response.url, body, ctype)
            except Exception:
                continue
        if media:
            for src in list(dict.fromkeys(wanted_media))[:MEDIA_PER_PAGE]:
                if key_of(src) in entries or total > max_site_bytes or budget.exhausted:
                    continue
                try:
                    # Streams (HLS, DASH, blob sources) have no single file and are skipped.
                    if not allow_private and not await _is_public(urlsplit(src).hostname or ""):
                        continue
                    # No redirects: a redirect could point the downloader at a private address.
                    reply = await context.request.get(src, timeout=90000, max_redirects=0)
                    ctype = reply.headers.get("content-type", "")
                    size = int(reply.headers.get("content-length") or 0)
                    if reply.status == 200 and ctype.startswith(MEDIA_TYPES) and 0 < size <= max_asset_bytes:
                        body = await reply.body()
                        if 0 < len(body) <= max_asset_bytes:
                            store(src, body, ctype)
                            result["media"] += 1
                    await reply.dispose()
                except Exception:
                    continue
        result["pages"] += 1
        return snap["links"]

    try:
        if start_url:
            start = start_url if port == 443 else start_url.replace(f"://{domain}/", f"://{domain}:{port}/", 1)
        else:
            start = f"https://{domain}/" if port == 443 else f"https://{domain}:{port}/"
        links = await visit(start)
        first = next(iter(entries.values()))
        if len((blobs / first["blob"]).read_bytes()) < MIN_PAGE_BYTES and len(links) < MIN_PAGE_LINKS:
            # A block page or an empty shell is both short and nearly linkless. A page that
            # clears either bar is a real page worth keeping, even a compact one.
            entries.clear()
            result["pages"] = 0
            raise RuntimeError("blocked or empty start page, no pack kept")
        final_start = page.url
        crawl_site = site_of(urlsplit(final_start).hostname or site)
        if crawl_site != site:
            # The domain forwards to another site. Keep the pack under the name people type.
            redirects[key_of(start)] = final_start
        seen = {key_of(start), key_of(final_start)}
        query_counts: dict = {}
        queue = deque()

        def enqueue(found: list[str], level: int):
            if level > depth:
                return
            for link in crawlable(found, crawl_site, robots, query_counts):
                if key_of(link) not in seen:
                    seen.add(key_of(link))
                    queue.append((link, level))

        enqueue(links, 1)
        while queue:
            if result["pages"] >= max_pages:
                result["stopped"] = "max_pages"
            elif total >= max_site_bytes:
                result["stopped"] = "site_storage"
            elif budget.exhausted:
                result["stopped"] = "total_storage"
            elif time.monotonic() - started > site_seconds:
                result["stopped"] = "time"
            if result["stopped"] != "done":
                break
            url, level = queue.popleft()
            await asyncio.sleep(delay)
            try:
                found = await visit(url)
            except Exception:
                continue
            seen.add(key_of(page.url))
            result["depth"] = max(result["depth"], level)
            enqueue(found, level + 1)
            if result["pages"] % 20 == 0:
                flush()
        result["queued_left"] = len(queue)
    except Exception as error:
        result["error"] = f"{type(error).__name__}: {str(error).splitlines()[0][:160]}"
    finally:
        try:
            await context.close()
        except Exception:
            pass
        page_keys = [k for k, e in entries.items() if e.get("page")]
        if page_keys:
            flush()
        else:
            shutil.rmtree(folder, ignore_errors=True)
        result.update(assets=len(entries) - len(page_keys), bytes=total if page_keys else 0)
    if result["pages"]:
        try:
            flush(await _addresses({k.split("/", 1)[0] for k in entries}))
        except Exception:
            pass
    return result


async def scrape(targets: list[str], out_dir: Path, depth: int = 1, max_pages: int = 4, parallel: int = 4,
                 respect_robots: bool = True, log=print, max_site_bytes: int = MAX_PACK,
                 max_total_bytes: int = 0, site_seconds: int = 1200, delay: float = 0.5, refresh: bool = False,
                 media: bool = False, max_asset_bytes: int = MAX_ASSET, max_scroll: int = DEFAULT_SCROLL,
                 browser_args: list[str] | None = None, executable: str | None = None,
                 insecure: bool = False, port: int = 443, allow_private: bool = False) -> list[dict]:
    """Crawl specific sites or URLs into packs. Each target is a bare domain, a
    host with a path, or a full URL; a path sets where the crawl starts. The last
    five arguments exist for tests against a local server. Sites with a pack are
    skipped unless `refresh` is set, so an interrupted crawl resumes.
    """
    from playwright.async_api import async_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    budget = Budget(max_total_bytes, folder_bytes(out_dir))
    gate = asyncio.Semaphore(parallel)
    results = []
    async with async_playwright() as play:
        browser = await play.chromium.launch(
            executable_path=executable,
            args=["--disable-blink-features=AutomationControlled", *(browser_args or [])])

        async def one(target):
            async with gate:
                resolved = target_of(target)
                if resolved is None:
                    results.append({"domain": str(target)[:80], "pages": 0, "error": "not a host or url"})
                    log(json.dumps(results[-1]), flush=True)
                    return
                domain, start_url = resolved
                existing = out_dir / site_of(domain) / "manifest.json"
                if budget.exhausted:
                    outcome = {"domain": domain, "pages": 0, "skipped": "total_storage"}
                elif existing.exists() and not refresh:
                    outcome = {"domain": domain, "pages": 0, "skipped": "have_pack"}
                else:
                    if existing.exists():
                        shutil.rmtree(existing.parent, ignore_errors=True)
                    try:
                        outcome = await asyncio.wait_for(
                            scrape_site(browser, domain, out_dir, depth, max_pages, max_site_bytes, budget,
                                        site_seconds, delay, respect_robots, insecure, port, media,
                                        max_asset_bytes, max_scroll, allow_private, start_url), site_seconds + 180)
                    except asyncio.TimeoutError:
                        outcome = {"domain": domain, "pages": 0, "error": "timeout"}
                outcome["total_mb"] = round(budget.used / 1e6, 1)
                results.append(outcome)
                log(json.dumps(outcome), flush=True)

        await asyncio.gather(*(one(t) for t in targets))
        await browser.close()
    return results


def target_of(value: str) -> tuple[str, str] | None:
    """Turn a crawl target into (domain, start_url).

    Accepts a bare domain (``example.com``), a host with a path
    (``example.com/help``), or a full URL (``https://example.com/help``). The
    start URL is where the crawl begins; it always stays on that site.
    Returns None for anything that is not a valid host.
    """
    value = value.strip()
    if not value:
        return None
    parsed = urlsplit(value if "//" in value else "//" + value, scheme="https")
    host = (parsed.hostname or "").lower()
    if not host or not valid_host(host):
        return None
    path = parsed.path or "/"
    query = f"?{parsed.query}" if parsed.query else ""
    return host, f"https://{host}{path}{query}"


def targets_from_file(path: Path, exclude: str = DEFAULT_EXCLUDE) -> list[str]:
    """Read specific sites or URLs to crawl, one per line (# starts a comment)."""
    pattern = re.compile(exclude, re.I) if exclude else None
    out = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        target = target_of(line)
        if target and not (pattern and pattern.search(target[0])):
            out.append(line)
    return out


def domains_from(list_file: Path, count: int, exclude: str = DEFAULT_EXCLUDE, skip: int = 0) -> list[str]:
    pattern = re.compile(exclude, re.I) if exclude else None
    with Path(list_file).open() as handle:
        names = [row["domain"] for row in csv.DictReader(handle)]
    names = [n for n in names if valid_host(n) and not (pattern and pattern.search(n))]
    return names[skip: skip + count]
