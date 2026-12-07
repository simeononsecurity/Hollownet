"""Crawl the simulated web over HTTPS and fail on anything a bot could get stuck on."""
from __future__ import annotations

import http.client
import socket
import ssl
from collections import deque
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []
        self.assets: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        elif tag == "img" and attrs.get("src") and not attrs["src"].startswith("data:"):
            self.assets.append((attrs["src"], "image"))
        elif tag == "script" and attrs.get("src"):
            self.assets.append((attrs["src"], "script"))
        elif tag == "link" and attrs.get("href"):
            # Only links a browser fetches for rendering. Canonical, alternate,
            # and preconnect links are not assets.
            rel = (attrs.get("rel") or "").lower().split()
            if "stylesheet" in rel:
                self.assets.append((attrs["href"], "style"))
            elif "icon" in rel:
                self.assets.append((attrs["href"], "image"))


def fetch(server: str, port: int, context: ssl.SSLContext, url: str, with_location: bool = False,
          dest: str = "document"):
    """GET url, connecting to the given server address with the URL host as server name."""
    parts = urlsplit(url)
    # Connect to the service address while presenting the site name for SNI and Host.
    sock = context.wrap_socket(socket.create_connection((server, port), 10), server_hostname=parts.hostname)
    conn = http.client.HTTPConnection(server, port, timeout=10)
    conn.sock = sock
    serial = sock.getpeercert()["serialNumber"]
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    conn.request("GET", target, headers={"Host": parts.hostname, "User-Agent": "hollownet-audit",
                                         "Sec-Fetch-Dest": dest})
    response = conn.getresponse()
    body = response.read()
    conn.close()
    result = (response.status, response.getheader("Content-Type", ""), body, serial)
    return result + (response.getheader("Location"),) if with_location else result


def audit(server: str, port: int, root_ca: str, start: list[str], max_pages: int = 300,
          min_links: int = 5, check_assets: bool = True) -> dict:
    context = ssl.create_default_context(cafile=root_ca)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    queue, seen, problems = deque(start), set(start), []
    serial_by_site: dict[str, str] = {}
    assets_seen: set[str] = set()
    pages = 0
    while queue and pages < max_pages:
        url = queue.popleft()
        try:
            status, ctype, body, serial, location = fetch(server, port, context, url, with_location=True)
        except (ssl.SSLError, OSError) as error:
            problems.append(f"{url}: {type(error).__name__}: {error}")
            continue
        if status in (301, 302, 303, 307, 308) and location:
            # A redirect is fine when its target is a page. Queue the target.
            target = urljoin(url, location)
            if target.startswith("https://") and target not in seen:
                seen.add(target)
                queue.appendleft(target)
            elif not target.startswith("https://"):
                problems.append(f"{url}: redirect leaves https: {target}")
            continue
        pages += 1
        serial_by_site.setdefault(urlsplit(url).hostname, serial)
        if status != 200 or "text/html" not in ctype:
            problems.append(f"{url}: status {status}, type {ctype}")
            continue
        parser = _Links()
        parser.feed(body.decode("utf-8", "replace"))
        outbound = {urljoin(url, href).split("#")[0] for href in parser.links}
        outbound = {u for u in outbound if u.startswith("https://") and u != url}
        if len(outbound) < min_links:
            problems.append(f"{url}: dead end, {len(outbound)} outbound links")
        if check_assets:
            for src, dest in parser.assets:
                asset = urljoin(url, src)
                if asset in assets_seen or len(assets_seen) > 400:
                    continue
                assets_seen.add(asset)
                try:
                    a_status, a_type, _, _ = fetch(server, port, context, asset, dest=dest)
                    if a_status != 200 or "text/html" in a_type:
                        problems.append(f"{asset}: asset status {a_status}, type {a_type}")
                except (ssl.SSLError, OSError) as error:
                    problems.append(f"{asset}: {type(error).__name__}: {error}")
        for link in sorted(outbound):
            if link not in seen:
                seen.add(link)
                queue.append(link)
    return {"pages": pages, "hosts": len(serial_by_site), "assets": len(assets_seen),
            "distinct_certificates": len(set(serial_by_site.values())),
            "discovered": len(seen), "problems": problems}
