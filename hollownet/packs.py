"""Mirrored site packs: scraped pages and assets, replayed at their original URLs.

A pack is one folder under the packs directory:

    packs/<site>/manifest.json
    packs/<site>/blobs/<sha256>

The manifest maps "host/path?query" keys to blobs. Assets on other hosts
(content delivery hosts, font hosts) keep their own host names, so a browser
fetches them from the same names the real site uses. Packs hold third-party
content and stay out of the repository.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .pki import site_of

RESCAN_SECONDS = 5
MIN_LINKS = 5
MAX_RANGE = 8 * 1024 * 1024   # largest slice per range request
ASSET_EXTENSIONS = {
    ".js": ("application/javascript", b""), ".mjs": ("application/javascript", b""),
    ".css": ("text/css", b""), ".json": ("application/json", b"{}"),
    ".map": ("application/json", b"{}"),
    ".woff": ("font/woff", b""), ".woff2": ("font/woff2", b""), ".ttf": ("font/ttf", b""),
}
GIF = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\x00\x00\x00!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".ico", ".bmp")
_ANCHOR = re.compile(r"<a\s[^>]*?href\s*=\s*[\"']?(?:https?:|/)", re.I)
_BODY_END = re.compile(r"</body\s*>", re.I)


_BLOB = re.compile(r"[0-9a-f]{64}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _safe_text(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 4096 and not _CONTROL.search(value)


def _safe_url(value) -> bool:
    return _safe_text(value) and value.startswith(("https://", "http://"))


def _safe_entry(key, entry) -> bool:
    """Blob names must be content hashes, so a manifest cannot point at other files."""
    return (_safe_text(key) and isinstance(entry, dict) and isinstance(entry.get("blob"), str)
            and bool(_BLOB.fullmatch(entry["blob"])) and _safe_text(entry.get("type")) and len(entry["type"]) <= 200)


def key_of(url: str) -> str:
    """Normalize a URL to the manifest key form: host/path?query."""
    parts = urlsplit(url if "//" in url else "//" + url)
    host = (parts.hostname or "").lower()
    return host + (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


@dataclass
class Pack:
    site: str
    folder: Path
    start: str
    entries: dict
    redirects: dict
    pages: list[str] = field(default_factory=list)       # keys of mirrored pages
    page_hosts: set[str] = field(default_factory=set)

    def blob(self, entry: dict) -> bytes:
        return (self.folder / "blobs" / entry["blob"]).read_bytes()

    def blob_range(self, entry: dict, header: str):
        """Serve one byte range. Returns (body, start, end, size), or None for a bad header."""
        path = self.folder / "blobs" / entry["blob"]
        size = path.stat().st_size
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
        if not match or not (match.group(1) or match.group(2)) or size == 0:
            return None
        if match.group(1):
            start = int(match.group(1))
            end = min(int(match.group(2)), size - 1) if match.group(2) else size - 1
        else:  # suffix form: the last N bytes
            start, end = max(size - int(match.group(2)), 0), size - 1
        if start > end or start >= size:
            return None
        end = min(end, start + MAX_RANGE - 1)
        with path.open("rb") as handle:
            handle.seek(start)
            return handle.read(end - start + 1), start, end, size


class PackStore:
    def __init__(self, root: Path | None, seed: str = "hollownet", https_port: int = 443):
        self.root = Path(root) if root else None
        self.seed = seed
        self.port = "" if https_port == 443 else f":{https_port}"
        self.packs: dict[str, Pack] = {}
        self._index: dict[str, tuple[Pack, dict]] = {}
        self._redirects: dict[str, str] = {}
        self._by_host: dict[str, Pack] = {}
        self._loose: dict[str, tuple[Pack, dict]] = {}
        self._stamp = None
        self._checked = 0.0
        self._lock = threading.Lock()
        self.refresh(force=True)

    # ---- loading ----------------------------------------------------------
    def refresh(self, force: bool = False) -> None:
        """Pick up new or changed packs without a restart."""
        if not self.root or not self.root.is_dir():
            return
        now = time.monotonic()
        if not force and now - self._checked < RESCAN_SECONDS:
            return
        with self._lock:
            self._checked = now
            manifests = sorted(self.root.glob("*/manifest.json"))
            stamp = tuple((str(m), m.stat().st_mtime_ns) for m in manifests)
            if stamp == self._stamp:
                return
            packs, index, loose, redirects, by_host = {}, {}, {}, {}, {}
            for manifest in manifests:
                try:
                    data = json.loads(manifest.read_text())
                    pack = Pack(data["site"], manifest.parent, data["start"], data["entries"], data.get("redirects", {}))
                except (ValueError, KeyError, OSError):
                    continue
                # A pack is data from somewhere else. Keep only entries that are safe to serve.
                pack.entries = {k: e for k, e in pack.entries.items() if _safe_entry(k, e)}
                pack.redirects = {k: v for k, v in pack.redirects.items() if _safe_text(k) and _safe_url(v)}
                if not _safe_url(pack.start):
                    continue
                for key, entry in pack.entries.items():
                    index.setdefault(key, (pack, entry))
                    if "?" in key and not entry.get("page"):
                        # Cache-busting queries change. Fall back to the path alone.
                        loose.setdefault(key.split("?", 1)[0], (pack, entry))
                    if entry.get("page"):
                        pack.pages.append(key)
                        pack.page_hosts.add(key.split("/", 1)[0])
                if not pack.pages:
                    continue
                redirects.update(pack.redirects)
                packs[pack.site] = pack
                for host in pack.page_hosts | {pack.site, "www." + pack.site}:
                    by_host.setdefault(host, pack)
            self.packs, self._index, self._redirects, self._by_host = packs, index, redirects, by_host
            self._loose = loose
            self._stamp = stamp

    # ---- lookup -----------------------------------------------------------
    def find(self, host: str, target: str):
        """Return (pack, entry) for a mirrored URL, or None."""
        self.refresh()
        key = key_of(f"//{host}{target}")
        hit = self._index.get(key)
        if hit is None:
            path_only = key.split("?", 1)[0]
            hit = self._index.get(path_only) if "?" in key else None
            hit = hit or self._loose.get(path_only)
        return hit

    def redirect(self, host: str, target: str) -> str | None:
        """A redirect the real site issued for this URL, when one was recorded."""
        location = self._redirects.get(key_of(f"//{host}{target}"))
        return self._with_port(location) if location else None

    def site_for(self, host: str) -> Pack | None:
        return self._by_host.get(host) or self.packs.get(site_of(host))

    def page_url(self, pack: Pack, salt: str) -> str:
        """A stable mirrored page of the pack for any unmirrored URL of the site."""
        if salt in ("/", ""):
            return self._with_port(pack.start)
        digest = int.from_bytes(hashlib.sha256(f"{self.seed}|{pack.site}|{salt}".encode()).digest()[:8], "big")
        return f"https://{self._host_port(pack.pages[digest % len(pack.pages)])}"

    def start_urls(self) -> list[dict]:
        return [{"url": self._with_port(p.start), "title": p.site, "category": "mirrored", "real": True}
                for p in self.packs.values()]

    def _host_port(self, key: str) -> str:
        host, _, rest = key.partition("/")
        return f"{host}{self.port}/{rest}"

    def _with_port(self, url: str) -> str:
        if not self.port:
            return url
        parts = urlsplit(url)
        return f"https://{self._host_port(key_of(url))}" if parts.port is None else url

    # ---- serve-time rewriting ----------------------------------------------
    def finish_html(self, pack: Pack, key: str, body: bytes, cross_links: list[tuple[str, str]]) -> bytes:
        """Make sure a mirrored page is no dead end.

        Links need no rewriting: every host resolves inside the simulation, and
        an unmirrored URL of a mirrored site redirects to a mirrored page. A page
        with too few links gets a related-links block before </body>.
        """
        text = body.decode("utf-8", "replace")
        if len(_ANCHOR.findall(text)) >= MIN_LINKS:
            return body
        others = [p for p in pack.pages if p != key][:6]
        items = [(f"https://{self._host_port(p)}", p) for p in others] + cross_links
        links = "".join(f'<li><a href="{html.escape(u, True)}">{html.escape(t)}</a></li>' for u, t in items)
        block = ('<nav style="font:14px system-ui,sans-serif;margin:32px auto;max-width:900px;padding:16px;'
                 'border-top:1px solid #ccc"><strong>More to explore</strong><ul>' + links + "</ul></nav>")
        if _BODY_END.search(text):
            text = _BODY_END.sub(lambda m: block + m.group(0), text, count=1)
        else:
            text += block
        return text.encode()


def stub_for(path: str, fetch_dest: str):
    """A harmless empty response for a subresource nobody captured.

    Returns (status, content type, body), or None when the request looks like
    a page navigation.
    """
    lowered = path.lower()
    dest = (fetch_dest or "").lower()
    if dest in ("document", "iframe", "frame"):
        return None
    if dest == "image" or lowered.endswith(IMAGE_EXTENSIONS):
        return 200, "image/gif", GIF
    if dest == "script":
        return 200, "application/javascript", b""
    if dest == "style":
        return 200, "text/css", b""
    for ext, (ctype, body) in ASSET_EXTENSIONS.items():
        if lowered.endswith(ext):
            return 200, ctype, body
    if dest in ("font", "audio", "video", "track", "manifest", "worker", "serviceworker", "sharedworker"):
        return 404, "text/plain", b""
    if dest == "empty":
        return 204, "text/plain", b""
    return None
